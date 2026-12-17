// The view of the whole process: its agents, the graph of who talks to whom, the
// events, conversations and logs of all of them, and the XMPP server.
import {
  html, render, useState, useEffect, useMemo, useCallback, api, BOOT, STATIC, bare, local,
  hue, duration, timeAgo, clock, dateTime, truncate, presenceLabel, useTick, performative,
} from "./lib.js";
import {
  Icon, Avatar, Badge, Card, Empty, Loading, ErrorBox, Stat, StatusBadge, KindBadge,
  KeyValues, Drawer, PresenceDot, describeEvent, EventDetail, MessageDetail, mountToasts, run,
  AgentState,
} from "./ui.js";
import { SequenceDiagram } from "./diagrams.js";
import { LogList } from "./logs.js";

// The events of every agent, live

const MAX_EVENTS = 8000;
const store = { events: [], lastId: 0, status: "connecting", listeners: new Set() };

function notify(batch) {
  for (const listener of store.listeners) listener(batch);
}

function setStatus(status) {
  store.status = status;
  const badge = document.querySelector("[data-live]");
  if (badge) {
    badge.textContent = { live: "Live", connecting: "Connecting…", reconnecting: "Reconnecting…", offline: "Offline" }[status];
    badge.className = "live " + (status === "live" ? "on" : status === "offline" ? "off" : "");
  }
}

let pending = [];
let timer = null;
function flush() {
  timer = null;
  const batch = pending;
  pending = [];
  store.events.push(...batch);
  if (store.events.length > MAX_EVENTS) store.events = store.events.slice(-MAX_EVENTS);
  notify(batch);
}

async function startStore() {
  try {
    const result = await api.get("/api/events?each=2000");
    store.events = result.events;
    store.lastId = result.last_id;
    notify(Object.assign(result.events.slice(), { initial: true }));
  } catch (e) {
    setStatus("offline");
  }
  connect();
}

function connect() {
  const source = new EventSource(`/api/events/stream?since=${store.lastId}`);
  source.onopen = () => setStatus("live");
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) {
      setStatus("offline");
      setTimeout(connect, 3000);
    } else setStatus("reconnecting");
  };
  source.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.id <= store.lastId) return;
    store.lastId = event.id;
    pending.push(event);
    if (!timer) timer = setTimeout(flush, 80);
  };
}

function useStore() {
  const [, setVersion] = useState(0);
  useEffect(() => {
    const listener = () => setVersion((v) => v + 1);
    store.listeners.add(listener);
    return () => store.listeners.delete(listener);
  }, []);
  return store;
}

/** The JSON of an URL, loaded again when events of these families arrive (at most every 500 ms). */
function useApi(url, families = null, interval = 0) {
  const [state, setState] = useState({ data: null, error: null });
  const load = useCallback(() => api.get(url).then(
    (data) => setState({ data, error: null }),
    (error) => setState((s) => ({ ...s, error })),
  ), [url]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!families) return undefined;
    let pendingLoad = null;
    const listener = (batch) => {
      if (batch.initial || pendingLoad) return;
      if (batch.some((e) => families.includes(e.kind.split(".")[0]))) {
        pendingLoad = setTimeout(() => { pendingLoad = null; load(); }, 500);
      }
    };
    store.listeners.add(listener);
    return () => { store.listeners.delete(listener); clearTimeout(pendingLoad); };
  }, [load]);
  useEffect(() => {
    if (!interval) return undefined;
    const t = setInterval(() => !document.hidden && load(), interval);
    return () => clearInterval(t);
  }, [load, interval]);
  return { ...state, reload: load };
}

// The graph of who talks to whom

const RECENT_MS = 2500;

