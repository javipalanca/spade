// Another agent: its presence and subscription, and the conversation with it.
import {
  html, useState, useMemo, useRef, useEffect, useResource, useStore, api, bare,
  presenceLabel, performative, clock, PERFORMATIVES, direction, truncate, prettyBody,
} from "../lib.js";
import {
  Icon, Avatar, Badge, Card, Empty, Loading, PresenceDot, EventRow, MessageDetail,
  KeyValues, TimeAgo, run, BehaviourLink,
} from "../ui.js";

const SUBSCRIPTIONS = {
  both: ["ok", "Both", "We see each other's presence"],
  to: ["info", "To", "I see its presence; it does not see mine"],
  from: ["warn", "From", "It sees my presence; I do not see its presence"],
  none: ["gray", "None", "No presence is shared"],
};

function ContactActions({ jid, contact }) {
  const action = (name, text) => run(api.post(`/spade/api/contacts/${encodeURIComponent(jid)}/${name}`), text);
  const seesIt = contact && (contact.subscription === "both" || contact.subscription === "to");
  const seesMe = contact && (contact.subscription === "both" || contact.subscription === "from");
  return html`<div class="row wrap">
    ${contact && contact.pending && html`
      <button class="btn primary" onClick=${() => action("approve", `Approved ${jid}`)}><${Icon} name="check" /> Approve</button>
      <button class="btn danger" onClick=${() => action("reject", `Rejected ${jid}`)}><${Icon} name="ban" /> Reject</button>`}
    ${seesIt || (contact && contact.ask)
      ? html`<button class="btn" onClick=${() => confirm(`Unsubscribe from ${jid}?`) && action("unsubscribe", `Unsubscribed from ${jid}`)}><${Icon} name="user-minus" /> Unsubscribe</button>`
      : html`<button class="btn" onClick=${() => action("subscribe", `Subscription requested to ${jid}`)}><${Icon} name="user-plus" /> Subscribe</button>`}
    ${seesMe && !contact.pending && html`<button class="btn ghost" title="Stop sharing my presence with it" onClick=${() => confirm(`Stop sharing your presence with ${jid}?`) && action("reject", `${jid} no longer sees your presence`)}><${Icon} name="ban" /> Hide my presence</button>`}
  </div>`;
}

