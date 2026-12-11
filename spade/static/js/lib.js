// The shared state of the pages: the API, the live events of the agent and helpers.
import {
  h, html, render, useState, useEffect, useMemo, useRef, useCallback,
} from "../vendor/preact-htm.module.js";

export { h, html, render, useState, useEffect, useMemo, useRef, useCallback };

const bootElement = document.getElementById("spade-boot");
export const BOOT = bootElement ? JSON.parse(bootElement.textContent || "{}") : {};
export const STATIC = BOOT.static || "/spade/static";

export function bare(jid) {
  return jid ? String(jid).split("/")[0] : "";
}
export function local(jid) {
  return bare(jid).split("@")[0];
}
export const SELF = bare(BOOT.agent && BOOT.agent.jid);

// The address of a trace in Jaeger, Tempo, Langfuse... ({trace_id} is replaced),
// from SPADE_TRACE_URL or the trace_url of the web interface
export const TRACE_URL = BOOT.trace_url || null;

/** The id of the distributed trace of a message (from its traceparent), if any. */
export function traceIdOf(message) {
  const parent = message && message.metadata && message.metadata.traceparent;
  if (!parent) return null;
  const parts = String(parent).split("-");
  return parts.length >= 4 && parts[1].length === 32 ? parts[1] : null;
}

export function traceUrl(traceId) {
  return TRACE_URL && traceId ? TRACE_URL.replace("{trace_id}", traceId) : null;
}

// API

async function request(method, url, body) {
  const options = { method, headers: { Accept: "application/json" } };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(url, options);
  let data = null;
  try {
    data = await response.json();
  } catch (e) {
    data = null;
  }
  if (!response.ok) {
    const error = new Error((data && data.error) || `${response.status} ${response.statusText}`);
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

export const api = {
  get: (url) => request("GET", url),
  post: (url, body = {}) => request("POST", url, body),
};

// The events of the agent, live (Server-Sent Events)

// the last events of each family (the first part of their kind: message, bdi...)
const MAX_EVENTS = 3000;
export const store = {
  events: [],
  lastId: 0,
  status: "connecting", // connecting, live, reconnecting, offline
  listeners: new Set(),
  started: false,
};

function notify(batch) {
  for (const listener of store.listeners) listener(batch);
}

function setStatus(status) {
  if (store.status === status) return;
  store.status = status;
  const badge = document.querySelector("[data-live]");
  if (badge) {
    const labels = { live: "Live", connecting: "Connecting…", reconnecting: "Reconnecting…", offline: "Offline" };
    badge.textContent = labels[status] || status;
    badge.className = "live " + (status === "live" ? "on" : status === "offline" ? "off" : "");
  }
  notify([]);
}

let pending = [];
let flushTimer = null;
function flush() {
  flushTimer = null;
  const batch = pending;
  pending = [];
  store.events.push(...batch);
  trim();
  notify(batch);
}

function family(kind) {
  const dot = kind.indexOf(".");
  return dot < 0 ? kind : kind.slice(0, dot);
}

/** Forgets the oldest events of the families with too many (keeping the others). */
function trim() {
  if (store.events.length <= MAX_EVENTS) return;
  const counts = new Map();
  for (const event of store.events) {
    const name = family(event.kind);
    counts.set(name, (counts.get(name) || 0) + 1);
  }
  const excess = new Map([...counts].filter(([, count]) => count > MAX_EVENTS).map(([name, count]) => [name, count - MAX_EVENTS]));
  if (!excess.size) return;
  store.events = store.events.filter((event) => {
    const name = family(event.kind);
    const left = excess.get(name);
    if (!left) return true;
    excess.set(name, left - 1);
    return false;
  });
}

export async function startStore() {
  if (store.started) return;
  store.started = true;
  try {
    const result = await api.get("/spade/api/events?each=1000");
    store.events = result.events;
    store.lastId = result.last_id;
    const batch = result.events.slice();
    batch.initial = true;
    notify(batch);
  } catch (e) {
    setStatus("offline");
  }
  connect();
}

function connect() {
  const source = new EventSource(`/spade/api/events/stream?since=${store.lastId}`);
  source.onopen = () => setStatus("live");
  source.onerror = () => {
    if (source.readyState === EventSource.CLOSED) {
      setStatus("offline");
      setTimeout(connect, 3000);
    } else {
      setStatus("reconnecting");
    }
  };
  source.onmessage = (message) => {
    const event = JSON.parse(message.data);
    if (event.id <= store.lastId) return;
    store.lastId = event.id;
    pending.push(event);
    if (!flushTimer) flushTimer = setTimeout(flush, 60);
  };
}

export function matches(event, kinds) {
  if (!kinds || !kinds.length) return true;
  return kinds.some((kind) => event.kind === kind || event.kind.startsWith(kind + "."));
}

/** Re-renders the component when new events arrive; returns the store. */
export function useStore() {
  const [, setVersion] = useState(0);
  useEffect(() => {
    const listener = () => setVersion((v) => v + 1);
    store.listeners.add(listener);
    return () => store.listeners.delete(listener);
  }, []);
  return store;
}

/**
 * The JSON of an URL of the API, loaded again when events of these kinds arrive
 * (and every `interval` ms, for what changes without events, e.g. mailboxes).
 */
export function useResource(url, kinds = null, interval = 0) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  const load = useCallback(async () => {
    try {
      const data = await api.get(url);
      setState({ data, error: null, loading: false });
    } catch (error) {
      setState((s) => ({ ...s, error, loading: false }));
    }
  }, [url]);
  useEffect(() => {
    setState({ data: null, error: null, loading: true });
    load();
  }, [load]);
  const key = kinds ? kinds.join(",") : "";
  useEffect(() => {
    if (!kinds) return undefined;
    let timer = null;
    const listener = (batch) => {
      if (!batch.length || batch.initial) return;
      // at most one load every 200 ms, even if events never stop arriving
      if (!timer && batch.some((event) => matches(event, kinds))) {
        timer = setTimeout(() => {
          timer = null;
          load();
        }, 200);
      }
    };
    store.listeners.add(listener);
    return () => {
      store.listeners.delete(listener);
      clearTimeout(timer);
    };
  }, [load, key]);
  useEffect(() => {
    if (!interval) return undefined;
    const timer = setInterval(() => {
      if (!document.hidden) load();
    }, interval);
    return () => clearInterval(timer);
  }, [load, interval]);
  return { ...state, reload: load };
}

/** Re-renders the component every `ms` milliseconds (for relative times). */
export function useTick(ms = 1000) {
  const [, setTick] = useState(0);
  useEffect(() => {
    const timer = setInterval(() => setTick((t) => t + 1), ms);
    return () => clearInterval(timer);
  }, [ms]);
}

// Query string of the page

export function getQuery() {
  return Object.fromEntries(new URLSearchParams(location.search));
}

export function setQuery(values) {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(values)) {
    if (value !== undefined && value !== null && value !== "" && value !== false) params.set(key, value);
  }
  const query = params.toString();
  history.replaceState(null, "", location.pathname + (query ? "?" + query : ""));
}

