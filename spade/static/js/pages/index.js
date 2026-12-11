// The dashboard of the agent: its state, behaviours, contacts and activity.
import {
  html, useState, useMemo, useResource, useStore, useTick, api, matches,
  duration, presenceLabel, behaviourUrl, contactUrl, truncate, conversationKey, peerOf,
} from "../lib.js";
import {
  Icon, Avatar, Badge, Card, Empty, Loading, ErrorBox, Stat, TimeAgo, StatusBadge,
  KindBadge, Sparkline, EventRow, EventDetail, MessageRow, MessageDetail, Composer,
  useKnownJids, run, PresenceDot,
} from "../ui.js";
import { DashboardCards } from "../extensions.js";

const BUCKETS = 30;
const BUCKET_SECONDS = 10;

/** How many events of these kinds happened in each of the last 5 minutes, in 10 s slots. */
function activity(events, kinds) {
  const now = Date.now();
  const values = new Array(BUCKETS).fill(0);
  for (let i = events.length - 1; i >= 0; i--) {
    const event = events[i];
    const age = (now - new Date(event.time).getTime()) / 1000;
    if (age > BUCKETS * BUCKET_SECONDS) break;
    if (!kinds.includes(event.kind)) continue;
    const bucket = BUCKETS - 1 - Math.floor(age / BUCKET_SECONDS);
    if (bucket >= 0) values[bucket]++;
  }
  return values;
}

function Hero({ agent, onCompose }) {
  useTick(1000);
  const uptime = agent.started_at ? (Date.now() - new Date(agent.started_at).getTime()) / 1000 : null;
  return html`<section class="card hero">
    <${Avatar} jid=${agent.jid} presence=${agent.presence} size="lg" />
    <div class="grow">
      <div class="row wrap">
        <h2>${agent.name}</h2>
        <${Badge} tone="accent">${agent.class}<//>
        ${agent.alive ? html`<${Badge} tone="ok"><span class="dot ok"></span> alive<//>` : html`<${Badge} tone="danger">stopped<//>`}
      </div>
      <div class="mono muted">${agent.jid}</div>
      ${agent.doc && html`<div class="small" style="margin-top:4px">${agent.doc}</div>`}
      <div class="meta">
        <span><${PresenceDot} presence=${agent.presence} /> ${presenceLabel(agent.presence)}${agent.presence.status ? ` — “${agent.presence.status}”` : ""}</span>
        ${uptime !== null && html`<span><${Icon} name="clock" size="sm" /> up ${duration(uptime)}</span>`}
        <span><${Icon} name="activity" size="sm" /> ${agent.events.last_id} events</span>
      </div>
    </div>
    <div class="row">
      <a class="btn" href="/spade/presence/"><${Icon} name="presence" /> Presence</a>
      <button class="btn primary" onClick=${onCompose}><${Icon} name="send" /> New message</button>
    </div>
  </section>`;
}

function Behaviours({ resource }) {
  const { data, error, loading } = resource;
  if (loading && !data) return html`<${Card} title="Behaviours" icon="behaviour"><${Loading} /><//>`;
  if (error) return html`<${Card} title="Behaviours" icon="behaviour"><${ErrorBox} error=${error} /><//>`;
  const behaviours = data.behaviours;
  const kill = (b) => confirm(`Kill the behaviour ${b.class}?`) && run(api.post(`/spade/api/behaviours/${b.id}/kill`), `${b.class} killed`);
  return html`<${Card} title="Behaviours" icon="behaviour" flush
      actions=${html`<${Badge}>${behaviours.filter((b) => b.status === "running").length} running / ${behaviours.length}<//>`}>
    ${behaviours.length === 0
      ? html`<${Empty} icon="behaviour" title="No behaviours">Add one with <code>agent.add_behaviour()</code>.<//>`
      : html`<div style="overflow-x:auto"><table class="table">
        <thead><tr><th>Behaviour</th><th>Status</th><th>Mailbox</th><th>Template</th><th>Started</th><th></th></tr></thead>
        <tbody>${behaviours.map((b) => html`<tr class="clickable" key=${b.id} onClick=${() => (location.href = behaviourUrl(b))}>
          <td><div class="row"><a href=${behaviourUrl(b)}><b>${b.class}</b></a><${KindBadge} kind=${b.kind} /></div>
            ${b.fsm && html`<div class="small muted">state <b>${b.fsm.current || "—"}</b> of ${b.fsm.count}</div>`}
            ${b.period && html`<div class="small muted">every ${b.period}s</div>`}</td>
          <td><${StatusBadge} status=${b.status} /></td>
          <td>${b.mailbox ? html`<${Badge} tone="warn">${b.mailbox}<//>` : html`<span class="muted">0</span>`}</td>
          <td class="small mono" style="max-width:240px"><div class="ellipsis" title=${b.template || ""}>${b.template ? truncate(b.template, 60) : html`<span class="muted">any message</span>`}</div></td>
          <td class="small muted nowrap"><${TimeAgo} iso=${b.started_at} /></td>
          <td style="text-align:right">${b.status === "running" && html`<button class="btn sm danger" onClick=${(e) => { e.stopPropagation(); kill(b); }}>Kill</button>`}</td>
        </tr>`)}</tbody>
      </table></div>`}
  <//>`;
}