function Graph({ graph, agents, onSelect }) {
  useTick(1000);
  const nodes = graph.nodes;
  const size = Math.max(460, Math.min(680, 260 + nodes.length * 36));
  const center = size / 2;
  const radius = nodes.length <= 1 ? 0 : size / 2 - 95;
  const position = new Map(nodes.map((n, i) => {
    const angle = (2 * Math.PI * i) / nodes.length - Math.PI / 2;
    const cos = Math.cos(angle);
    const sin = Math.sin(angle);
    // the name outside the circle, away from the arrows
    const label = nodes.length <= 1
      ? { x: center, y: center + 44, anchor: "middle" }
      : { x: center + (radius + 36) * cos, y: center + (radius + 36) * sin + 4 + (sin > 0.3 ? 8 : 0), anchor: Math.abs(cos) < 0.3 ? "middle" : cos > 0 ? "start" : "end" };
    return [n.jid, { x: center + radius * cos, y: center + radius * sin, label }];
  }));
  const byJid = new Map(agents.map((a) => [a.jid, a]));
  const max = Math.max(1, ...graph.edges.map((e) => e.count));
  const pairs = new Set(graph.edges.map((e) => `${e.source}|${e.dest}`));
  const now = Date.now();
  if (!nodes.length) return html`<${Empty} icon="activity" title="No agents yet">The agents of the process appear here when they start.<//>`;
  return html`<div class="graph">
    <svg viewBox=${`0 0 ${size} ${size}`} width="100%" style=${`max-width:${size}px`} role="img" aria-label="Who talks to whom">
      <defs>${[["graph-arrow", "var(--border-strong)"], ["graph-arrow-recent", "var(--accent)"]].map(([id, color]) => html`
        <marker id=${id} viewBox="0 0 10 10" refX="9" refY="5" markerUnits="userSpaceOnUse" markerWidth="11" markerHeight="11" orient="auto-start-reverse">
          <path d="M0,0 L10,5 L0,10 z" style=${`fill:${color}`} /></marker>`)}</defs>
      ${graph.edges.map((edge) => {
        const a = position.get(edge.source);
        const b = position.get(edge.dest);
        if (!a || !b) return null;
        const recent = edge.last && now - new Date(edge.last).getTime() < RECENT_MS;
        const width = 1.2 + 4 * Math.log2(1 + edge.count) / Math.log2(1 + max);
        if (edge.source === edge.dest) {
          return html`<g class=${`edge ${recent ? "recent" : ""}`} key=${edge.source + "|self"}>
            <path d=${`M${a.x - 8},${a.y - 26} c-30,-50 46,-50 16,0`} style=${`stroke-width:${width}`} marker-end=${recent ? "url(#graph-arrow-recent)" : "url(#graph-arrow)"} />
            <text x=${a.x} y=${a.y - 66} text-anchor="middle">${edge.count}</text></g>`;
        }
        // two agents that talk both ways: each arrow is curved to its side
        const both = pairs.has(`${edge.dest}|${edge.source}`);
        const dx = b.x - a.x;
        const dy = b.y - a.y;
        const length = Math.hypot(dx, dy) || 1;
        const ux = dx / length;
        const uy = dy / length;
        const start = { x: a.x + ux * 28, y: a.y + uy * 28 };
        const end = { x: b.x - ux * 30, y: b.y - uy * 30 };
        const bend = both ? 26 : 0;
        const mid = { x: (start.x + end.x) / 2 - uy * bend, y: (start.y + end.y) / 2 + ux * bend };
        return html`<g class=${`edge ${recent ? "recent" : ""}`} key=${edge.source + "|" + edge.dest}>
          <path d=${`M${start.x},${start.y} Q${mid.x},${mid.y} ${end.x},${end.y}`} style=${`stroke-width:${width}`} marker-end=${recent ? "url(#graph-arrow-recent)" : "url(#graph-arrow)"} />
          <text x=${(start.x + 2 * mid.x + end.x) / 4} y=${(start.y + 2 * mid.y + end.y) / 4 - 5} text-anchor="middle">${edge.count}</text>
          <title>${`${edge.source} → ${edge.dest}: ${edge.count} messages`}</title>
        </g>`;
      })}
      ${nodes.map((node) => {
        const p = position.get(node.jid);
        const agent = byJid.get(node.jid);
        const h = hue(node.jid);
        const alive = agent && agent.alive;
        return html`<g class=${`node ${node.local ? "" : "external"} ${agent && !alive ? "stopped" : ""}`} key=${node.jid}
            onClick=${() => agent && onSelect(node.jid)} style=${agent ? "cursor:pointer" : ""}>
          <circle cx=${p.x} cy=${p.y} r="24" style=${node.local ? `fill:hsl(${h} 62% 52%)` : ""} />
          <text class="initials" x=${p.x} y=${p.y + 4} text-anchor="middle">${local(node.jid).slice(0, 2)}</text>
          <text class="name" x=${p.label.x} y=${p.label.y} text-anchor=${p.label.anchor}>${truncate(local(node.jid), 18)}</text>
          ${agent && html`<circle class=${`presence tone-dot ${alive ? (agent.presence.type === "available" ? "ok" : "off") : "off"}`} cx=${p.x + 17} cy=${p.y + 17} r="6" />`}
          <title>${node.jid}${node.local ? "" : " (not in this process)"}</title>
        </g>`;
      })}
    </svg>
    <div class="legend">
      <span><i style="background:var(--accent)"></i>agent of this process</span>
      <span><i style="border:1.5px dashed var(--muted)"></i>agent of another process</span>
      <span>The width of an arrow grows with its messages; the recent ones glow</span>
    </div>
  </div>`;
}

// Agents

