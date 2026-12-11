// Diagrams drawn as SVG: the sequence diagram of a conversation and the graph of a FSM.
import { html, useMemo, SELF, bare, local, clock, truncate, performative, direction } from "./lib.js";

const MARKERS = [
  ["arrow-in", "var(--text-2)"],
  ["arrow-out", "var(--accent)"],
  ["arrow-unmatched", "var(--warn)"],
  ["arrow-fsm", "var(--gray)"],
  ["arrow-fsm-taken", "var(--accent)"],
];

function Markers() {
  return html`<defs>
    ${MARKERS.map(([id, color]) => html`<marker id=${id} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
      <path d="M0,0 L10,5 L0,10 z" style=${`fill:${color}`} />
    </marker>`)}
  </defs>`;
}

/**
 * The sequence diagram of messages: a lane per agent (the agent itself first) and
 * an arrow per message, in order. Click an arrow to select its message.
 * `self` is the agent of the first lane (by default, the one of the page): none in
 * the view of the whole process.
 */
export function SequenceDiagram({ events, selectedId, onSelect, self = SELF }) {
  const layout = useMemo(() => {
    const lanes = self ? [self] : [];
    const add = (jid) => {
      jid = bare(jid);
      if (jid && !lanes.includes(jid)) lanes.push(jid);
    };
    for (const event of events) {
      const message = event.data.message || {};
      add(message.sender);
      add(message.to);
    }
    return lanes;
  }, [events, self]);

  const gutter = 92;
  const laneWidth = 210;
  const top = 58;
  const rowHeight = 50;
  const width = gutter + layout.length * laneWidth;
  const height = top + events.length * rowHeight + 30;
  const x = (jid) => gutter + layout.indexOf(bare(jid)) * laneWidth + laneWidth / 2;

  return html`<div class="diagram">
    <svg width=${width} height=${height} role="img" aria-label="Sequence diagram">
      <${Markers} />
      ${layout.map((jid) => html`<g key=${jid}>
        <line class="lane" x1=${x(jid)} x2=${x(jid)} y1=${44} y2=${height - 8} />
        <g class=${`head ${self && jid === self ? "self" : ""}`}>
          <rect x=${x(jid) - 90} y=${10} width=${180} height=${32} rx=${8} />
          <text x=${x(jid)} y=${31} text-anchor="middle">${truncate(self && jid === self ? local(jid) + " (me)" : jid, 24)}</text>
          <title>${jid}</title>
        </g>
      </g>`)}
      ${events.map((event, i) => {
        const message = event.data.message || {};
        const from = x(message.sender || self);
        const to = x(message.to || self);
        const y = top + i * rowHeight + 28;
        const dir = direction(event);
        const perf = performative(message);
        const self = from === to;
        const mid = self ? from + 50 : (from + to) / 2;
        const path = self
          ? html`<path d=${`M${from},${y - 8} h40 v16 h-36`} marker-end=${`url(#arrow-${dir})`} />`
          : html`<line x1=${from} y1=${y} x2=${to + (to > from ? -3 : 3)} y2=${y} marker-end=${`url(#arrow-${dir})`} />`;
        return html`<g key=${event.id} class=${`arrow ${dir} ${selectedId === event.id ? "selected" : ""}`} onClick=${() => onSelect && onSelect(event)}>
          <rect x=${Math.min(from, to) - 4} y=${y - 30} width=${Math.abs(to - from) + (self ? 60 : 8)} height=${40} fill="transparent" />
          <text class="time" x=${8} y=${y + 4}>${clock(event.time, false)}</text>
          ${perf && html`<text class="perf" x=${mid} y=${y - 18} text-anchor="middle">${perf}</text>`}
          <text class="label" x=${mid} y=${y - (perf ? 5 : 7)} text-anchor="middle">${truncate(message.body || "(empty)", self ? 22 : 30)}</text>
          ${path}
          <title>${message.body || ""}</title>
        </g>`;
      })}
    </svg>
  </div>`;
}

// FSM

const NODE_W = 140;
const NODE_H = 48;
const COL_GAP = 96;
const ROW_GAP = 34;
const PAD = 40;

/** Columns of the states: by distance from the initial state (unreachable ones last). */
function layoutFsm(fsm) {
  const names = fsm.states.map((s) => s.name);
  const out = new Map(names.map((n) => [n, []]));
  for (const [source, dest] of fsm.transitions) if (out.has(source) && out.has(dest)) out.get(source).push(dest);
  const initial = fsm.initial && out.has(fsm.initial) ? fsm.initial : names[0];
  const layer = new Map();
  if (initial !== undefined) {
    layer.set(initial, 0);
    const queue = [initial];
    while (queue.length) {
      const node = queue.shift();
      for (const next of out.get(node)) {
        if (!layer.has(next)) {
          layer.set(next, layer.get(node) + 1);
          queue.push(next);
        }
      }
    }
  }
  const maxLayer = Math.max(0, ...layer.values());
  for (const name of names) if (!layer.has(name)) layer.set(name, maxLayer + 1);
  const columns = [];
  for (const name of names) {
    const l = layer.get(name);
    (columns[l] = columns[l] || []).push(name);
  }
  const tallest = Math.max(1, ...columns.map((c) => (c ? c.length : 0)));
  const height = PAD * 2 + tallest * NODE_H + (tallest - 1) * ROW_GAP;
  const positions = new Map();
  columns.forEach((column, l) => {
    if (!column) return;
    const columnHeight = column.length * NODE_H + (column.length - 1) * ROW_GAP;
    column.forEach((name, i) => {
      positions.set(name, {
        x: PAD + 30 + l * (NODE_W + COL_GAP) + NODE_W / 2,
        y: (height - columnHeight) / 2 + i * (NODE_H + ROW_GAP) + NODE_H / 2,
        layer: l,
      });
    });
  });
  const width = PAD * 2 + 30 + columns.length * NODE_W + Math.max(0, columns.length - 1) * COL_GAP;
  return { positions, width, height, initial };
}