function Chat({ jid, messages, onSelect }) {
  const end = useRef(null);
  const [body, setBody] = useState("");
  const [perf, setPerf] = useState("");
  const [thread, setThread] = useState("");
  const [sending, setSending] = useState(false);
  useEffect(() => {
    if (end.current) end.current.scrollTop = end.current.scrollHeight;
  }, [messages.length]);
  const send = async (e) => {
    e && e.preventDefault();
    if (!body.trim()) return;
    setSending(true);
    const result = await run(api.post("/spade/api/messages", {
      to: jid, body, thread: thread || null, metadata: perf ? { performative: perf } : {},
    }));
    setSending(false);
    if (result) setBody("");
  };
  const threads = [...new Set(messages.map((e) => e.data.message.thread).filter(Boolean))];
  return html`<${Card} title="Conversation" icon="messages" flush
      actions=${html`<a class="btn sm" href=${`/spade/messages/?with=${encodeURIComponent(jid)}`}><${Icon} name="list" size="sm" /> In messages</a>`}>
    <div class="bubbles scroll" ref=${end} style="max-height:520px; min-height:200px">
      ${messages.length === 0
        ? html`<${Empty} icon="messages" title="No messages with this agent yet">Write the first one below.<//>`
        : messages.map((e) => {
          const message = e.data.message;
          const out = direction(e) === "out";
          return html`<div key=${e.id} class=${`bubble ${out ? "out" : ""}`} onClick=${() => onSelect(e)} title="Click for details">
            <div class="text">${truncate(prettyBody(message.body), 600) || html`<i class="muted">(empty body)</i>`}</div>
            <div class="meta">
              ${performative(message) && html`<${Badge} tone="accent">${performative(message)}<//>`}
              ${direction(e) === "unmatched" && html`<${Badge} tone="warn">unmatched<//>`}
              ${(e.data.behaviour ? [e.data.behaviour] : e.data.behaviours || []).map((b) => html`<${BehaviourLink} behaviour=${b} key=${b.id} />`)}
              <span>${clock(e.time, false)}</span>
            </div>
          </div>`;
        })}
    </div>
    <form class="toolbar" style="border-top:1px solid var(--border);border-bottom:0;align-items:flex-end" onSubmit=${send}>
      <div class="form grow" style="gap:8px">
        <div class="row">
          <select class="input" value=${perf} onChange=${(e) => setPerf(e.target.value)} aria-label="Performative">
            <option value="">(no performative)</option>
            ${PERFORMATIVES.map((p) => html`<option value=${p}>${p}</option>`)}
          </select>
          <input class="input mono grow" list="spade-threads" placeholder="thread (optional)" value=${thread} onInput=${(e) => setThread(e.target.value)} />
          <datalist id="spade-threads">${threads.map((t) => html`<option value=${t} />`)}</datalist>
        </div>
        <textarea class="input" rows="2" style="min-height:44px" placeholder=${`Message to ${jid}… (Ctrl+Enter to send)`} value=${body}
          onInput=${(e) => setBody(e.target.value)} onKeyDown=${(e) => e.key === "Enter" && (e.ctrlKey || e.metaKey) && send(e)}></textarea>
      </div>
      <button class="btn primary" type="submit" disabled=${sending || !body.trim()}><${Icon} name="send" /> Send</button>
    </form>
  <//>`;
}

export default function ContactPage({ data }) {
  const jid = data.jid;
  const store = useStore();
  const contactResource = useResource(`/spade/api/contacts/${encodeURIComponent(jid)}`, ["presence"]);
  const messagesResource = useResource(`/spade/api/messages?with=${encodeURIComponent(jid)}&limit=1000`, ["message"]);
  const [selected, setSelected] = useState(null);
  const contact = contactResource.data ? contactResource.data.contact : null;
  const notFound = contactResource.error && contactResource.error.status === 404;
  const messages = messagesResource.data ? messagesResource.data.events : [];
  const history = useMemo(
    () => store.events.filter((e) => e.kind.startsWith("presence.") && e.data.jid && bare(e.data.jid) === jid).reverse(),
    [store.events.length, jid],
  );

  if (contactResource.loading && !contactResource.data) return html`<div class="card"><${Loading} rows=${4} /></div>`;
  const sub = contact ? SUBSCRIPTIONS[contact.subscription] || SUBSCRIPTIONS.none : SUBSCRIPTIONS.none;
  return html`<div class="stack fade-in">
    <section class="card hero">
      <${Avatar} jid=${jid} presence=${contact ? contact.presence : undefined} size="lg" />
      <div class="grow">
        <div class="row wrap"><h2 class="mono">${jid}</h2>
          ${contact && contact.name && contact.name !== jid && html`<span class="muted">${contact.name}</span>`}
          <${Badge} tone=${sub[0]} title=${sub[2]}>subscription: ${sub[1]}<//>
          ${contact && contact.ask && html`<${Badge} tone="warn">waiting for approval<//>`}
          ${contact && contact.pending && html`<${Badge} tone="warn">asks to see my presence<//>`}
        </div>
        <div class="meta">
          ${contact
            ? html`<span><${PresenceDot} presence=${contact.presence} /> ${presenceLabel(contact.presence)}${contact.presence.status ? ` — “${contact.presence.status}”` : ""}</span>
              ${contact.groups.length > 0 && html`<span>groups: ${contact.groups.join(", ")}</span>`}`
            : html`<span>${notFound ? "Not in the roster of the agent" : ""}</span>`}
          <span><${Icon} name="messages" size="sm" /> ${messages.length} messages</span>
        </div>
      </div>
      <${ContactActions} jid=${jid} contact=${contact} />
    </section>
    <div class="grid main-side">
      <${Chat} jid=${jid} messages=${messages} onSelect=${setSelected} />
      <div class="stack">
        <${Card} title="Resources" icon="presence" flush>
          ${!contact || contact.resources.length === 0
            ? html`<${Empty} icon="presence" title="No presence received">${sub[2]}.<//>`
            : html`<table class="table"><thead><tr><th>Resource</th><th>Presence</th><th>Priority</th></tr></thead><tbody>
                ${contact.resources.map((r) => html`<tr key=${r.resource}>
                  <td class="mono">${r.resource || "—"}</td>
                  <td><span class="row"><${PresenceDot} presence=${r} /> ${presenceLabel(r)}</span>${r.status && html`<div class="small muted">${r.status}</div>`}</td>
                  <td>${r.priority}</td></tr>`)}
              </tbody></table>`}
        <//>
        <${Card} title="Presence history" icon="clock" flush>
          ${history.length === 0
            ? html`<${Empty} icon="clock" title="No changes yet" />`
            : html`<div class="scroll" style="max-height:380px">${history.map((e) => html`<${EventRow} key=${e.id} event=${e} />`)}</div>`}
        <//>
      </div>
    </div>
    ${selected && html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)} />`}
  </div>`;
}