function AgentCard({ agent, onSelect }) {
  return html`<div class=${`card agent-card ${agent.alive ? "" : "stopped"}`} onClick=${() => onSelect(agent.jid)}>
    <div class="row">
      <${Avatar} jid=${agent.jid} presence=${agent.alive ? agent.presence : undefined} />
      <div class="grow" style="min-width:0">
        <div class="row"><b class="ellipsis">${agent.name}</b><${Badge} tone="accent">${agent.class}<//></div>
        <div class="mono muted small ellipsis">${agent.jid}</div>
      </div>
      <${AgentState} agent=${agent} />
    </div>
    <div class="agent-stats">
      <span title="Behaviours running / total"><${Icon} name="behaviour" size="sm" /> ${agent.behaviours.running}/${agent.behaviours.total}</span>
      <span title="Messages sent"><${Icon} name="out" size="sm" /> ${agent.messages.sent}</span>
      <span title="Messages received"><${Icon} name="in" size="sm" /> ${agent.messages.received}</span>
      ${agent.messages.unmatched > 0 && html`<span title="Messages that no behaviour accepted" class="warn"><${Icon} name="alert" size="sm" /> ${agent.messages.unmatched}</span>`}
      <span title="Contacts available / subscribed"><${Icon} name="presence" size="sm" /> ${agent.contacts.available}/${agent.contacts.total}</span>
    </div>
    <div class="row wrap">
      ${agent.plugins.map((p) => html`<${Badge} tone="violet">${p}<//>`)}
      <span class="grow"></span>
      ${agent.web && html`<a class="btn sm" href=${agent.web} target="_blank" rel="noopener" onClick=${(e) => e.stopPropagation()}><${Icon} name="link" size="sm" /> Web</a>`}
    </div>
  </div>`;
}

function AgentDrawer({ jid, onClose }) {
  const { data, error } = useApi(`/api/agents/${encodeURIComponent(jid)}`, ["agent", "behaviour", "presence", "barrier"]);
  const stop = () => confirm(`Stop the agent ${jid}?`) && run(api.post(`/api/agents/${encodeURIComponent(jid)}/stop`), `${jid} is stopping`);
  const agent = data && data.agent;
  return html`<${Drawer} title=${html`<span class="row"><${Avatar} jid=${jid} size="sm" /> ${local(jid)}</span>`} onClose=${onClose}
      footer=${agent && html`
        ${agent.web && html`<a class="btn" href=${agent.web} target="_blank" rel="noopener"><${Icon} name="link" /> Open its web</a>`}
        ${agent.alive && html`<button class="btn danger" onClick=${stop}><${Icon} name="power" /> Stop</button>`}`}>
    ${error && html`<${ErrorBox} error=${error} />`}
    ${!data && !error && html`<${Loading} />`}
    ${agent && html`
      <${KeyValues} items=${[
        ["JID", html`<span class="mono">${agent.jid}</span>`],
        ["Class", agent.class],
        ["State", html`<${AgentState} agent=${agent} />${agent.alive ? ` up ${duration(agent.uptime)}` : ""}`],
        ["Presence", html`<${PresenceDot} presence=${agent.presence} /> ${presenceLabel(agent.presence)}${agent.presence.status ? ` — “${agent.presence.status}”` : ""}`],
        ["Messages", `${agent.messages.sent} sent · ${agent.messages.received} received · ${agent.messages.unmatched} unmatched`],
        ["Plugins", agent.plugins.length ? agent.plugins.join(", ") : "—"],
        ["Web", agent.web ? html`<a href=${agent.web} target="_blank" rel="noopener">${agent.web}</a>` : html`<span class="muted">not started (<code>agent.web.start()</code>)</span>`],
      ]} />
      ${agent.doc && html`<div class="small">${agent.doc}</div>`}
      <div>
        <div class="section-title">Behaviours</div>
        ${data.behaviours.length === 0 ? html`<div class="muted small">No behaviours.</div>` : html`<table class="table compact">
          <tbody>${data.behaviours.map((b) => html`<tr key=${b.id}>
            <td><b>${b.class}</b> <${KindBadge} kind=${b.kind} />${b.fsm && html`<div class="small muted">state <b>${b.fsm.current || "—"}</b></div>`}</td>
            <td><${StatusBadge} status=${b.status} /></td>
            <td>${b.mailbox ? html`<${Badge} tone="warn">${b.mailbox}<//>` : ""}</td>
          </tr>`)}</tbody></table>`}
      </div>
      <div>
        <div class="section-title">Contacts</div>
        ${data.contacts.length === 0 ? html`<div class="muted small">No contacts.</div>` : html`<ul class="plain-list">
          ${data.contacts.map((c) => html`<li class="row"><${PresenceDot} presence=${c.presence} /> <span class="mono small">${c.jid}</span>
            <span class="muted small">${c.subscription}</span></li>`)}</ul>`}
      </div>`}
  <//>`;
}

// Events of every agent

const FEEDS = [
  ["", "All", null],
  ["message", "Messages", ["message"]],
  ["behaviour", "Behaviours", ["behaviour"]],
  ["presence", "Presence", ["presence"]],
  ["agent", "Agents", ["agent"]],
  ["other", "Other", "other"],
];
const BUILTIN = ["agent", "message", "behaviour", "presence", "log"];
const family = (kind) => kind.split(".")[0];

function Timeline({ events, agents, onSelectAgent }) {
  const [feed, setFeed] = useState("");
  const [agent, setAgent] = useState("");
  const [selected, setSelected] = useState(null);
  const [shown, setShown] = useState(200);
  const kinds = FEEDS.find((f) => f[0] === feed)[2];
  const list = useMemo(() => {
    const result = [];
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      const f = family(e.kind);
      if (f === "log" && (feed || (e.data.levelno || 0) < 30)) continue;
      if (kinds === "other" ? BUILTIN.includes(f) : kinds && !kinds.includes(f)) continue;
      if (agent && e.agent !== agent) continue;
      result.push(e);
    }
    return result;
  }, [events.length, store.lastId, feed, agent]);
  return html`<section class="card">
    <div class="toolbar">
      <div class="segmented">${FEEDS.map(([key, label]) => html`<button class=${feed === key ? "active" : ""} onClick=${() => setFeed(key)}>${label}</button>`)}</div>
      <select class="input" value=${agent} onChange=${(e) => setAgent(e.target.value)} aria-label="Agent">
        <option value="">Every agent</option>
        ${agents.map((a) => html`<option value=${a.jid}>${a.jid}</option>`)}
      </select>
      <span class="grow"></span>
      <span class="muted small">${list.length} events</span>
      <a class="btn sm" href="/api/events/export" title="Download every event as JSON lines"><${Icon} name="download" size="sm" /> Export</a>
    </div>
    ${list.length === 0 ? html`<${Empty} icon="activity" title="No events">The events of the agents appear here as they happen.<//>`
      : html`<div>${list.slice(0, shown).map((e) => {
          const { icon, tone, text } = describeEvent(e);
          return html`<div class="event clickable system-event" key=${e.id} onClick=${() => setSelected(e)}>
            <span class=${`chip tone-${tone}`}><${Icon} name=${icon} /></span>
            <button class="agent-chip mono" onClick=${(ev) => { ev.stopPropagation(); e.agent && onSelectAgent(e.agent); }}
                title=${e.agent || "the process"}>${e.agent ? local(e.agent) : "process"}</button>
            <div class="text">${text}</div>
            <span class="when" title=${dateTime(e.time)}>${clock(e.time, false)}</span>
          </div>`;
        })}
        ${list.length > shown && html`<div class="card-footer" style="text-align:center"><button class="btn sm" onClick=${() => setShown(shown + 200)}>Show more</button></div>`}
      </div>`}
    ${selected && (selected.data.message
      ? html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)} />`
      : html`<${EventDetail} event=${selected} onClose=${() => setSelected(null)} />`)}
  </section>`;
}

// Conversations between the agents: each message once (when it is sent, or when an
// agent of the process receives it from another process)

function messagesOnce(events, local) {
  return events.filter((e) => {
    if (e.kind === "message.sent") return true;
    if (e.kind === "message.received" || e.kind === "message.unmatched") {
      const sender = bare((e.data.message || {}).sender);
      return !local.has(sender);
    }
    return false;
  });
}