function Contacts({ resource }) {
  const { data, error, loading } = resource;
  if (loading && !data) return html`<${Card} title="Contacts" icon="presence"><${Loading} /><//>`;
  if (error) return html`<${Card} title="Contacts" icon="presence"><${ErrorBox} error=${error} /><//>`;
  const contacts = data.contacts.filter((c) => c.subscribed || c.pending);
  const pending = data.contacts.filter((c) => c.pending).length;
  return html`<${Card} title="Contacts" icon="presence" flush
      actions=${html`${pending > 0 && html`<a href="/spade/presence/"><${Badge} tone="warn">${pending} pending<//></a>`}
        <${Badge}>${contacts.filter((c) => c.available).length} online<//>`}
      footer=${html`<a href="/spade/presence/">Manage presence and subscriptions →</a>`}>
    ${contacts.length === 0
      ? html`<${Empty} icon="presence" title="No contacts">Subscribe to other agents to see their presence.<//>`
      : html`<ul class="list scroll" style="max-height:420px">${contacts.map((c) => html`<li key=${c.jid}>
          <a class="item" href=${contactUrl(c.jid)}>
            <${Avatar} jid=${c.jid} presence=${c.presence} />
            <div style="min-width:0" class="grow">
              <div class="title mono ellipsis">${c.jid}</div>
              <div class="sub ellipsis">${presenceLabel(c.presence)}${c.presence.status ? ` — ${c.presence.status}` : ""}</div>
            </div>
            <div class="side">${c.pending && html`<${Badge} tone="warn">asks<//>`}${c.ask && html`<${Badge}>waiting<//>`}</div>
          </a></li>`)}</ul>`}
  <//>`;
}

const FEEDS = [
  ["all", "All", null],
  ["message", "Messages", ["message"]],
  ["behaviour", "Behaviours", ["behaviour"]],
  ["presence", "Presence", ["presence"]],
  ["log", "Logs", ["log"]],
  ["other", "Other", "other"],
];
const BUILTIN = ["agent", "message", "behaviour", "presence", "log"];

// "All" shows only the warnings and errors of the logs: the rest are in "Logs"
function shownInFeed(event, kinds) {
  if (kinds === "other") return !matches(event, BUILTIN);
  if (!kinds && event.kind === "log") return (event.data.levelno || 0) >= 30;
  return matches(event, kinds);
}

function Activity({ events }) {
  const [feed, setFeed] = useState("all");
  const [selected, setSelected] = useState(null);
  const kinds = FEEDS.find((f) => f[0] === feed)[2];
  const shown = useMemo(() => {
    const list = [];
    for (let i = events.length - 1; i >= 0 && list.length < 60; i--) {
      const e = events[i];
      if (shownInFeed(e, kinds)) list.push(e);
    }
    return list;
  }, [events.length, feed]);
  return html`<${Card} title="Live activity" icon="activity" flush
      actions=${html`<div class="segmented">${FEEDS.map(([key, label]) => html`<button class=${feed === key ? "active" : ""} onClick=${() => setFeed(key)}>${label}</button>`)}</div>`}>
    ${shown.length === 0
      ? html`<${Empty} icon="activity" title="Nothing yet">Events will appear here as they happen.<//>`
      : html`<div class="scroll" style="max-height:440px">${shown.map((e) => html`<${EventRow} key=${e.id} event=${e} onClick=${setSelected} />`)}</div>`}
    ${selected && html`<${EventDetail} event=${selected} onClose=${() => setSelected(null)} />`}
  <//>`;
}

