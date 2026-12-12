// The components shared by the pages.
import {
  html, render, useState, useEffect, useRef, useMemo, api, STATIC, SELF, bare,
  avatarStyle, initials, presenceTone, presenceLabel, timeAgo, clock, dateTime,
  truncate, prettyBody, direction, peerOf, performative, behavioursOf, useTick,
  PERFORMATIVES, newThread, behaviourUrl, contactUrl, store, useStore, traceIdOf, traceUrl,
} from "./lib.js";
import { describeExtensionEvent } from "./extensions.js";

export function Icon({ name, size = "", class: cls = "" }) {
  return html`<svg class=${`icon ${size} ${cls}`} aria-hidden="true"><use href=${`${STATIC}/icons.svg#${name}`} /></svg>`;
}

export function Avatar({ jid, presence, size = "" }) {
  const tone = presence === undefined ? null : presenceTone(presence);
  return html`<span class=${`avatar ${size}`} style=${avatarStyle(jid)} title=${bare(jid)}>
    ${initials(jid)}
    ${tone !== null && html`<span class=${`dot ${tone}`}></span>`}
  </span>`;
}

export function PresenceDot({ presence }) {
  return html`<span class=${`dot ${presenceTone(presence)}`} title=${presenceLabel(presence)}></span>`;
}

export function Badge({ tone = "gray", mono = false, title, children }) {
  return html`<span class=${`badge tone-${tone} ${mono ? "mono" : ""}`} title=${title}>${children}</span>`;
}

export function Card({ title, icon, actions, children, flush = false, class: cls = "", footer, id }) {
  return html`<section class=${`card ${cls}`} id=${id}>
    ${title && html`<header class="card-header">
      ${icon && html`<${Icon} name=${icon} />`}
      <h2>${title}</h2>
      ${actions && html`<div class="actions">${actions}</div>`}
    </header>`}
    <div class=${`card-body ${flush ? "flush" : ""}`}>${children}</div>
    ${footer && html`<div class="card-footer">${footer}</div>`}
  </section>`;
}

export function Empty({ icon = "inbox", title, children }) {
  return html`<div class="empty">
    <${Icon} name=${icon} />
    ${title && html`<div class="title">${title}</div>`}
    <div class="small">${children}</div>
  </div>`;
}

export function Loading({ rows = 3 }) {
  return html`<div class="card-body stack" style="gap:10px">
    ${Array.from({ length: rows }, (_, i) => html`<div class="skeleton" style=${`width:${90 - i * 15}%`}></div>`)}
  </div>`;
}

export function ErrorBox({ error }) {
  return html`<${Empty} icon="alert" title="Could not load">${String(error && error.message || error)}<//>`;
}

export function TimeAgo({ iso }) {
  useTick(5000);
  if (!iso) return html`<span class="muted">—</span>`;
  return html`<time datetime=${iso} title=${dateTime(iso)}>${timeAgo(iso)}</time>`;
}

export function Jid({ jid, link = true }) {
  const text = bare(jid);
  if (!text) return html`<span class="muted">—</span>`;
  if (!link || text === SELF) return html`<span class="mono">${text === SELF ? "me" : text}</span>`;
  return html`<a class="mono" href=${contactUrl(text)} onClick=${(e) => e.stopPropagation()}>${text}</a>`;
}

const STATUS_TONES = { running: "ok", waiting: "gray", done: "teal", killed: "danger" };
export function StatusBadge({ status }) {
  return html`<${Badge} tone=${STATUS_TONES[status] || "gray"}>
    ${status === "running" && html`<span class="dot ok"></span>`}${status}
  <//>`;
}

const KIND_TONES = {
  CyclicBehaviour: "violet", OneShotBehaviour: "info", PeriodicBehaviour: "teal",
  TimeoutBehaviour: "warn", FSMBehaviour: "pink",
};
export function KindBadge({ kind }) {
  const label = (kind || "Behaviour").replace(/Behaviour$/, "") || "Behaviour";
  return html`<${Badge} tone=${KIND_TONES[kind] || "gray"}>${label}<//>`;
}