function Conversations({ events, agents }) {
  const localJids = useMemo(() => new Set(agents.map((a) => a.jid)), [agents]);
  const messages = useMemo(() => messagesOnce(events, localJids), [events.length, store.lastId, localJids]);
  const conversations = useMemo(() => {
    const map = new Map();
    for (const e of messages) {
      const m = e.data.message || {};
      const key = m.thread ? "thread:" + m.thread : "pair:" + [bare(m.sender), bare(m.to)].sort().join("|");
      if (!map.has(key)) map.set(key, { key, thread: m.thread, events: [], agents: new Set() });
      const c = map.get(key);
      c.events.push(e);
      c.agents.add(bare(m.sender));
      c.agents.add(bare(m.to));
    }
    return [...map.values()].sort((a, b) => b.events[b.events.length - 1].id - a.events[a.events.length - 1].id);
  }, [messages.length]);
  const [key, setKey] = useState(null);
  const [selected, setSelected] = useState(null);
  const current = conversations.find((c) => c.key === key) || conversations[0];
  if (!conversations.length) return html`<section class="card"><${Empty} icon="sequence" title="No conversations yet">The messages between the agents appear here as sequence diagrams.<//></section>`;
  return html`<section class="card"><div class="grid" style="grid-template-columns: 300px minmax(0, 1fr); gap: 0">
    <ul class="list scroll" style="max-height: 70vh; border-right: 1px solid var(--border)">
      ${conversations.map((c) => {
        const last = c.events[c.events.length - 1];
        const perfs = [...new Set(c.events.map((e) => performative(e.data.message)).filter(Boolean))];
        return html`<li key=${c.key}>
          <div class=${`item clickable ${current === c ? "selected" : ""}`} onClick=${() => setKey(c.key)}>
            <div class="grow" style="min-width:0">
              <div class="row"><b class="ellipsis grow">${c.thread ? truncate(c.thread, 26) : "No thread"}</b><${Badge}>${c.events.length}<//></div>
              <div class="small muted ellipsis">${[...c.agents].filter(Boolean).map(local).join(" · ")}</div>
              <div class="small muted ellipsis">${perfs.length ? perfs.join(", ") + " · " : ""}${timeAgo(last.time)}</div>
            </div>
          </div>
        </li>`;
      })}
    </ul>
    <div style="min-width:0">
      <div class="toolbar"><${Icon} name="sequence" />
        <b>${current.thread ? html`Thread <span class="mono">${current.thread}</span>` : "Messages without thread"}</b>
        <span class="muted small">${current.events.length} messages between ${[...current.agents].filter(Boolean).length} agents</span>
      </div>
      <${SequenceDiagram} events=${current.events} self="" selectedId=${selected && selected.id} onSelect=${setSelected} />
      <div class="legend"><span>Each message once, when it is sent. Click an arrow to see it.</span></div>
    </div>
  </div>
  ${selected && html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)} />`}
  </section>`;
}

// XMPP server

function Server({ server, agents, onSelectAgent }) {
  const localJids = new Set(agents.map((a) => a.jid));
  const clients = server.clients;
  return html`<${Card} title="XMPP server" icon="database" flush
      actions=${html`<${Badge}>${server.host}:${server.client_port}<//><${Badge} tone="ok">${clients.filter((c) => c.online).length} online<//><${Badge}>${clients.length} connections<//>`}>
    ${clients.length === 0 ? html`<${Empty} icon="database" title="No clients connected">The agents that connect to the server appear here.<//>`
      : html`<table class="table">
        <thead><tr><th>Client</th><th>Resource</th><th>Status</th><th>Address</th><th>Process</th></tr></thead>
        <tbody>${clients.map((c) => html`<tr key=${c.peer} class=${localJids.has(c.bare) ? "clickable" : ""} onClick=${() => localJids.has(c.bare) && onSelectAgent(c.bare)}>
          <td><div class="row"><${Avatar} jid=${c.bare || "?"} size="sm" /><span class="mono">${c.bare || html`<span class="muted">authenticating…</span>`}</span></div></td>
          <td class="mono small">${c.jid && c.jid.includes("/") ? c.jid.split("/").slice(1).join("/") : "—"}</td>
          <td>${c.online ? html`<${Badge} tone="ok">online<//>` : html`<${Badge}>connected<//>`}</td>
          <td class="mono small muted">${c.peer}</td>
          <td>${localJids.has(c.bare) ? html`<${Badge} tone="accent">this one<//>` : html`<span class="muted small">another</span>`}</td>
        </tr>`)}</tbody></table>`}
  <//>`;
}

// Barriers: who waits for whom

const BARRIER_STATES = {
  waiting: ["warn", "waiting"],
  released: ["ok", "released"],
  arrived: ["ok", "arrived"],
  starting: ["gray", "starting"],
  missing: ["danger", "not arrived"],
};

function AgentChip({ jid, local, onSelect }) {
  return html`<button class="barrier-agent" title=${jid} disabled=${!local} onClick=${(e) => { e.stopPropagation(); onSelect(jid); }}>
    <${Avatar} jid=${jid} size="xs" /><span class="mono">${jid}</span>
  </button>`;
}

// the tree of a barrier: each agent tells its parent when it and those below it
// arrived, and the release goes down from the root
const TREE_LABELS = 24; // up to this many leaves, the tree is drawn top-down, with names

function treeLayout(parties) {
  const index = new Map(parties.map((p, i) => [p.jid, i]));
  const children = parties.map(() => []);
  const depth = parties.map(() => 0);
  parties.forEach((p, i) => {
    const parent = p.parent == null ? undefined : index.get(p.parent);
    if (parent !== undefined) { children[parent].push(i); depth[i] = depth[parent] + 1; }
  });
  // the leaves in order, the other agents above the middle of their children
  const slot = parties.map(() => 0);
  let leaves = 0;
  const place = (i) => {
    if (!children[i].length) { slot[i] = leaves++; return; }
    children[i].forEach(place);
    slot[i] = (slot[children[i][0]] + slot[children[i][children[i].length - 1]]) / 2;
  };
  parties.forEach((p, i) => { if (p.parent == null || !index.has(p.parent)) place(i); });
  return { children, depth, slot, leaves: Math.max(1, leaves), levels: Math.max(...depth) + 1 };
}

function treeTone(barrier, p) {
  if (barrier.released) return "released";
  if (p.subtree_ready) return "ready";
  if (p.state === "waiting" || p.state === "arrived") return "arrived";
  return p.state; // starting, missing
}

