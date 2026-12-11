// The logs of the agent, live.
import { html, useMemo, useStore, useResource } from "../lib.js";
import { LogList } from "../logs.js";

export default function Logs() {
  const store = useStore();
  const info = useResource("/spade/api/logs");
  const events = useMemo(() => store.events.filter((e) => e.kind === "log"), [store.events.length, store.lastId]);
  return html`<div class="stack fade-in">
    <${LogList} events=${events} effectiveLevel=${info.data && info.data.level} exportUrl="/spade/api/events/export?kind=log" />
  </div>`;
}