// Formatting

export function timeAgo(iso) {
  if (!iso) return "";
  const seconds = (Date.now() - new Date(iso).getTime()) / 1000;
  if (seconds < 0) return "in " + duration(-seconds);
  if (seconds < 5) return "just now";
  return duration(seconds) + " ago";
}

export function duration(seconds) {
  if (seconds === null || seconds === undefined) return "";
  seconds = Math.max(0, Math.floor(seconds));
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${seconds % 60}s`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h ${minutes % 60}m`;
  return `${Math.floor(hours / 24)}d ${hours % 24}h`;
}

export function clock(iso, ms = true) {
  if (!iso) return "";
  const date = new Date(iso);
  const pad = (n, l = 2) => String(n).padStart(l, "0");
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
  return ms ? `${time}.${pad(date.getMilliseconds(), 3)}` : time;
}

export function dateTime(iso) {
  return iso ? new Date(iso).toLocaleString() : "";
}

export function truncate(text, length = 80) {
  if (!text) return "";
  text = String(text).replace(/\s+/g, " ");
  return text.length > length ? text.slice(0, length - 1) + "…" : text;
}

/** The body of a message, indented if it is JSON. */
export function prettyBody(body) {
  if (!body) return "";
  const trimmed = body.trim();
  if ((trimmed.startsWith("{") && trimmed.endsWith("}")) || (trimmed.startsWith("[") && trimmed.endsWith("]"))) {
    try {
      return JSON.stringify(JSON.parse(trimmed), null, 2);
    } catch (e) {
      return body;
    }
  }
  return body;
}

// Agents, presence and messages

export function hue(text) {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 16777619);
  }
  return Math.abs(hash) % 360;
}

export function avatarStyle(jid) {
  const h1 = hue(bare(jid) || "?");
  return `background: linear-gradient(135deg, hsl(${h1} 62% 56%), hsl(${(h1 + 35) % 360} 62% 44%))`;
}

export function initials(jid) {
  const name = local(jid) || "?";
  const parts = name.split(/[._\-\s]+/).filter(Boolean);
  return parts.length > 1 ? parts[0][0] + parts[1][0] : name.slice(0, 2);
}

const SHOWS = {
  chat: ["ok", "Available"],
  none: ["ok", "Online"],
  away: ["warn", "Away"],
  xa: ["orange", "Extended away"],
  dnd: ["danger", "Do not disturb"],
};

export function presenceTone(presence) {
  if (!presence || presence.type !== "available") return "";
  return (SHOWS[presence.show] || SHOWS.none)[0];
}

export function presenceLabel(presence) {
  if (!presence || presence.type !== "available") return "Offline";
  return (SHOWS[presence.show] || SHOWS.none)[1];
}

export const SHOW_OPTIONS = Object.entries(SHOWS).map(([value, [tone, label]]) => ({ value, tone, label }));

export function direction(event) {
  if (event.kind === "message.sent") return "out";
  if (event.kind === "message.unmatched") return "unmatched";
  return "in";
}

/** The other agent of a message event: the receiver of a sent one, or the sender. */
export function peerOf(event) {
  const message = event.data.message || {};
  return bare(direction(event) === "out" ? message.to : message.sender);
}

export function performative(message) {
  return (message && message.metadata && message.metadata.performative) || null;
}

/** The behaviours of a message event: the one that sent it, or the ones that received it. */
export function behavioursOf(event) {
  if (event.data.behaviour) return [event.data.behaviour];
  return event.data.behaviours || [];
}

export function conversationKey(event) {
  const message = event.data.message || {};
  return message.thread ? "thread:" + message.thread : "peer:" + peerOf(event);
}

export const PERFORMATIVES = [
  "inform", "request", "query-if", "query-ref", "agree", "refuse", "propose",
  "accept-proposal", "reject-proposal", "cfp", "confirm", "disconfirm",
  "failure", "not-understood", "subscribe", "cancel",
];

export function newThread() {
  if (crypto.randomUUID) return crypto.randomUUID();
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

export function behaviourUrl(behaviour) {
  return `/spade/behaviours/${behaviour.id}/`;
}

export function contactUrl(jid) {
  return `/spade/agent/${encodeURIComponent(bare(jid))}/`;
}