function BarrierTree({ barrier, onSelectAgent }) {
  const parties = barrier.parties;
  const layout = useMemo(() => treeLayout(parties), [parties.map((p) => p.jid).join(" "), barrier.fanout]);
  const { depth, slot, leaves, levels } = layout;
  const flat = leaves <= TREE_LABELS;
  let size, point, r;
  if (flat) {
    const gap = 64;
    const width = Math.max(260, leaves * gap);
    size = { width, height: 40 + (levels - 1) * 90 + 44 };
    r = 11;
    point = (i) => ({ x: (slot[i] + 0.5) * (width / leaves), y: 26 + depth[i] * 90 });
  } else {
    const radius = Math.min(340, 90 + 8 * Math.sqrt(parties.length));
    const center = radius + 16;
    size = { width: 2 * center, height: 2 * center };
    r = Math.max(1.6, Math.min(8, (0.42 * 2 * Math.PI * radius) / leaves));
    point = (i) => {
      const angle = (2 * Math.PI * (slot[i] + 0.5)) / leaves - Math.PI / 2;
      const distance = levels > 1 ? (radius * depth[i]) / (levels - 1) : 0;
      return { x: center + distance * Math.cos(angle), y: center + distance * Math.sin(angle) };
    };
  }
  const points = parties.map((p, i) => point(i));
  const index = new Map(parties.map((p, i) => [p.jid, i]));
  const tones = parties.map((p) => treeTone(barrier, p));
  const count = (tone) => tones.filter((t) => t === tone).length;
  return html`<div class=${`barrier-tree ${flat ? "" : "dense"}`}>
    <svg viewBox=${`0 0 ${size.width} ${size.height}`} width="100%" style=${`max-width:${size.width}px`} role="img" aria-label=${`The tree of the barrier ${barrier.name}`}>
      <g class="edges">${parties.map((p, i) => {
        const parent = p.parent == null ? undefined : index.get(p.parent);
        if (parent === undefined) return null;
        const a = points[parent];
        const b = points[i];
        const d = flat ? `M${a.x},${a.y} C${a.x},${(a.y + b.y) / 2} ${b.x},${(a.y + b.y) / 2} ${b.x},${b.y}` : `M${a.x},${a.y} L${b.x},${b.y}`;
        return html`<path key=${p.jid} class=${tones[i] === "released" ? "released" : p.subtree_ready ? "ready" : ""} d=${d} />`;
      })}</g>
      ${parties.map((p, i) => {
        const { x, y } = points[i];
        return html`<g key=${p.jid} class=${`tree-node ${tones[i]} ${p.local ? "local" : "external"}`}
            style=${p.local ? "cursor:pointer" : ""} onClick=${() => p.local && onSelectAgent(p.jid)}>
          <circle cx=${x} cy=${y} r=${r} />
          ${flat && html`<text x=${x} y=${y + r + 14} text-anchor="middle">${truncate(local(p.jid), 10)}</text>`}
          <title>${`${p.jid}: ${tones[i] === "ready" ? "it and all the agents below it arrived" : tones[i]}${p.local ? "" : " (another process)"}`}</title>
        </g>`;
      })}
    </svg>
    <div class="legend">
      <span><i class="tree-key missing"></i>not arrived (${count("missing") + count("starting")})</span>
      <span><i class="tree-key arrived"></i>arrived, waits for those below (${count("arrived")})</span>
      <span><i class="tree-key ready"></i>it and those below arrived (${count("ready")})</span>
      <span><i class="tree-key released"></i>released (${count("released")})</span>
      <span><i class="tree-key external"></i>agent of another process</span>
      <span>Fanout ${barrier.fanout}, ${levels} ${levels === 1 ? "level" : "levels"}</span>
    </div>
  </div>`;
}

function BarrierCard({ barrier, onSelectAgent }) {
  const [view, setView] = useState("tree");
  const total = barrier.parties.length;
  const status = barrier.timed_out ? html`<${Badge} tone="danger">timed out<//>`
    : barrier.released ? html`<${Badge} tone="ok">released ${barrier.released_at ? timeAgo(barrier.released_at) : ""}<//>`
    : html`<${Badge} tone="warn">${barrier.missing.length} missing<//>`;
  // the barrier of start_agents(..., barrier=True) is named after its agents, listed below
  const title = barrier.name.startsWith("start_agents:") ? "start_agents(…, barrier=True)" : barrier.name;
  const round = barrier.round ? html`<${Badge} tone="accent">round ${barrier.round}<//>` : html`<${Badge} tone="accent">start<//>`;
  return html`<${Card} title=${title} icon="layers" flush
      actions=${html`${round}${status}<${Badge}>${barrier.arrived} / ${total} arrived<//>${barrier.timeout != null && html`<${Badge}>timeout ${barrier.timeout} s<//>`}`}>
    <div class="barrier-progress" title=${`${barrier.arrived} of ${total} agents arrived`}>
      <div class=${barrier.timed_out ? "danger" : barrier.released ? "ok" : "warn"} style=${{ width: `${(100 * barrier.arrived) / total}%` }}></div>
    </div>
    <div class="barrier-views segmented">${[["tree", "Tree"], ["agents", "Agents"]].map(([key, label]) => html`
      <button key=${key} class=${view === key ? "active" : ""} onClick=${() => setView(key)}>${label}</button>`)}</div>
    ${view === "tree" ? html`<${BarrierTree} barrier=${barrier} onSelectAgent=${onSelectAgent} />` : html`<table class="table">
      <thead><tr><th>Agent</th><th>Process</th><th>State</th><th>Arrived</th><th>Waiting for</th></tr></thead>
      <tbody>${barrier.parties.map((p) => {
        const [tone, label] = BARRIER_STATES[p.state] || ["gray", p.state];
        return html`<tr key=${p.jid} class=${p.local ? "clickable" : ""} onClick=${() => p.local && onSelectAgent(p.jid)}>
          <td><div class="row"><${Avatar} jid=${p.jid} size="sm" /><span class="mono">${p.jid}</span></div></td>
          <td>${p.local ? html`<${Badge} tone="accent">this one<//>` : html`<span class="muted small">another</span>`}</td>
          <td><${Badge} tone=${tone}>${label}<//></td>
          <td class="small muted">${p.arrived_at ? clock(p.arrived_at) : "—"}</td>
          <td>${p.waiting_for.length === 0 ? html`<span class="muted small">—</span>`
            : html`<div class="row wrap">${p.waiting_for.map((jid) => html`<${AgentChip} key=${jid} jid=${jid}
                local=${barrier.parties.some((q) => q.jid === jid && q.local)} onSelect=${onSelectAgent} />`)}
              ${p.waiting_for_more > 0 && html`<span class="muted small">and ${p.waiting_for_more} more</span>`}</div>`}</td>
        </tr>`;
      })}</tbody>
    </table>`}
  <//>`;
}

