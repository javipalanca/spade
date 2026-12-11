// The logs of the agents (the "log" events): a live list with filters by level,
// logger, behaviour, agent and text. Used by the page of an agent and by the
// view of the whole process.
import { html, useState, useMemo, clock, dateTime, getQuery, setQuery, useEffect } from "./lib.js";
import { Icon, Badge, Empty, Drawer, KeyValues } from "./ui.js";

export const LEVELS = [
  ["DEBUG", 10, "gray"],
  ["INFO", 20, "info"],
  ["WARNING", 30, "warn"],
  ["ERROR", 40, "danger"],
  ["CRITICAL", 50, "danger"],
];

export function levelTone(levelno) {
  let tone = "gray";
  for (const [, number, t] of LEVELS) if (levelno >= number) tone = t;
  return tone;
}

const PAGE = 200;

function LogDetail({ event, onClose, agentColumn }) {
  const d = event.data;
  const items = [
    ["Time", dateTime(event.time)],
    ["Level", html`<${Badge} tone=${levelTone(d.levelno)}>${d.level}<//>`],
    ["Logger", html`<span class="mono">${d.logger}</span>`],
    ["Source", html`<span class="mono">${d.source}</span> in <span class="mono">${d.function}()</span>`],
    ["Thread", d.thread],
  ];
  if (agentColumn && event.agent) items.unshift(["Agent", html`<span class="mono">${event.agent}</span>`]);
  if (d.behaviour) items.push(["Behaviour", html`<a href=${agentColumn ? "#" : `/spade/behaviours/${d.behaviour.id}/`}>${d.behaviour.class}</a> <span class="muted">#${d.behaviour.id}</span>`]);
  return html`<${Drawer} title=${html`Log <span class=${`badge tone-${levelTone(d.levelno)}`}>${d.level}</span>`} onClose=${onClose}>
    <pre class="code log-text">${d.text}</pre>
    <${KeyValues} items=${items} />
    ${d.exception && html`<div><div class="section-title">Exception</div><pre class="code">${d.exception}</pre></div>`}
  <//>`;
}

