// The messages of the agent: a live timeline with filters, and its conversations
// as sequence diagrams.
import {
  html, useState, useMemo, useEffect, useStore, getQuery, setQuery, direction, peerOf,
  performative, behavioursOf, conversationKey, timeAgo, truncate, SELF,
} from "../lib.js";
import {
  Icon, Badge, Empty, MessageRow, MessageDetail, Composer, useKnownJids, Avatar,
} from "../ui.js";
import { SequenceDiagram } from "../diagrams.js";

const PAGE = 100;

function Select({ value, onChange, label, options }) {
  return html`<select class="input" value=${value} onChange=${(e) => onChange(e.target.value)} aria-label=${label}>
    <option value="">${label}</option>
    ${options.map(([v, text]) => html`<option value=${v}>${text}</option>`)}
  </select>`;
}

function useFilters() {
  const query = getQuery();
  const [filters, setFilters] = useState({
    q: query.q || "",
    dir: query.dir || "",
    peer: query.with || "",
    perf: query.performative || "",
    behaviour: query.behaviour || "",
  });
  return [filters, (changes) => setFilters({ ...filters, ...changes })];
}

function filterEvents(events, f) {
  const q = f.q.trim().toLowerCase();
  return events.filter((e) => {
    if (f.dir && direction(e) !== f.dir) return false;
    if (f.peer && peerOf(e) !== f.peer) return false;
    const message = e.data.message || {};
    if (f.perf && performative(message) !== f.perf) return false;
    if (f.behaviour && !behavioursOf(e).some((b) => String(b.id) === f.behaviour)) return false;
    if (q) {
      const text = [message.body, message.sender, message.to, message.thread, ...Object.values(message.metadata || {})].join(" ").toLowerCase();
      if (!text.includes(q)) return false;
    }
    return true;
  });
}

function Conversations({ messages, selectedKey, onSelectKey, selectedId, onSelectMessage }) {
  const conversations = useMemo(() => {
    const groups = new Map();
    for (const e of messages) {
      const key = conversationKey(e);
      let group = groups.get(key);
      if (!group) {
        group = { key, events: [], peers: new Set(), thread: (e.data.message || {}).thread };
        groups.set(key, group);
      }
      group.events.push(e);
      group.peers.add(peerOf(e));
    }
    return [...groups.values()].sort((a, b) => b.events[b.events.length - 1].id - a.events[a.events.length - 1].id);
  }, [messages]);
  const current = conversations.find((c) => c.key === selectedKey) || conversations[0];

  if (!conversations.length) return html`<${Empty} icon="sequence" title="No conversations">There are no messages that match the filters.<//>`;
  return html`<div class="grid" style="grid-template-columns: 300px minmax(0, 1fr); gap: 0">
    <ul class="list scroll" style="max-height: 70vh; border-right: 1px solid var(--border)">
      ${conversations.map((c) => {
        const last = c.events[c.events.length - 1];
        const peers = [...c.peers].filter(Boolean);
        return html`<li key=${c.key}>
          <div class=${`item clickable ${current && current.key === c.key ? "selected" : ""}`} onClick=${() => onSelectKey(c.key)}>
            <${Avatar} jid=${peers[0] || "?"} size="sm" />
            <div class="grow" style="min-width:0">
              <div class="title ellipsis mono small">${peers.join(", ") || "—"}</div>
              <div class="sub ellipsis">${c.thread ? html`<span class="mono">#${truncate(c.thread, 14)}</span>` : "no thread"} · ${truncate((last.data.message || {}).body, 40)}</div>
            </div>
            <div class="side" style="flex-direction:column;align-items:flex-end;gap:2px">
              <${Badge}>${c.events.length}<//>
              <span class="small muted nowrap">${timeAgo(last.time)}</span>
            </div>
          </div>
        </li>`;
      })}
    </ul>
    <div style="min-width:0">
      ${current && html`<div class="toolbar">
        <${Icon} name="sequence" />
        <b>${current.thread ? html`Thread <span class="mono">${current.thread}</span>` : html`Messages with <span class="mono">${[...current.peers].join(", ")}</span> without thread`}</b>
        <span class="muted small">${current.events.length} messages</span>
      </div>
      <${SequenceDiagram} events=${current.events} selectedId=${selectedId} onSelect=${onSelectMessage} />
      <div class="legend">
        <span><i style="background:var(--accent)"></i>sent by me</span>
        <span><i style="background:var(--text-2)"></i>received</span>
        <span><i style="background:var(--warn)"></i>no behaviour accepted it</span>
        <span>Click an arrow to see the message</span>
      </div>`}
    </div>
  </div>`;
}