// Barriers with a coordinator: by number (a grid that fills up) and open groups
// (a ring of members). Only the process of the coordinator knows who waits there.

const COUNT_LABELS = 99; // up to this many parties, the cells have labels

function agentColor(jid) {
  return `hsl(${hue(jid)} 60% 40%)`;
}

const HISTORY_SHOWN = 8;

function ReleaseHistory({ history: all, onSelectAgent, agents }) {
  if (!all.length) return html`<p class="muted small">None yet.</p>`;
  const history = all.slice(0, HISTORY_SHOWN);
  const longest = Math.max(0.001, ...history.map((h) => h.seconds || 0));
  return html`<div class="release-history">${history.map((h, i) => html`<div key=${i} class="release-row">
    <span class="muted">${h.aborted ? "—" : `#${h.generation}`}</span>
    <div class="release-bar"><div class=${h.aborted ? "danger" : ""} style=${{ width: `${(100 * (h.seconds || 0)) / longest}%` }}></div></div>
    <span class="mono">${h.seconds == null ? "—" : `${h.seconds.toFixed(h.seconds < 10 ? 2 : 1)} s`}</span>
    <span></span>
    <span class="note">${h.aborted ? html`aborted: ${h.agents} ${h.agents === 1 ? "agent" : "agents"} got BarrierBroken`
      : html`${h.agents} released · last: ${h.last ? html`<${AgentChip} jid=${h.last} local=${agents.has(h.last)} onSelect=${onSelectAgent} />` : "—"}`}</span>
  </div>`)}</div>`;
}

function CountGrid({ barrier, onSelectAgent }) {
  const parties = barrier.parties;
  const dense = parties > COUNT_LABELS;
  const cells = [];
  for (let k = 0; k < parties; k++) {
    const w = barrier.waiting[k];
    if (!w) { cells.push(html`<div key=${k} class="count-cell free" title=${`place ${k}: free`}></div>`); continue; }
    const color = agentColor(w.jid);
    const style = w.local ? { background: color, borderColor: color } : { color, borderColor: color };
    cells.push(html`<button key=${k} class=${`count-cell ${w.local ? "local" : "external"} ${k === 0 ? "leader" : ""}`} style=${style}
        title=${`${w.jid} · index ${k}${w.local ? "" : " · another process"}${w.arrived_at ? ` · arrived ${clock(w.arrived_at)}` : ""}`}
        onClick=${() => w.local && onSelectAgent(w.jid)}>${dense ? "" : `${k === 0 ? "0 · " : ""}${truncate(local(w.jid), 6)}`}</button>`);
  }
  return html`<div class=${`count-grid ${dense ? "dense" : ""}`}>${cells}</div>
    <div class="legend">
      <span><i class="count-key local"></i>agent of this process</span>
      <span><i class="count-key external"></i>agent of another process</span>
      <span><i class="count-key free"></i>free</span>
      <span>Each place is the order of arrival (the index of BarrierPass); place 0 can act as the leader.</span>
    </div>`;
}

function CountCard({ barrier, onSelectAgent, agents }) {
  const arrived = Math.min(barrier.arrived, barrier.parties);
  return html`<${Card} title=${barrier.name} icon="grid" flush
      actions=${html`<${Badge} tone="accent">by number · parties=${barrier.parties}<//><${Badge}>coordinated here<//>
        <${Badge} tone="warn">${arrived} / ${barrier.parties}<//><${Badge}>next release #${barrier.generation}<//>
        ${barrier.timeout != null && html`<${Badge}>timeout ${barrier.timeout} s<//>`}`}>
    <div class="barrier-progress"><div class="warn" style=${{ width: `${(100 * arrived) / barrier.parties}%` }}></div></div>
    <div class="barrier-split">
      <div class="barrier-main"><${CountGrid} barrier=${barrier} onSelectAgent=${onSelectAgent} /></div>
      <aside class="barrier-aside">
        <h3>Last releases</h3>
        <p class="muted small">How long each batch took to fill up, and who arrived last.</p>
        <${ReleaseHistory} history=${barrier.history} onSelectAgent=${onSelectAgent} agents=${agents} />
      </aside>
    </div>
  <//>`;
}

function GroupRing({ barrier, onSelectAgent }) {
  const members = barrier.members;
  const joined = new Set(barrier.joined);
  const n = members.length;
  const radius = Math.min(170, 60 + 6 * Math.sqrt(Math.max(1, n)) * 3);
  const center = radius + 34;
  const r = Math.max(2.5, Math.min(11, (0.4 * 2 * Math.PI * radius) / Math.max(1, n)));
  const arrived = members.filter((m) => m.arrived).length;
  const point = (i, extra = 0) => {
    const angle = (2 * Math.PI * i) / Math.max(1, n) - Math.PI / 2;
    return { x: center + (radius + extra) * Math.cos(angle), y: center + (radius + extra) * Math.sin(angle) };
  };
  return html`<div class="group-ring">
    <svg viewBox=${`0 0 ${2 * center} ${2 * center}`} width="100%" style=${`max-width:${2 * center}px`} role="img" aria-label=${`The members of the group ${barrier.name}`}>
      <circle class="ring" cx=${center} cy=${center} r=${radius} />
      ${members.map((m, i) => {
        const fresh = joined.has(m.jid);
        const { x, y } = point(i, fresh ? 18 : 0);
        const color = agentColor(m.jid);
        return html`<g key=${m.jid} class=${`ring-node ${m.arrived ? "arrived" : "pending"} ${fresh ? "joined" : ""} ${m.local ? "local" : "external"}`}
            style=${m.local ? "cursor:pointer" : ""} onClick=${() => m.local && onSelectAgent(m.jid)}>
          ${fresh && html`<line x1=${x} y1=${y} x2=${point(i).x} y2=${point(i).y} />`}
          <circle cx=${x} cy=${y} r=${r} style=${m.arrived ? "" : `stroke:${color}`} />
          <title>${`${m.jid}: ${m.arrived ? `arrived ${m.arrived_at ? clock(m.arrived_at) : ""}` : "not arrived yet"}${fresh ? " · joined since the last release" : ""}${m.local ? "" : " · another process"}`}</title>
        </g>`;
      })}
      <text class="ring-center" x=${center} y=${center - 4} text-anchor="middle">${arrived} / ${n}</text>
      <text class="ring-sub" x=${center} y=${center + 16} text-anchor="middle">next release #${barrier.generation}</text>
    </svg>
    <div class="legend">
      <span><i class="tree-key ready"></i>arrived (${arrived})</span>
      <span><i class="tree-key missing"></i>not arrived (${n - arrived})</span>
      <span><i class="ring-key joined"></i>joined since the last release (${joined.size})</span>
      ${barrier.left.length > 0 && html`<span class="muted">left: ${barrier.left.slice(0, 5).map(local).join(", ")}${barrier.left.length > 5 ? ` and ${barrier.left.length - 5} more` : ""}</span>`}
    </div>
  </div>`;
}