function LogRow({ event, onSelect, agentColumn, fresh }) {
  const d = event.data;
  const tone = levelTone(d.levelno);
  return html`<div class=${`log-row ${fresh ? "fresh" : ""}`} onClick=${() => onSelect(event)}>
    <span class="when mono" title=${dateTime(event.time)}>${clock(event.time)}</span>
    <span class=${`badge tone-${tone} level`}>${d.level}</span>
    ${agentColumn && html`<span class="mono agent ellipsis" title=${event.agent || "process"}>${event.agent ? event.agent.split("@")[0] : "—"}</span>`}
    <span class="mono logger ellipsis" title=${d.logger}>${d.logger}</span>
    <span class="text">${d.text}${d.exception && html` <${Badge} tone="danger">traceback<//>`}</span>
    ${d.behaviour && html`<span class="badge tone-violet behaviour ellipsis" title=${`${d.behaviour.class} #${d.behaviour.id}`}>${d.behaviour.class}</span>`}
  </div>`;
}

function useLogFilters() {
  const query = getQuery();
  const [filters, setFilters] = useState({
    level: query.level || "INFO",
    q: query.q || "",
    logger: query.logger || "",
    behaviour: query.behaviour || "",
    agent: query.agent || "",
  });
  useEffect(() => {
    setQuery({ ...getQuery(), level: filters.level === "INFO" ? "" : filters.level, q: filters.q, logger: filters.logger, behaviour: filters.behaviour, agent: filters.agent });
  }, [filters]);
  return [filters, (changes) => setFilters({ ...filters, ...changes })];
}

function Select({ value, onChange, label, options }) {
  return html`<select class="input" value=${value} onChange=${(e) => onChange(e.target.value)} aria-label=${label}>
    <option value="">${label}</option>
    ${options.map(([v, text]) => html`<option value=${v}>${text}</option>`)}
  </select>`;
}

/**
 * The logs, newest first, with their filters. `events` are "log" events (with an
 * `agent` field when `agentColumn`); `effectiveLevel` is the lowest level captured.
 */
export function LogList({ events, agentColumn = false, effectiveLevel, exportUrl, actions }) {
  const [filters, setFilter] = useLogFilters();
  const [selected, setSelected] = useState(null);
  const [paused, setPaused] = useState(null);
  const [shown, setShown] = useState(PAGE);

  const all = useMemo(
    () => (paused === null ? events : events.filter((e) => e.id <= paused.id)),
    [events, paused],
  );
  const minimum = (LEVELS.find(([name]) => name === filters.level) || LEVELS[1])[1];
  const options = useMemo(() => {
    const loggers = new Set();
    const behaviours = new Map();
    const agents = new Set();
    for (const e of all) {
      loggers.add(e.data.logger);
      if (e.data.behaviour) behaviours.set(String(e.data.behaviour.id), e.data.behaviour);
      if (e.agent) agents.add(e.agent);
    }
    return {
      loggers: [...loggers].sort().map((l) => [l, l]),
      behaviours: [...behaviours.values()].map((b) => [String(b.id), `${b.class} (#${b.id})`]),
      agents: [...agents].sort().map((a) => [a, a]),
    };
  }, [all.length]);
  const counts = useMemo(() => {
    const c = {};
    for (const [name, number] of LEVELS) c[name] = all.filter((e) => e.data.levelno >= number).length;
    return c;
  }, [all.length]);
  const q = filters.q.trim().toLowerCase();
  const logs = all.filter((e) => {
    const d = e.data;
    if (d.levelno < minimum) return false;
    if (filters.logger && d.logger !== filters.logger && !d.logger.startsWith(filters.logger + ".")) return false;
    if (filters.behaviour && !(d.behaviour && String(d.behaviour.id) === filters.behaviour)) return false;
    if (filters.agent && (e.agent || "") !== filters.agent) return false;
    if (q && !`${d.text} ${d.logger} ${d.exception || ""}`.toLowerCase().includes(q)) return false;
    return true;
  });
  const newest = logs.slice().reverse();
  const filtered = filters.q || filters.logger || filters.behaviour || filters.agent;

  return html`<section class=${`card ${agentColumn ? "with-agent" : ""}`}>
    <div class="toolbar">
      <div class="segmented">
        ${LEVELS.slice(0, 4).map(([name]) => html`<button class=${filters.level === name ? "active" : ""} onClick=${() => setFilter({ level: name })}
            title=${`${name} and above`}>${name[0] + name.slice(1).toLowerCase()} <span class="muted">${counts[name]}</span></button>`)}
      </div>
      <label class="search"><${Icon} name="search" size="sm" />
        <input class="input" placeholder="Search text, logger, traceback…" value=${filters.q} onInput=${(e) => setFilter({ q: e.target.value })} />
      </label>
      ${agentColumn && html`<${Select} label="Any agent" value=${filters.agent} onChange=${(v) => setFilter({ agent: v })} options=${options.agents} />`}
      <${Select} label="Any logger" value=${filters.logger} onChange=${(v) => setFilter({ logger: v })} options=${options.loggers} />
      ${!agentColumn && html`<${Select} label="Any behaviour" value=${filters.behaviour} onChange=${(v) => setFilter({ behaviour: v })} options=${options.behaviours} />`}
      ${filtered && html`<button class="btn sm ghost" onClick=${() => setFilter({ q: "", logger: "", behaviour: "", agent: "" })}><${Icon} name="x" size="sm" /> Clear</button>`}
      <span class="grow"></span>
      <button class=${`btn sm ${paused !== null ? "on" : ""}`} onClick=${() => setPaused(paused === null ? { id: events.length ? events[events.length - 1].id : 0 } : null)}>
        <${Icon} name=${paused !== null ? "play" : "pause"} size="sm" /> ${paused !== null ? "Resume" : "Pause"}
      </button>
      ${exportUrl && html`<a class="btn sm" href=${exportUrl} title="Download the logs as JSON lines"><${Icon} name="download" size="sm" /> Export</a>`}
      ${actions}
    </div>
    ${effectiveLevel && html`<div class="hint small muted">
      Logs of level <b>${effectiveLevel}</b> and above are captured.${" "}
      ${effectiveLevel !== "DEBUG" && html`For more, lower the level of the loggers, e.g. <code>logging.getLogger("myapp").setLevel(logging.DEBUG)</code>.`}
    </div>`}
    ${newest.length === 0
      ? html`<${Empty} icon="terminal" title=${all.length ? "No log matches the filters" : "No logs yet"}>
          ${all.length ? "Change or clear the filters." : html`What the agents log with <code>logging</code> appears here, live.`}<//>`
      : html`<div class="log-list">
          ${newest.slice(0, shown).map((e) => html`<${LogRow} key=${(e.agent || "") + e.id} event=${e} agentColumn=${agentColumn}
              fresh=${Date.now() - new Date(e.time).getTime() < 1500} onSelect=${setSelected} />`)}
          ${newest.length > shown && html`<div class="card-footer" style="text-align:center">
            <button class="btn sm" onClick=${() => setShown(shown + PAGE)}>Show ${Math.min(PAGE, newest.length - shown)} more</button>
          </div>`}
        </div>`}
    <div class="card-footer muted">${logs.length} of ${all.length} logs${paused !== null ? " (paused)" : ""}</div>
    ${selected && html`<${LogDetail} event=${selected} agentColumn=${agentColumn} onClose=${() => setSelected(null)} />`}
  </section>`;
}
