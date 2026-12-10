// A behaviour: its state, template, messages, lifecycle and (for a FSM) its graph.
import { html, useState, useMemo, useResource, useTick, api, dateTime, clock, timeAgo, duration } from "../lib.js";
import {
  Icon, Badge, Card, Empty, Loading, ErrorBox, Stat, TimeAgo, StatusBadge, KindBadge,
  KeyValues, MessageRow, MessageDetail, EventRow, EventDetail, Composer, useKnownJids, run,
} from "../ui.js";
import { FsmGraph } from "../diagrams.js";
import { BehaviourPanels } from "../extensions.js";

function Countdown({ iso }) {
  useTick(500);
  if (!iso) return html`<span class="muted">—</span>`;
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  return html`<span title=${dateTime(iso)}>${seconds > 0 ? "in " + duration(seconds) : timeAgo(iso)}</span>`;
}

function Fsm({ fsm, events }) {
  const transitions = events.filter((e) => e.kind === "behaviour.fsm.transition");
  const states = events.filter((e) => e.kind === "behaviour.fsm.state");
  const visited = new Set(states.map((e) => e.data.state));
  const taken = new Set(transitions.map((e) => `${e.data.source}→${e.data.dest}`));
  const lastTransition = transitions[transitions.length - 1];
  const last = lastTransition ? `${lastTransition.data.source}→${lastTransition.data.dest}` : null;
  return html`<${Card} title="Finite-state machine" icon="fsm" flush
      actions=${html`<${Badge} tone="pink">current: ${fsm.current || "—"}<//><${Badge}>${fsm.count} states · ${fsm.transitions.length} transitions<//>`}>
    <${FsmGraph} fsm=${fsm} visited=${visited} taken=${taken} last=${last} />
    <div class="legend">
      <span><i style="background:var(--accent)"></i>current state / transitions taken</span>
      <span><i style="border:1.5px solid var(--accent)"></i>visited</span>
      <span><i style="border:3px double var(--border-strong)"></i>final (no transitions out)</span>
      ${fsm.unknown.length > 0 && html`<span class="tone-warn badge">unknown states: ${fsm.unknown.join(", ")}</span>`}
    </div>
    <div style="border-top:1px solid var(--border)">
      <div class="toolbar"><b>Transitions</b><span class="muted small">${transitions.length} taken (most recent first)</span></div>
      ${transitions.length === 0
        ? html`<${Empty} icon="fsm" title="No transitions yet">${fsm.current ? html`Running state <b>${fsm.current}</b>.` : ""}<//>`
        : html`<div class="scroll" style="max-height:260px"><table class="table"><tbody>${transitions.slice().reverse().slice(0, 200).map((e) => html`<tr key=${e.id}>
            <td class="mono small muted nowrap" style="width:120px">${clock(e.time)}</td>
            <td><b>${e.data.source}</b> <span class="muted">→</span> <b>${e.data.dest}</b></td>
            <td class="small muted nowrap" style="text-align:right">${timeAgo(e.time)}</td>
          </tr>`)}</tbody></table></div>`}
    </div>
  <//>`;
}