const MATRIX_ROWS = 40;
const MATRIX_COLUMNS = 12;

function GroupMatrix({ barrier }) {
  const history = barrier.history.filter((h) => !h.aborted).slice(0, MATRIX_COLUMNS).reverse();
  if (!history.length) return html`<p class="muted small">No release yet.</p>`;
  const everyone = new Set(barrier.members.map((m) => m.jid));
  history.forEach((h) => h.members.forEach((jid) => everyone.add(jid)));
  const rows = [...everyone].sort();
  const shown = rows.slice(0, MATRIX_ROWS);
  return html`<div class="group-matrix" style=${{ gridTemplateColumns: `minmax(90px, auto) repeat(${history.length}, 18px)` }}>
    <span></span>${history.map((h) => html`<span key=${h.generation} class="muted head">#${h.generation}</span>`)}
    ${shown.map((jid) => html`<span key=${jid} class="mono name" title=${jid}>${truncate(local(jid), 14)}</span>
      ${history.map((h) => {
        const member = h.members.includes(jid);
        const tone = !member ? "out" : h.last === jid ? "last" : "in";
        const title = `${jid}, release #${h.generation}: ${!member ? "not a member" : h.last === jid ? "arrived last" : "arrived"}`;
        return html`<i key=${h.generation} class=${`cell ${tone}`} title=${title}></i>`;
      })}`)}
  </div>
  ${rows.length > shown.length && html`<p class="muted small">and ${rows.length - shown.length} more members</p>`}
  <div class="legend"><span><i class="matrix-key in"></i>member, arrived</span><span><i class="matrix-key last"></i>arrived last (the others waited for it)</span><span><i class="matrix-key out"></i>not a member then</span></div>`;
}

function GroupCard({ barrier, onSelectAgent, agents }) {
  const [view, setView] = useState("ring");
  const n = barrier.members.length;
  const arrived = barrier.arrived;
  return html`<${Card} title=${barrier.name} icon="users" flush
      actions=${html`<${Badge} tone="accent">open group · ${n} ${n === 1 ? "member" : "members"}<//><${Badge}>coordinated here<//>
        <${Badge} tone="warn">${arrived} / ${n}<//>${barrier.timeout != null && html`<${Badge}>timeout ${barrier.timeout} s<//>`}`}>
    <div class="barrier-progress"><div class="warn" style=${{ width: `${n ? (100 * arrived) / n : 0}%` }}></div></div>
    <div class="barrier-views segmented">${[["ring", "Members"], ["matrix", "Releases"]].map(([key, label]) => html`
      <button key=${key} class=${view === key ? "active" : ""} onClick=${() => setView(key)}>${label}</button>`)}</div>
    <div class="barrier-split">
      <div class="barrier-main">${view === "ring" ? html`<${GroupRing} barrier=${barrier} onSelectAgent=${onSelectAgent} />` : html`<${GroupMatrix} barrier=${barrier} />`}</div>
      <aside class="barrier-aside">
        <h3>Last releases</h3>
        <p class="muted small">How long the members took to arrive, and who arrived last.</p>
        <${ReleaseHistory} history=${barrier.history} onSelectAgent=${onSelectAgent} agents=${agents} />
      </aside>
    </div>
  <//>`;
}

const REFERENCE_STATES = {
  counted: ["warn", "waiting · counted by the coordinator"],
  unknown: ["gray", "retrying · the coordinator has no such barrier yet"],
  unanswered: ["danger", "retrying · no answer from the coordinator"],
  idle: ["ok", "not waiting"],
};

