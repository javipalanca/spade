# Changelog

All the changes of each version, in detail. The [history](HISTORY.md) summarizes them. The changes before 4.3.0 are
only in the history.

## [4.3.0] - 2026-12-11

### Added

- **Web interface**: live dashboard, message timeline and conversations (sequence diagrams), behaviour pages with
  their templates and FSM diagrams, contact chat and a presence page. Light and dark themes, no CDN and no build step
  (Preact and htm are included).
- **Event bus** `agent.events` (`spade.events`): messages, unmatched messages, behaviours, FSM states and transitions,
  presence and custom events. It keeps the last events of each family, so that many events of one kind do not hide
  the others.
- **JSON API** under `/spade/api`, with Server-Sent Events and JSON Lines export.
- **Web extensions** (`WebExtension`, `agent.web.add_extension()`): plugins add their pages, JSON API, dashboard
  cards, behaviour panels and event descriptions (used by the inspectors of SPADE-BDI and SPADE-LLM).
- **View of the whole process** (`spade.run(main(), web=9000)`, `spade run --web`, `spade.web.system.SystemWeb`):
  every agent of the process, a live graph of who talks to whom, the events, conversations (sequence diagrams between
  every agent), logs and barriers of all of them, and the clients of the XMPP server.
- **Live logs**: the records of `logging` are `log` events of the agent (and of its behaviour) that wrote them
  (`spade.logs`), with a Logs page in the web interface and `GET /spade/api/logs`.
- **Access token** for the web interfaces (`agent.web.start(token=...)`, `SPADE_WEB_TOKEN`): a login page, a cookie
  per server, or `Authorization: Bearer`. In the web interface of an agent it protects its pages, under `/spade`, and
  the application of the agent (its own routes) stays public (`agent.web.auth.allowed(request)` checks it in a
  controller); in the view of the whole process, every page.
- **OpenTelemetry** (`pip install spade[otel]`, `spade.otel.instrument()`): messages and FSM states as spans, with
  the trace context in the metadata of the messages (`traceparent`), and links from the web interface to the traces
  (`trace_url`, `SPADE_TRACE_URL`).
- **Barriers to start agents together**: `spade.start_agents(agents, barrier=True)` and, for agents of several
  programs or machines, `agent.start(barrier=spade.Barrier(name, jids))`. The behaviours wait until all the agents
  have started and then begin at once; the agents meet with directed presence (no subscriptions). `barrier.*`
  events, a *waiting at barrier* state in the web interface, and a Barriers tab in the view of the whole process.
- **Web application of an agent**: `agent.web.add_static(prefix, directory)` serves its static files. New guide,
  *Your own web application*, and example `examples/web_app`: an agent that serves its own application at `/`, next
  to its pages at `/spade`.
- Presence: `presence.reject_subscription()` and `presence.pending_subscriptions`.
- `Container`: `agents`, `add_listener()` (agents that join and leave), `add_message_hook()` (messages sent and
  received) and `events` (the events of the process).
- Example `examples/web_dashboard.py`.

### Changed

- The internal templates of the web interface were rewritten: they no longer use AdminLTE, Bootstrap or jQuery, and
  `internal_tpl_macros.html` was removed. Templates that extend `internal_tpl_base.html` with its `content_title` and
  `content` blocks keep working, with the new look.
- The behaviour page is `/spade/behaviours/<id>/`; the old `/spade/behaviour/<kind>/<name>/` redirects to it.
- Menu entries use the icons of SPADE (Font Awesome classes still work, loading it from its CDN).
- Avatars are drawn locally (no Gravatar).
- Starting a web interface shows the logs of the agents: if the program does not configure `logging`, SPADE lowers
  the root logger to `INFO`.

### Fixed

- Ctrl+C with the embedded XMPP server stops the agents and ends the program cleanly: PyJabber no longer turns it
  into `SystemExit(1)`, and its worker processes no longer print `KeyboardInterrupt` tracebacks (macOS, Windows).
