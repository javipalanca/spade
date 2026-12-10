// The presence of the agent, its roster and its subscriptions.
import {
  html, useState, useEffect, useMemo, useResource, useStore, api, presenceLabel,
  SHOW_OPTIONS, contactUrl,
} from "../lib.js";
import { Icon, Avatar, Badge, Card, Empty, Loading, ErrorBox, PresenceDot, EventRow, run } from "../ui.js";

function OwnPresence({ presence }) {
  const [available, setAvailable] = useState(presence.type === "available");
  const [show, setShow] = useState(presence.show === "none" ? "chat" : presence.show);
  const [status, setStatus] = useState(presence.status || "");
  const [priority, setPriority] = useState(presence.priority || 0);
  useEffect(() => {
    setAvailable(presence.type === "available");
    setShow(presence.show === "none" ? "chat" : presence.show);
    setStatus(presence.status || "");
    setPriority(presence.priority || 0);
  }, [presence.type, presence.show, presence.status, presence.priority]);
  const apply = (e) => {
    e.preventDefault();
    run(api.post("/spade/api/presence", { available, show, status, priority: Number(priority) || 0 }), "Presence updated");
  };
  return html`<${Card} title="My presence" icon="presence" actions=${html`<span class="row small"><${PresenceDot} presence=${presence} /> ${presenceLabel(presence)}</span>`}>
    <form class="form" onSubmit=${apply}>
      <div class="segmented" style="align-self:flex-start">
        <button type="button" class=${available ? "active" : ""} onClick=${() => setAvailable(true)}><span class="dot ok"></span> Available</button>
        <button type="button" class=${!available ? "active" : ""} onClick=${() => setAvailable(false)}><span class="dot"></span> Unavailable</button>
      </div>
      ${available && html`
        <label class="field">Show
          <div class="choices">
            ${SHOW_OPTIONS.filter((o) => o.value !== "none").map((o) => html`<button type="button" class=${show === o.value ? "active" : ""} onClick=${() => setShow(o.value)}>
              <span class=${`dot ${o.tone}`}></span> ${o.label}</button>`)}
          </div>
        </label>
        <div class="row">
          <label class="field" style="flex:3">Status
            <input class="input" placeholder="What is the agent doing?" value=${status} onInput=${(e) => setStatus(e.target.value)} />
          </label>
          <label class="field" style="flex:1">Priority
            <input class="input" type="number" min="-128" max="127" value=${priority} onInput=${(e) => setPriority(e.target.value)} />
          </label>
        </div>`}
      <div><button class="btn primary" type="submit"><${Icon} name="check" /> Apply</button></div>
    </form>
  <//>`;
}

function AddContact() {
  const [jid, setJid] = useState("");
  const submit = async (e) => {
    e.preventDefault();
    const value = jid.trim();
    if (!value) return;
    if (await run(api.post(`/spade/api/contacts/${encodeURIComponent(value)}/subscribe`), `Subscription requested to ${value}`)) setJid("");
  };
  return html`<${Card} title="Add a contact" icon="user-plus">
    <form class="form" onSubmit=${submit}>
      <label class="field">JID
        <input class="input mono" placeholder="agent@server" value=${jid} onInput=${(e) => setJid(e.target.value)} />
        <span class="help">A subscription request is sent: when the other agent approves it, you see its presence.</span>
      </label>
      <div><button class="btn primary" type="submit" disabled=${!jid.includes("@")}><${Icon} name="user-plus" /> Subscribe</button></div>
    </form>
  <//>`;
}

const SUBSCRIPTION_TONES = { both: "ok", to: "info", from: "warn", none: "gray" };