function ReferenceCard({ barrier, onSelectAgent }) {
  return html`<${Card} title=${barrier.name} icon="link" flush
      actions=${html`<${Badge}>coordinator: <span class="mono">${barrier.coordinator}</span><//><${Badge} tone="accent">another process<//>`}>
    <p class="muted small barrier-note">Only the process of the coordinator knows who waits here; these are the agents of this process that use it.</p>
    <table class="table">
      <thead><tr><th>Agent</th><th>State</th><th>Since</th><th>Member</th><th>Last release</th></tr></thead>
      <tbody>${barrier.parties.map((p) => {
        const [tone, label] = REFERENCE_STATES[p.state] || ["gray", p.state];
        return html`<tr key=${p.jid} class="clickable" onClick=${() => onSelectAgent(p.jid)}>
          <td><div class="row"><${Avatar} jid=${p.jid} size="sm" /><span class="mono">${p.jid}</span></div></td>
          <td><${Badge} tone=${tone}>${label}<//></td>
          <td class="small muted">${p.since ? clock(p.since) : "—"}</td>
          <td class="small">${p.member ? "yes" : html`<span class="muted">—</span>`}</td>
          <td class="small">${p.last ? `#${p.last.generation}, index ${p.last.index}` : html`<span class="muted">—</span>`}</td>
        </tr>`;
      })}</tbody>
    </table>
  <//>`;
}

function AnyBarrier({ barrier, onSelectAgent, agents }) {
  if (barrier.mode === "count") return html`<${CountCard} barrier=${barrier} onSelectAgent=${onSelectAgent} agents=${agents} />`;
  if (barrier.mode === "open") return html`<${GroupCard} barrier=${barrier} onSelectAgent=${onSelectAgent} agents=${agents} />`;
  if (barrier.mode === "reference") return html`<${ReferenceCard} barrier=${barrier} onSelectAgent=${onSelectAgent} />`;
  return html`<${BarrierCard} barrier=${barrier} onSelectAgent=${onSelectAgent} />`;
}

function Barriers({ onSelectAgent }) {
  const { data, error } = useApi("/api/barriers", ["barrier", "agent"], 2000);
  if (error && !data) return html`<${ErrorBox} error=${error} />`;
  if (!data) return html`<${Loading} />`;
  if (data.length === 0) return html`<${Card} title="Barriers" icon="layers"><${Empty} icon="layers" title="No barriers">
    Agents started with <code>start_agents(..., barrier=True)</code> or <code>start(barrier=...)</code>, and the barriers that
    the barriers that the agents wait at with <code>self.barrier(...).wait()</code>, appear here, with who waits for whom.<//><//>`;
  const agents = new Set(data.flatMap((b) => (b.mode === "count" || b.mode === "open") ? [...b.waiting, ...b.members].filter((p) => p.local).map((p) => p.jid) : []));
  return html`<div class="stack">${data.map((b, i) => html`<${AnyBarrier} key=${`${b.mode}-${b.name}-${i}`} barrier=${b} onSelectAgent=${onSelectAgent} agents=${agents} />`)}</div>`;
}

// The page

function System() {
  const current = useStore();
  const system = useApi("/api/system", ["agent", "behaviour", "presence", "message", "barrier"], 5000);
  const graph = useApi("/api/graph", ["message"], 0);
  const [tab, setTab] = useState(new URLSearchParams(location.search).get("tab") || "overview");
  const [agentJid, setAgentJid] = useState(null);
  useEffect(() => {
    const params = new URLSearchParams(location.search);
    if (tab === "overview") params.delete("tab"); else params.set("tab", tab);
    history.replaceState(null, "", location.pathname + (params.toString() ? "?" + params : ""));
  }, [tab]);
  const logs = useMemo(() => current.events.filter((e) => e.kind === "log"), [current.events.length, current.lastId]);
  if (system.error && !system.data) return html`<${ErrorBox} error=${system.error} />`;
  if (!system.data) return html`<${Loading} rows=${5} />`;
  const data = system.data;
  const agents = data.agents;
  const alive = agents.filter((a) => a.alive).length;
  const problems = logs.filter((e) => e.data.levelno >= 30).length;
  const tabs = [
    ["overview", "Overview", "dashboard"],
    ["timeline", "Timeline", "list"],
    ["conversations", "Conversations", "sequence"],
    ["logs", "Logs", "terminal"],
    ...(data.barriers || tab === "barriers" ? [["barriers", "Barriers", "layers"]] : []),
    ...(data.server ? [["server", "XMPP server", "database"]] : []),
  ];
  return html`<div class="stack fade-in">
    <div class="grid stats">
      <${Stat} label="Agents" value=${`${alive} / ${agents.length}`} hint="alive / seen" icon="presence" tone="accent" />
      <${Stat} label="Messages" value=${data.messages} hint="between agents" icon="messages" tone="ok" />
      <${Stat} label="Events" value=${current.lastId} hint="of every agent" icon="activity" tone="violet" />
      <${Stat} label="Warnings & errors" value=${problems} hint=${`logs (level ${data.log_level}+)`} icon="alert" tone=${problems ? "warn" : "gray"} />
      ${data.server && html`<${Stat} label="XMPP clients" value=${data.server.clients.filter((c) => c.online).length} hint=${`${data.server.host}:${data.server.client_port}`} icon="database" tone="teal" />`}
    </div>
    <div class="tabs card-tabs">
      ${tabs.map(([key, label, icon]) => html`<button class=${tab === key ? "active" : ""} onClick=${() => setTab(key)}><${Icon} name=${icon} /> ${label}</button>`)}
    </div>
    ${tab === "overview" && html`<div class="grid main-side system-overview">
      <${Card} title="Who talks to whom" icon="messages" flush>
        ${graph.data ? html`<${Graph} graph=${graph.data} agents=${agents} onSelect=${setAgentJid} />` : html`<${Loading} />`}
      <//>
      <div class="stack">
        ${agents.length === 0 && html`<${Card} title="Agents" icon="presence"><${Empty} icon="presence" title="No agents yet">The agents of this process appear here when they start.<//><//>`}
        ${agents.map((a) => html`<${AgentCard} key=${a.jid} agent=${a} onSelect=${setAgentJid} />`)}
      </div>
    </div>`}
    ${tab === "timeline" && html`<${Timeline} events=${current.events} agents=${agents} onSelectAgent=${setAgentJid} />`}
    ${tab === "conversations" && html`<${Conversations} events=${current.events} agents=${agents} />`}
    ${tab === "logs" && html`<${LogList} events=${logs} agentColumn=${true} effectiveLevel=${data.log_level} exportUrl="/api/events/export?kind=log" />`}
    ${tab === "barriers" && html`<${Barriers} onSelectAgent=${setAgentJid} />`}
    ${tab === "server" && data.server && html`<${Server} server=${data.server} agents=${agents} onSelectAgent=${setAgentJid} />`}
    ${agentJid && html`<${AgentDrawer} jid=${agentJid} onClose=${() => setAgentJid(null)} />`}
  </div>`;
}

function setupShell() {
  const button = document.querySelector("[data-toggle-theme]");
  const icon = () => {
    const use = button && button.querySelector("use");
    if (use) use.setAttribute("href", `${STATIC}/icons.svg#${document.documentElement.dataset.theme === "dark" ? "sun" : "moon"}`);
  };
  icon();
  if (button) button.addEventListener("click", () => {
    const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("spade-theme", theme);
    icon();
  });
}

setupShell();
mountToasts();
startStore();
render(html`<${System} />`, document.getElementById("spade-app"));