function RecentMessages({ events, onReply }) {
  const [selected, setSelected] = useState(null);
  const messages = useMemo(() => {
    const list = [];
    for (let i = events.length - 1; i >= 0 && list.length < 8; i--) if (events[i].kind.startsWith("message.")) list.push(events[i]);
    return list;
  }, [events.length]);
  return html`<${Card} title="Recent messages" icon="messages" flush footer=${html`<a href="/spade/messages/">All messages →</a>`}>
    ${messages.length === 0
      ? html`<${Empty} icon="messages" title="No messages yet" />`
      : messages.map((e) => html`<${MessageRow} key=${e.id} event=${e} onSelect=${setSelected} compact />`)}
    ${selected && html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)}
        onReply=${(e) => { setSelected(null); onReply(e); }}
        onConversation=${(e) => (location.href = `/spade/messages/?view=conversations&conversation=${encodeURIComponent(conversationKey(e))}`)} />`}
  <//>`;
}

export default function Dashboard({ data }) {
  const store = useStore();
  useTick(BUCKET_SECONDS * 1000);
  const agent = useResource("/spade/api/agent", ["agent", "message", "behaviour", "presence"], 10000);
  const behaviours = useResource("/spade/api/behaviours", ["behaviour", "message"], 3000);
  const contacts = useResource("/spade/api/contacts", ["presence"]);
  const known = useKnownJids();
  const [composer, setComposer] = useState(null);

  if (data.stopping) return html`<${Empty} icon="power" title="The agent is stopping">This page no longer updates.<//>`;
  if (agent.error && !agent.data) return html`<${ErrorBox} error=${agent.error} />`;
  if (!agent.data) return html`<div class="card"><${Loading} rows=${4} /></div>`;
  const a = agent.data;
  const received = activity(store.events, ["message.received", "message.unmatched"]);
  const sent = activity(store.events, ["message.sent"]);

  const reply = (e) => {
    setComposer({ to: peerOf(e), thread: e.data.message.thread || "" });
  };

  return html`<div class="stack fade-in">
    <${Hero} agent=${a} onCompose=${() => setComposer({})} />
    <div class="grid stats">
      <${Stat} label="Received" value=${a.messages.received} icon="in" tone="ok" hint="last 5 minutes"><${Sparkline} values=${received} tone="ok" /><//>
      <${Stat} label="Sent" value=${a.messages.sent} icon="out" tone="accent" hint="last 5 minutes"><${Sparkline} values=${sent} tone="accent" /><//>
      <${Stat} label="Unmatched" value=${a.messages.unmatched} icon="alert" tone=${a.messages.unmatched ? "warn" : "gray"} hint="no template accepted them" />
      <${Stat} label="Behaviours" value=${html`${a.behaviours.running}<span class="muted" style="font-size:16px"> / ${a.behaviours.total}</span>`} icon="behaviour" tone="violet" hint="running / total" />
      <${Stat} label="Contacts online" value=${html`${a.contacts.available}<span class="muted" style="font-size:16px"> / ${a.contacts.total}</span>`} icon="presence" tone="teal"
        hint=${a.contacts.pending ? html`<a href="/spade/presence/">${a.contacts.pending} pending request(s)</a>` : "subscribed contacts"} />
    </div>
    <div class="grid main-side">
      <div class="stack">
        <${Behaviours} resource=${behaviours} />
        <${DashboardCards} />
        <${Activity} events=${store.events} />
      </div>
      <div class="stack">
        <${Contacts} resource=${contacts} />
        <${RecentMessages} events=${store.events} onReply=${reply} />
      </div>
    </div>
    ${composer && html`<${Composer} initial=${composer} contacts=${known} onClose=${() => setComposer(null)} />`}
  </div>`;
}