function Roster({ contacts }) {
  const action = (jid, name, text) => run(api.post(`/spade/api/contacts/${encodeURIComponent(jid)}/${name}`), text);
  const pending = contacts.filter((c) => c.pending);
  return html`<div class="stack">
    ${pending.length > 0 && html`<${Card} title="Subscription requests" icon="user-plus" flush actions=${html`<${Badge} tone="warn">${pending.length}<//>`}>
      <ul class="list">${pending.map((c) => html`<li key=${c.jid}><div class="item">
        <${Avatar} jid=${c.jid} />
        <div class="grow"><a class="title mono" href=${contactUrl(c.jid)}>${c.jid}</a><div class="sub">wants to see your presence</div></div>
        <div class="side">
          <button class="btn sm primary" onClick=${() => action(c.jid, "approve", `Approved ${c.jid}`)}><${Icon} name="check" size="sm" /> Approve</button>
          <button class="btn sm danger" onClick=${() => action(c.jid, "reject", `Rejected ${c.jid}`)}><${Icon} name="ban" size="sm" /> Reject</button>
        </div>
      </div></li>`)}</ul>
    <//>`}
    <${Card} title="Roster" icon="list" flush actions=${html`<${Badge}>${contacts.length}<//>`}>
      ${contacts.length === 0
        ? html`<${Empty} icon="presence" title="The roster is empty">Add a contact to subscribe to its presence.<//>`
        : html`<table class="table">
          <thead><tr><th>Contact</th><th>Presence</th><th>Subscription</th><th>Resources</th><th></th></tr></thead>
          <tbody>${contacts.map((c) => html`<tr key=${c.jid} class="clickable" onClick=${() => (location.href = contactUrl(c.jid))}>
            <td><div class="row"><${Avatar} jid=${c.jid} presence=${c.presence} size="sm" />
              <div style="min-width:0"><div class="mono"><a href=${contactUrl(c.jid)}>${c.jid}</a></div>
              ${c.name && c.name !== c.jid && html`<div class="small muted">${c.name}</div>`}
              ${c.groups.length > 0 && html`<div class="small muted">${c.groups.join(", ")}</div>`}</div></div></td>
            <td><div class="row"><${PresenceDot} presence=${c.presence} /> ${presenceLabel(c.presence)}</div>
              ${c.presence.status && html`<div class="small muted">${c.presence.status}</div>`}</td>
            <td><div class="row wrap">
              <${Badge} tone=${SUBSCRIPTION_TONES[c.subscription] || "gray"}>${c.subscription}<//>
              ${c.ask && html`<${Badge} tone="warn" title="Waiting for the contact to approve it">${c.ask} pending<//>`}
              ${c.pending && html`<${Badge} tone="warn">asks<//>`}
            </div></td>
            <td>${c.resources.length}</td>
            <td style="text-align:right" onClick=${(e) => e.stopPropagation()}>
              ${c.subscription === "both" || c.subscription === "to" || c.ask
                ? html`<button class="btn sm" onClick=${() => confirm(`Unsubscribe from ${c.jid}?`) && action(c.jid, "unsubscribe", `Unsubscribed from ${c.jid}`)}>Unsubscribe</button>`
                : html`<button class="btn sm" onClick=${() => action(c.jid, "subscribe", `Subscription requested to ${c.jid}`)}>Subscribe</button>`}
            </td>
          </tr>`)}</tbody>
        </table>`}
    <//>
  </div>`;
}

export default function PresencePage() {
  const store = useStore();
  const resource = useResource("/spade/api/contacts", ["presence"]);
  const history = useMemo(() => {
    const list = [];
    for (let i = store.events.length - 1; i >= 0 && list.length < 80; i--) if (store.events[i].kind.startsWith("presence.")) list.push(store.events[i]);
    return list;
  }, [store.events.length]);
  if (resource.error && !resource.data) return html`<${ErrorBox} error=${resource.error} />`;
  if (!resource.data) return html`<div class="card"><${Loading} rows=${4} /></div>`;
  const { presence, contacts, approve_all: approveAll } = resource.data;
  return html`<div class="grid main-side fade-in">
    <div class="stack">
      ${approveAll && html`<div class="alert alert-info"><${Icon} name="check" /><span>This agent approves every subscription request automatically (<code>approve_all</code>).</span></div>`}
      <${Roster} contacts=${contacts} />
      <${Card} title="Presence activity" icon="activity" flush>
        ${history.length === 0
          ? html`<${Empty} icon="activity" title="No presence events yet" />`
          : html`<div class="scroll" style="max-height:420px">${history.map((e) => html`<${EventRow} key=${e.id} event=${e} />`)}</div>`}
      <//>
    </div>
    <div class="stack">
      <${OwnPresence} presence=${presence} />
      <${AddContact} />
    </div>
  </div>`;
}