export default function BehaviourPage({ data }) {
  const resource = useResource(`/spade/api/behaviours/${data.id}`, ["behaviour", "message"], 2000);
  const known = useKnownJids();
  const [selected, setSelected] = useState(null);
  const [selectedEvent, setSelectedEvent] = useState(null);
  const [composer, setComposer] = useState(null);
  const events = resource.data ? resource.data.events : [];
  const messages = useMemo(() => events.filter((e) => e.kind.startsWith("message.")), [events]);
  const lifecycle = useMemo(() => events.filter((e) => !e.kind.startsWith("message.")), [events]);

  if (resource.error && !resource.data) return html`<${ErrorBox} error=${resource.error} />`;
  if (!resource.data) return html`<div class="card"><${Loading} rows=${4} /></div>`;
  const b = resource.data.behaviour;
  const sent = messages.filter((e) => e.kind === "message.sent").length;
  const kill = () => confirm(`Kill the behaviour ${b.class}?`) && run(api.post(`/spade/api/behaviours/${b.id}/kill`), `${b.class} killed`);

  return html`<div class="stack fade-in">
    <section class="card hero">
      <span class="stat"><span class="chip tone-violet" style="position:static"><${Icon} name=${b.fsm ? "fsm" : "behaviour"} size="lg" /></span></span>
      <div class="grow">
        <div class="row wrap"><h2>${b.class}</h2><${KindBadge} kind=${b.kind} /><${StatusBadge} status=${b.status} /></div>
        <div class="mono muted small">${b.module}.${b.class} · #${b.id}</div>
        ${b.doc && html`<div class="small" style="margin-top:4px">${b.doc}</div>`}
      </div>
      <div class="row">
        <a class="btn" href=${`/spade/messages/?behaviour=${b.id}`}><${Icon} name="messages" /> Messages</a>
        ${b.status === "running" && html`<button class="btn danger" onClick=${kill}><${Icon} name="skull" /> Kill</button>`}
      </div>
    </section>

    <div class="grid stats">
      <${Stat} label="Mailbox" value=${b.mailbox} icon="inbox" tone=${b.mailbox ? "warn" : "gray"} hint="messages waiting for receive()" />
      <${Stat} label="Received" value=${messages.length - sent} icon="in" tone="ok" hint="messages delivered to it" />
      <${Stat} label="Sent" value=${sent} icon="out" tone="accent" hint="messages it sent" />
      <${Stat} label=${b.ended_at ? "Ended" : "Started"} value=${html`<span style="font-size:18px"><${TimeAgo} iso=${b.ended_at || b.started_at} /></span>`} icon="clock" tone="teal"
        hint=${b.ended_at ? `exit code: ${b.exit_code === null ? "None" : b.exit_code}` : b.started_at ? dateTime(b.started_at) : "not started yet"} />
      ${b.period !== undefined && html`<${Stat} label="Next run" value=${html`<span style="font-size:18px"><${Countdown} iso=${b.next_activation} /></span>`} icon="clock" tone="info" hint=${`every ${b.period}s`} />`}
      ${b.timeout !== undefined && html`<${Stat} label="Runs at" value=${html`<span style="font-size:18px"><${Countdown} iso=${b.timeout} /></span>`} icon="clock" tone="warn" hint=${dateTime(b.timeout)} />`}
    </div>

    ${b.fsm && html`<${Fsm} fsm=${b.fsm} events=${lifecycle} />`}
    <${BehaviourPanels} behaviour=${b} />

    <div class="grid main-side">
      <${Card} title="Messages" icon="messages" flush actions=${html`<${Badge}>${messages.length}<//>`}>
        ${messages.length === 0
          ? html`<${Empty} icon="messages" title="No messages">The messages this behaviour sends or receives will appear here.<//>`
          : html`<div class="scroll" style="max-height:520px">${messages.slice().reverse().map((e) => html`<${MessageRow} key=${e.id} event=${e} selected=${selected && selected.id === e.id} onSelect=${setSelected} />`)}</div>`}
      <//>
      <div class="stack">
        <${Card} title="Details" icon="code">
          <${KeyValues} items=${[
            ["Kind", b.kind],
            ["Status", html`<${StatusBadge} status=${b.status} />`],
            ["Started", b.started_at ? dateTime(b.started_at) : "—"],
            b.ended_at && ["Ended", dateTime(b.ended_at)],
            (b.status === "done" || b.status === "killed") && ["Exit code", html`<span class="mono">${String(b.exit_code)}</span>`],
            b.period !== undefined && ["Period", `${b.period} s`],
            b.fsm && ["Initial state", b.fsm.initial || "—"],
          ]} />
          <div style="margin-top:14px">
            <div class="section-title">Template</div>
            ${b.template
              ? html`<pre class="code">${b.template}</pre>`
              : html`<div class="small"><${Badge} tone="warn">No template<//> <span class="muted">It receives every message that no other template takes first: if it never calls <code>receive()</code>, its mailbox grows.</span></div>`}
          </div>
        <//>
        <${Card} title="Lifecycle" icon="activity" flush>
          ${lifecycle.length === 0
            ? html`<${Empty} icon="activity" title="No events" />`
            : html`<div class="scroll" style="max-height:360px">${lifecycle.slice().reverse().map((e) => html`<${EventRow} key=${e.id} event=${e} onClick=${setSelectedEvent} />`)}</div>`}
        <//>
      </div>
    </div>
    ${selected && html`<${MessageDetail} event=${selected} onClose=${() => setSelected(null)}
        onReply=${(e) => { setSelected(null); setComposer({ to: e.kind === "message.sent" ? e.data.message.to : e.data.message.sender, thread: e.data.message.thread || "" }); }} />`}
    ${selectedEvent && html`<${EventDetail} event=${selectedEvent} onClose=${() => setSelectedEvent(null)} />`}
    ${composer && html`<${Composer} initial=${composer} contacts=${known} onClose=${() => setComposer(null)} />`}
  </div>`;
}