export function BehaviourLink({ behaviour }) {
  if (!behaviour) return null;
  return html`<a href=${behaviourUrl(behaviour)} onClick=${(e) => e.stopPropagation()}>
    <${Badge} tone="violet" title=${behaviour.name}>${behaviour.class}${behaviour.state ? ` · ${behaviour.state}` : ""}<//>
  </a>`;
}

export function Stat({ label, value, hint, icon, tone = "accent", children }) {
  return html`<div class="card stat">
    <div class="label">${label}</div>
    <div class="value">${value}</div>
    ${hint && html`<div class="hint">${hint}</div>`}
    ${icon && html`<div class=${`chip tone-${tone}`}><${Icon} name=${icon} /></div>`}
    ${children}
  </div>`;
}

export function KeyValues({ items }) {
  return html`<dl class="kv">
    ${items.filter(Boolean).map(([key, value]) => html`<dt>${key}</dt><dd>${value}</dd>`)}
  </dl>`;
}

export function Sparkline({ values, tone = "accent" }) {
  const width = 200;
  const height = 36;
  const max = Math.max(1, ...values);
  const step = values.length > 1 ? width / (values.length - 1) : width;
  const points = values.map((v, i) => [i * step, height - 2 - (v / max) * (height - 6)]);
  const line = points.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`).join("");
  const area = `${line}L${width},${height}L0,${height}Z`;
  return html`<svg class="sparkline" viewBox=${`0 0 ${width} ${height}`} preserveAspectRatio="none" style=${`color: var(--${tone})`}>
    <path class="area" d=${area} /><path class="line" d=${line} />
  </svg>`;
}

// Overlays

function useEscape(onClose) {
  useEffect(() => {
    const listener = (e) => e.key === "Escape" && onClose();
    document.addEventListener("keydown", listener);
    return () => document.removeEventListener("keydown", listener);
  }, [onClose]);
}

export function Drawer({ title, onClose, children, footer }) {
  useEscape(onClose);
  return html`<div>
    <div class="overlay" onClick=${onClose}></div>
    <aside class="drawer" role="dialog" aria-label=${typeof title === "string" ? title : "Details"}>
      <header class="drawer-header">
        <h3 class="grow">${title}</h3>
        <button class="btn ghost icon-only" onClick=${onClose} aria-label="Close"><${Icon} name="x" /></button>
      </header>
      <div class="drawer-body">${children}</div>
      ${footer && html`<footer class="drawer-footer">${footer}</footer>`}
    </aside>
  </div>`;
}

export function Modal({ title, onClose, children, footer }) {
  useEscape(onClose);
  return html`<div>
    <div class="overlay" onClick=${onClose}></div>
    <div class="modal" role="dialog" aria-label=${title}>
      <header class="modal-header">
        <h3 class="grow">${title}</h3>
        <button class="btn ghost icon-only" onClick=${onClose} aria-label="Close"><${Icon} name="x" /></button>
      </header>
      <div class="modal-body">${children}</div>
      ${footer && html`<footer class="modal-footer">${footer}</footer>`}
    </div>
  </div>`;
}

// Toasts

const toasts = { items: [], listeners: new Set(), next: 1 };
export function toast(text, kind = "info") {
  const item = { id: toasts.next++, text, kind };
  toasts.items = [...toasts.items, item];
  toasts.listeners.forEach((l) => l());
  setTimeout(() => {
    toasts.items = toasts.items.filter((t) => t !== item);
    toasts.listeners.forEach((l) => l());
  }, kind === "error" ? 6000 : 3000);
}

function Toasts() {
  const [, setVersion] = useState(0);
  useEffect(() => {
    const listener = () => setVersion((v) => v + 1);
    toasts.listeners.add(listener);
    return () => toasts.listeners.delete(listener);
  }, []);
  return html`<div class="toasts" aria-live="polite">
    ${toasts.items.map((t) => html`<div class=${`toast ${t.kind}`} key=${t.id}>${t.text}</div>`)}
  </div>`;
}

export function mountToasts() {
  const element = document.createElement("div");
  document.body.appendChild(element);
  render(html`<${Toasts} />`, element);
}

/** Runs an action of the API, telling the user how it went. */
export async function run(promise, success) {
  try {
    const result = await promise;
    if (success) toast(success);
    return result;
  } catch (error) {
    toast(error.message || String(error), "error");
    return null;
  }
}

// Messages

const DIRECTIONS = {
  in: { icon: "in", tone: "ok", label: "Received" },
  out: { icon: "out", tone: "accent", label: "Sent" },
  unmatched: { icon: "alert", tone: "warn", label: "Unmatched" },
};

export function DirectionChip({ event }) {
  const d = DIRECTIONS[direction(event)];
  return html`<span class=${`dir tone-${d.tone}`} title=${d.label}><${Icon} name=${d.icon} size="sm" /></span>`;
}

export function MessageRow({ event, selected, onSelect, fresh, compact = false }) {
  const message = event.data.message || {};
  const perf = performative(message);
  const dir = direction(event);
  return html`<div class=${`msg ${selected ? "selected" : ""} ${fresh ? "new" : ""}`}
      onClick=${() => onSelect && onSelect(event)} role="button" tabindex="0"
      onKeyDown=${(e) => e.key === "Enter" && onSelect && onSelect(event)}>
    <${DirectionChip} event=${event} />
    <div style="min-width:0">
      <div class="head">
        <span class="muted small">${dir === "out" ? "to" : "from"}</span>
        <span class="peer">${peerOf(event) || "—"}</span>
        ${perf && html`<${Badge} tone="accent">${perf}<//>`}
        ${dir === "unmatched" && html`<${Badge} tone="warn">no behaviour matched<//>`}
        ${!compact && behavioursOf(event).map((b) => html`<${BehaviourLink} behaviour=${b} key=${b.id} />`)}
        ${!compact && message.thread && html`<${Badge} mono title=${"thread " + message.thread}>#${truncate(message.thread, 10)}<//>`}
      </div>
      <div class=${`body ${message.body ? "" : "empty-body"}`}>${message.body ? truncate(message.body, compact ? 70 : 220) : "(empty body)"}</div>
    </div>
    <div class="when"><div>${clock(event.time, false)}</div><div class="small"><${TimeAgo} iso=${event.time} /></div></div>
  </div>`;
}

/** The id of a distributed trace, linked to the tool that shows it (if configured). */
export function TraceLink({ traceId }) {
  const url = traceUrl(traceId);
  const short = html`<span class="mono" title=${traceId}>${traceId.slice(0, 16)}…</span>`;
  return url
    ? html`<a href=${url} target="_blank" rel="noopener" class="row"><${Icon} name="link" size="sm" /> ${short}</a>`
    : html`<span title="Set SPADE_TRACE_URL (or trace_url) to link it to Jaeger, Tempo, Langfuse…">${short}</span>`;
}

export function MessageDetail({ event, onClose, onReply, onConversation }) {
  const message = event.data.message || {};
  const metadata = Object.entries(message.metadata || {});
  const d = DIRECTIONS[direction(event)];
  const body = prettyBody(message.body);
  const behaviours = behavioursOf(event);
  return html`<${Drawer} title=${html`<span class="row"><span class=${`badge tone-${d.tone}`}>${d.label}</span> Message #${event.id}</span>`}
      onClose=${onClose}
      footer=${html`
        ${onConversation && html`<button class="btn" onClick=${() => onConversation(event)}><${Icon} name="sequence" /> Conversation</button>`}
        ${onReply && html`<button class="btn primary" onClick=${() => onReply(event)}><${Icon} name="reply" /> Reply</button>`}
      `}>
    <${KeyValues} items=${[
      ["From", html`<${Jid} jid=${message.sender} />`],
      ["To", html`<${Jid} jid=${message.to} />`],
      ["Time", html`${dateTime(event.time)} <span class="muted">(<${TimeAgo} iso=${event.time} />)</span>`],
      ["Performative", performative(message) ? html`<${Badge} tone="accent">${performative(message)}<//>` : html`<span class="muted">—</span>`],
      ["Thread", message.thread ? html`<span class="mono">${message.thread}</span>` : html`<span class="muted">—</span>`],
      ...(traceIdOf(message) ? [["Trace", html`<${TraceLink} traceId=${traceIdOf(message)} />`]] : []),
      [direction(event) === "out" ? "Sent by" : "Delivered to",
        behaviours.length
          ? html`<span class="row wrap">${behaviours.map((b) => html`<${BehaviourLink} behaviour=${b} key=${b.id} />`)}</span>`
          : html`<span class=${direction(event) === "unmatched" ? "" : "muted"}>${direction(event) === "unmatched"
            ? html`<${Badge} tone="warn">No template matched<//>`
            : direction(event) === "out" ? "the agent (outside its behaviours)" : "—"}</span>`],
    ]} />
    <div>
      <div class="section-title">Body</div>
      ${message.body ? html`<pre class="code">${body}</pre>` : html`<div class="muted">(empty body)</div>`}
    </div>
    <div>
      <div class="section-title">Metadata</div>
      ${metadata.length
        ? html`<table class="table card">
            <tbody>${metadata.map(([k, v]) => html`<tr><td class="mono muted" style="width:40%">${k}</td><td class="mono">${v}</td></tr>`)}</tbody>
          </table>`
        : html`<div class="muted">No metadata</div>`}
    </div>
  <//>`;
}

/** A form to send a message. `initial`: {to, thread, performative, body}. */
export function Composer({ initial = {}, onClose, contacts = [] }) {
  const [to, setTo] = useState(initial.to || "");
  const [body, setBody] = useState(initial.body || "");
  const [thread, setThread] = useState(initial.thread || "");
  const [perf, setPerf] = useState(initial.performative || "");
  const [extra, setExtra] = useState([]);
  const [sending, setSending] = useState(false);
  const toRef = useRef(null);
  useEffect(() => {
    if (!initial.to && toRef.current) toRef.current.focus();
  }, []);

  async function submit(e) {
    e && e.preventDefault();
    const metadata = {};
    if (perf) metadata.performative = perf;
    for (const [key, value] of extra) if (key) metadata[key] = value;
    setSending(true);
    const result = await run(api.post("/spade/api/messages", { to, body, thread: thread || null, metadata }), `Message sent to ${to}`);
    setSending(false);
    if (result) onClose();
  }

  const setExtraAt = (i, pos, value) => setExtra(extra.map((row, j) => (j === i ? (pos ? [row[0], value] : [value, row[1]]) : row)));

  return html`<${Modal} title="New message" onClose=${onClose}
      footer=${html`
        <span class="muted small grow">Ctrl+Enter to send</span>
        <button class="btn" onClick=${onClose}>Cancel</button>
        <button class="btn primary" onClick=${submit} disabled=${sending || !to}><${Icon} name="send" /> Send</button>`}>
    <form class="form" onSubmit=${submit} onKeyDown=${(e) => e.key === "Enter" && (e.ctrlKey || e.metaKey) && submit(e)}>
      <label class="field">To
        <input class="input mono" ref=${toRef} list="spade-contacts" placeholder="agent@server" value=${to} onInput=${(e) => setTo(e.target.value)} required />
        <datalist id="spade-contacts">${contacts.map((c) => html`<option value=${c} />`)}</datalist>
      </label>
      <div class="row">
        <label class="field">Performative
          <select class="input" value=${perf} onChange=${(e) => setPerf(e.target.value)}>
            <option value="">(none)</option>
            ${PERFORMATIVES.map((p) => html`<option value=${p}>${p}</option>`)}
          </select>
        </label>
        <label class="field">Thread
          <div class="row">
            <input class="input mono grow" placeholder="(none)" value=${thread} onInput=${(e) => setThread(e.target.value)} />
            <button type="button" class="btn sm" title="New conversation id" onClick=${() => setThread(newThread())}>New</button>
          </div>
        </label>
      </div>
      <label class="field">Body
        <textarea class="input" rows="5" value=${body} onInput=${(e) => setBody(e.target.value)}></textarea>
      </label>
      <div class="field">
        <div class="row between"><span>Metadata</span>
          <button type="button" class="btn sm ghost" onClick=${() => setExtra([...extra, ["", ""]])}><${Icon} name="plus" size="sm" /> Add</button>
        </div>
        ${extra.map(([key, value], i) => html`<div class="row" key=${i}>
          <input class="input mono grow" placeholder="key" value=${key} onInput=${(e) => setExtraAt(i, 0, e.target.value)} />
          <input class="input mono grow" placeholder="value" value=${value} onInput=${(e) => setExtraAt(i, 1, e.target.value)} />
          <button type="button" class="btn sm ghost icon-only" onClick=${() => setExtra(extra.filter((_, j) => j !== i))} aria-label="Remove"><${Icon} name="x" size="sm" /></button>
        </div>`)}
      </div>
    </form>
  <//>`;
}

/** The JIDs the agent knows: its contacts and the agents it talked to. */
export function useKnownJids() {
  const current = useStore();
  return useMemo(() => {
    const jids = new Set();
    for (const event of current.events) {
      if (event.kind.startsWith("message.")) jids.add(peerOf(event));
      else if (event.kind.startsWith("presence.") && event.data.jid) jids.add(bare(event.data.jid));
    }
    jids.delete("");
    jids.delete(SELF);
    return [...jids].sort();
  }, [current.events.length, current.lastId]);
}

// Events

function b(text) {
  return html`<b>${text}</b>`;
}

/** How an event is shown: its icon, color and text. */
export function describeEvent(event) {
  const extension = describeExtensionEvent(event);
  if (extension) return extension;
  const data = event.data || {};
  const behaviour = data.behaviour || {};
  const message = data.message || {};
  switch (event.kind) {
    case "agent.started":
      return { icon: "power", tone: "ok", text: html`Agent ${b("started")}` };
    case "agent.stopped":
      return { icon: "power", tone: "danger", text: html`Agent ${b("stopping")}` };
    case "message.sent":
      return { icon: "out", tone: "accent", text: html`To ${b(bare(message.to))}${performative(message) ? ` (${performative(message)})` : ""}: ${truncate(message.body, 90)}` };
    case "message.received":
      return { icon: "in", tone: "ok", text: html`From ${b(bare(message.sender))}${performative(message) ? ` (${performative(message)})` : ""}: ${truncate(message.body, 90)}` };
    case "message.unmatched":
      return { icon: "alert", tone: "warn", text: html`No behaviour accepted a message from ${b(bare(message.sender))}: ${truncate(message.body, 60)}` };
    case "behaviour.added":
      return { icon: "plus", tone: "gray", text: html`Behaviour ${b(behaviour.class)} added` };
    case "behaviour.started":
      return { icon: "play", tone: "violet", text: html`Behaviour ${b(behaviour.class)} started` };
    case "behaviour.ended":
      return data.killed
        ? { icon: "skull", tone: "danger", text: html`Behaviour ${b(behaviour.class)} killed${data.exit_code !== null && data.exit_code !== undefined ? ` (exit code ${data.exit_code})` : ""}` }
        : { icon: "check", tone: "teal", text: html`Behaviour ${b(behaviour.class)} finished${data.exit_code !== null && data.exit_code !== undefined ? ` (exit code ${data.exit_code})` : ""}` };
    case "behaviour.removed":
      return { icon: "x", tone: "gray", text: html`Behaviour ${b(behaviour.class)} removed` };
    case "behaviour.fsm.state":
      return { icon: "fsm", tone: "pink", text: html`${b(behaviour.class)} runs state ${b(data.state)}` };
    case "behaviour.fsm.transition":
      return { icon: "fsm", tone: "pink", text: html`${b(behaviour.class)}: ${b(data.source)} → ${b(data.dest)}` };
    case "presence.changed":
      return { icon: "presence", tone: "teal", text: html`${b(data.jid)} is ${presenceLabel(data).toLowerCase()}${data.status ? ` — “${data.status}”` : ""}` };
    case "presence.own":
      return { icon: "presence", tone: "teal", text: html`My presence: ${b(presenceLabel(data))}${data.status ? ` — “${data.status}”` : ""}` };
    case "presence.subscription": {
      const verbs = data.direction === "in"
        ? { subscribe: "asks to subscribe to my presence", subscribed: "accepted my subscription", unsubscribe: "unsubscribed from my presence", unsubscribed: "rejected or cancelled my subscription" }
        : { subscribe: "subscription requested", subscribed: "subscription approved", unsubscribe: "unsubscribed", unsubscribed: "subscription rejected" };
      return { icon: data.direction === "in" ? "user-plus" : "user-minus", tone: "info", text: html`${b(data.jid)} ${verbs[data.type] || data.type}` };
    }
    case "log": {
      const tones = { DEBUG: "gray", INFO: "info", WARNING: "warn", ERROR: "danger", CRITICAL: "danger" };
      return { icon: "terminal", tone: tones[data.level] || "gray", text: html`${b(data.level)} <span class="mono muted">${data.logger}</span> ${truncate(data.text, 120)}` };
    }
    case "barrier.waiting":
      return { icon: "hand", tone: "warn", text: html`Waiting at barrier ${b(data.barrier)} for ${countOf(data.missing) ? `${countOf(data.missing)} of ${countOf(data.parties)} agents` : "nobody"}` };
    case "barrier.arrived":
      return { icon: "user-plus", tone: "info", text: html`${b(data.jid)}${data.agents > 1 ? ` and ${data.agents - 1} more` : ""} at barrier ${b(data.barrier)}${countOf(data.missing) ? ` (${countOf(data.missing)} missing)` : ""}` };
    case "barrier.released":
      return { icon: "play", tone: "ok", text: html`Everybody is at barrier ${b(data.barrier)}: the behaviours begin` };
    case "barrier.timeout":
      return { icon: "alert", tone: "danger", text: html`Barrier ${b(data.barrier)} timed out: ${countOf(data.missing)} agents did not arrive` };
    case "presence.roster":
      return { icon: "list", tone: "gray", text: html`Roster updated (${data.contacts} contacts)` };
    default:
      return { icon: "zap", tone: "gray", text: html`${b(event.kind)} ${truncate(JSON.stringify(data), 120)}` };
  }
}

/** How many: a number, or the length of a list (the events of older versions). */
function countOf(value) {
  return Array.isArray(value) ? value.length : value || 0;
}

/** Whether the agent is alive, stopped or waiting at its barrier. */
export function AgentState({ agent, dot = false }) {
  if (!agent.alive) return html`<${Badge} tone="danger">stopped<//>`;
  const barrier = agent.barrier;
  if (barrier && barrier.waiting) {
    const shown = barrier.missing.slice(0, 20).join(", ") + (barrier.missing.length > 20 ? ` and ${barrier.missing.length - 20} more` : "");
    return html`<${Badge} tone="warn" title=${`Its behaviours wait for ${shown}`}><${Icon} name="hand" size="sm" /> waiting at ${barrier.name} (${barrier.missing.length} missing)<//>`;
  }
  return html`<${Badge} tone="ok">${dot && html`<span class="dot ok"></span> `}alive<//>`;
}

export function EventRow({ event, onClick }) {
  const { icon, tone, text } = describeEvent(event);
  return html`<div class=${`event ${onClick ? "clickable" : ""}`} onClick=${onClick && (() => onClick(event))}>
    <span class=${`chip tone-${tone}`}><${Icon} name=${icon} /></span>
    <div class="text">${text}</div>
    <span class="when" title=${dateTime(event.time)}>${clock(event.time, false)}</span>
  </div>`;
}

export function EventDetail({ event, onClose }) {
  const { text } = describeEvent(event);
  return html`<${Drawer} title=${html`Event #${event.id} <span class="badge tone-gray mono">${event.kind}</span>`} onClose=${onClose}>
    <div>${text}</div>
    <${KeyValues} items=${[["Time", dateTime(event.time)], ["Kind", html`<span class="mono">${event.kind}</span>`]]} />
    <div><div class="section-title">Data</div><pre class="code">${JSON.stringify(event.data, null, 2)}</pre></div>
  <//>`;
}