/** The point of the border of a node (centered at c) towards the point p. */
function border(c, p, extra = 0) {
  const dx = p.x - c.x;
  const dy = p.y - c.y;
  const w = NODE_W / 2 + extra;
  const h = NODE_H / 2 + extra;
  const scale = 1 / Math.max(Math.abs(dx) / w, Math.abs(dy) / h, 1e-6);
  return { x: c.x + dx * scale, y: c.y + dy * scale };
}

/**
 * The graph of a FSM: its states (the current one highlighted, the visited ones
 * outlined, final ones with a double border) and transitions (the taken ones in color).
 */
export function FsmGraph({ fsm, visited = new Set(), taken = new Set(), last = null }) {
  const { positions, width, height, initial } = useMemo(() => layoutFsm(fsm), [fsm]);
  const pairs = new Set(fsm.transitions.map(([s, d]) => `${s}→${d}`));

  const edges = fsm.transitions.map(([source, dest]) => {
    const a = positions.get(source);
    const b = positions.get(dest);
    if (!a || !b) return null;
    const key = `${source}→${dest}`;
    const cls = `edge ${taken.has(key) ? "taken" : ""} ${last === key ? "last" : ""}`;
    const marker = taken.has(key) ? "url(#arrow-fsm-taken)" : "url(#arrow-fsm)";
    if (source === dest) {
      const x = a.x;
      const y = a.y - NODE_H / 2;
      return html`<g class=${cls} key=${key}><path d=${`M${x - 18},${y} C${x - 30},${y - 46} ${x + 30},${y - 46} ${x + 18},${y - 2}`} marker-end=${marker} /></g>`;
    }
    // curved when there is a transition back, or it goes back or within a column
    const back = pairs.has(`${dest}→${source}`);
    const backwards = b.layer <= a.layer;
    const span = Math.abs(b.layer - a.layer);
    let bend = back ? 26 : 0;
    // the edges that go back curve more the further they go, so they do not overlap
    if (backwards) bend = back ? 26 : 40 + span * 28;
    const mx = (a.x + b.x) / 2;
    const my = (a.y + b.y) / 2;
    const len = Math.hypot(b.x - a.x, b.y - a.y) || 1;
    const nx = -(b.y - a.y) / len;
    const ny = (b.x - a.x) / len;
    const control = { x: mx + nx * bend, y: my + ny * bend };
    const start = border(a, bend ? control : b);
    const end = border(b, bend ? control : a, 2);
    const d = bend
      ? `M${start.x},${start.y} Q${control.x},${control.y} ${end.x},${end.y}`
      : `M${start.x},${start.y} L${end.x},${end.y}`;
    return html`<g class=${cls} key=${key}><path d=${d} marker-end=${marker} /><title>${key}</title></g>`;
  });

  const start = initial !== undefined && positions.get(initial);
  const above = Math.max(0, ...fsm.transitions.map(([s, d]) => {
    const a = positions.get(s);
    const b = positions.get(d);
    return a && b && b.layer < a.layer ? 20 + (a.layer - b.layer) * 14 : 0;
  }));
  return html`<div class="diagram fsm">
    <svg width=${Math.max(width, 300)} height=${height + 30 + above} role="img" aria-label="Finite-state machine">
      <${Markers} />
      <g transform=${`translate(0, ${20 + above})`}>
        ${start && html`<g>
          <circle class="initial" cx=${start.x - NODE_W / 2 - 34} cy=${start.y} r=${6} />
          <line class="initial-line" x1=${start.x - NODE_W / 2 - 28} y1=${start.y} x2=${start.x - NODE_W / 2 - 4} y2=${start.y} marker-end="url(#arrow-in)" />
        </g>`}
        ${edges}
        ${fsm.states.map((state) => {
          const p = positions.get(state.name);
          const cls = `state ${state.name === fsm.current ? "current" : ""} ${visited.has(state.name) ? "visited" : ""} ${state.final ? "final" : ""}`;
          return html`<g class=${cls} key=${state.name}>
            ${state.final && html`<rect class="outer" x=${p.x - NODE_W / 2 - 4} y=${p.y - NODE_H / 2 - 4} width=${NODE_W + 8} height=${NODE_H + 8} rx=${14} />`}
            <rect x=${p.x - NODE_W / 2} y=${p.y - NODE_H / 2} width=${NODE_W} height=${NODE_H} rx=${11} />
            <text x=${p.x} y=${p.y - 2} text-anchor="middle">${truncate(state.name, 17)}</text>
            <text class="sub" x=${p.x} y=${p.y + 14} text-anchor="middle">${truncate(state.class, 20)}</text>
            <title>${state.name} (${state.class})${state.doc ? "\n" + state.doc : ""}</title>
          </g>`;
        })}
      </g>
    </svg>
  </div>`;
}