export default function Messages() {
  const store = useStore();
  const known = useKnownJids();
  const query = getQuery();
  const [filters, setFilter] = useFilters();
  const [view, setView] = useState(query.view === "conversations" ? "conversations" : "timeline");
  const [conversation, setConversation] = useState(query.conversation || "");
  const [paused, setPaused] = useState(null); // the last event id shown while paused
  const [selected, setSelected] = useState(null);
  const [composer, setComposer] = useState(null);
  const [shown, setShown] = useState(PAGE);

  useEffect(() => {
    setQuery({
      view: view === "conversations" ? view : "", conversation: view === "conversations" ? conversation : "",
      q: filters.q, dir: filters.dir, with: filters.peer, performative: filters.perf, behaviour: filters.behaviour,
    });
  }, [view, conversation, filters]);

  const all = useMemo(
    () => store.events.filter((e) => e.kind.startsWith("message.") && (paused === null || e.id <= paused)),
    [store.events.length, store.lastId, paused],
  );
  const messages = useMemo(() => filterEvents(all, filters), [all, filters]);

  const options = useMemo(() => {
    const peers = new Set();
    const perfs = new Set();
    const behaviours = new Map();
    for (const e of all) {
      peers.add(peerOf(e));
      const p = performative(e.data.message);
      if (p) perfs.add(p);
      for (const b of behavioursOf(e)) behaviours.set(String(b.id), b);
    }
    peers.delete("");
    return {
      peers: [...peers].sort().map((p) => [p, p]),
      perfs: [...perfs].sort().map((p) => [p, p]),
      behaviours: [...behaviours.values()].map((b) => [String(b.id), `${b.class} (#${b.id})`]),
    };
  }, [all.length]);

  const counts = useMemo(() => {
    const c = { "": all.length, in: 0, out: 0, unmatched: 0 };
    for (const e of all) c[direction(e)]++;
    return c;
  }, [all.length]);

  const reply = (e) => {
    setSelected(null);
    setComposer({ to: peerOf(e), thread: (e.data.message || {}).thread || "" });
  };
  const openConversation = (e) => {
    setSelected(null);
    setConversation(conversationKey(e));
    setView("conversations");
  };
  const filtered = filters.q || filters.dir || filters.peer || filters.perf || filters.behaviour;
  const newest = [...messages].reverse();

  return html`<div class="stack fade-in">
    <section class="card">
      <div class="tabs">
        <button class=${view === "timeline" ? "active" : ""} onClick=${() => setView("timeline")}><${Icon} name="list" /> Timeline</button>
        <button class=${view === "conversations" ? "active" : ""} onClick=${() => setView("conversations")}><${Icon} name="sequence" /> Conversations</button>
        <div class="grow"></div>
        <div class="row" style="padding:6px 0">
          <button class=${`btn sm ${paused !== null ? "on" : ""}`} onClick=${() => setPaused(paused === null ? store.lastId : null)}
              title=${paused !== null ? "Show the new messages" : "Stop showing new messages"}>
            <${Icon} name=${paused !== null ? "play" : "pause"} size="sm" /> ${paused !== null ? "Resume" : "Pause"}
          </button>
          <a class="btn sm" href="/spade/api/events/export?kind=message" title="Download the messages as JSON lines"><${Icon} name="download" size="sm" /> Export</a>
          <button class="btn sm primary" onClick=${() => setComposer({})}><${Icon} name="send" size="sm" /> New message</button>
        </div>
      </div>
      <div class="toolbar">
        <div class="segmented">
          ${[["", "All"], ["in", "Received"], ["out", "Sent"], ["unmatched", "Unmatched"]].map(([value, label]) => html`
            <button class=${filters.dir === value ? "active" : ""} onClick=${() => setFilter({ dir: value })}>
              ${label} <span class="muted">${counts[value]}</span>
            </button>`)}
        </div>
        <label class="search"><${Icon} name="search" size="sm" />
          <input class="input" placeholder="Search body, JID, thread, metadata…" value=${filters.q} onInput=${(e) => setFilter({ q: e.target.value })} />
        </label>
        <${Select} label="Any agent" value=${filters.peer} onChange=${(v) => setFilter({ peer: v })} options=${options.peers} />
        <${Select} label="Any performative" value=${filters.perf} onChange=${(v) => setFilter({ perf: v })} options=${options.perfs} />
        <${Select} label="Any behaviour" value=${filters.behaviour} onChange=${(v) => setFilter({ behaviour: v })} options=${options.behaviours} />
        ${filtered && html`<button class="btn sm ghost" onClick=${() => setFilter({ q: "", dir: "", peer: "", perf: "", behaviour: "" })}><${Icon} name="x" size="sm" /> Clear</button>`}
        <span class="grow"></span>
        <span class="muted small">${messages.length} of ${all.length} messages${paused !== null ? " (paused)" : ""}</span>
      </div>
      ${view === "timeline"
        ? (newest.length === 0
          ? html`<${Empty} icon="messages" title=${all.length ? "No message matches the filters" : "No messages yet"}>
              ${all.length ? "Change or clear the filters." : html`The messages that the agent (<span class="mono">${SELF}</span>) sends and receives will appear here, live.`}<//>`
          : html`<div>
              ${newest.slice(0, shown).map((e) => html`<${MessageRow} key=${e.id} event=${e} fresh=${Date.now() - new Date(e.time).getTime() < 1500}
                  selected=${selected && selected.id === e.id} onSelect=${setSelected} />`)}
              ${newest.length > shown && html`<div class="card-footer" style="text-align:center">
                <button class="btn sm" onClick=${() => setShown(shown + PAGE)}>Show ${Math.min(PAGE, newest.length - shown)} more</button>
              </div>`}
            </div>`)
        : html`<${Conversations} messages=${messages} selectedKey=${conversation} onSelectKey=${setConversation}
            selectedId=${selected && selected.id} onSelectMessage=${setSelected} />`}
    </section>
    ${selected && html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)} onReply=${reply}
        onConversation=${view === "timeline" ? openConversation : null} />`}
    ${composer && html`<${Composer} initial=${composer} contacts=${known} onClose=${() => setComposer(null)} />`}
  </div>`;
}
