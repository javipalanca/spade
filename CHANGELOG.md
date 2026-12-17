# Changelog

All the changes of each version, in detail. The [history](HISTORY.md) summarizes them. The changes before 4.3.0 are
only in the history.

## [Unreleased]

### Performance

Measured against `spade run` (pyjabber) on a 4-core machine; the scripts are in `benchmarks/`.

- **Creating an agent's XMPP client takes 0.3 ms instead of 9 ms**: the clients of a process share one TLS context
  (one per value of `verify_security`); each one used to build its own and read the system CA certificates twice.
- **Starting agents whose accounts exist takes 40% less** (1000 agents: 11.5 s → 6.9 s): in-band registration sends
  the username and password at once, without asking the server for the registration form first, and an agent that
  starts again in the same process does not register again.
- **Sending a message with metadata over XMPP is 5 times faster** (8,000 → 40,000 messages/s): `Message.prepare()`
  writes the XML with ElementTree instead of the stanza interface of slixmpp (69 µs → 7 µs; the XML is the same).
- **Receiving a message with metadata over XMPP takes 30% less CPU** (73 → 52 µs): `Message.from_node()` reads the
  XML directly (9.6 → 3.4 µs), the XEP-0004 handler that built a data form of every message to fire
  `message_xform` (which nobody listens to) is removed, and the metadata form of a SPADE message is no longer
  wrapped in stanza objects when the message is parsed.

### Added

- **Barriers at any moment, by number and open groups**. An agent gets a barrier with `self.barrier(name, ...)` (in
  the agent or in a behaviour); the other arguments say which kind it is: `participants=jids` (the agents are known:
  a tree, as before), `parties=50` (each 50 agents, whoever they are) or nothing (an open group, which agents join and
  leave). Without `participants` nor `coordinator`, the agent coordinates the barrier; the other agents refer to it
  with `self.barrier(name, coordinator="boss@server")`. `await barrier.wait(timeout=...)` waits at any of them, again
  and again, and returns a `BarrierPass` (`generation`, `index`, and the released `agents` up to 100);
  `barrier.join()` / `barrier.leave()` an open group; `barrier.abort()` (the coordinator only) gives the agents that
  wait a `BarrierBroken`. A timeout only gives up that wait (`BarrierTimeout`); an agent that stops leaves its
  barriers and groups; an agent never creates a barrier in another one: the agents wait (and ask again) until the
  coordinator has it. New events `barrier.joined`, `barrier.left` and `barrier.aborted`.
- **`start_agents(agents, barrier="market", participants=jids)`** starts together the agents of several programs or
  machines: each program starts its own, and it returns when all of them have begun. Its agents can wait at the same
  barrier again with `self.barrier("market", participants=jids)`.
  `agent.start(barrier=agent.barrier("market", participants=jids))` starts one agent without waiting for the others
  (as `start(barrier=spade.Barrier(...))` did, which still works).
- **The barriers with a coordinator in the web interface**: in the process of the coordinator, a barrier by number is
  a grid that fills up in the order of arrival, and an open group a ring of its members, with a grid of members and
  releases; both with how long the last releases took and who arrived last. In the other processes, the agents that
  use the barrier, and whether the coordinator counts them. A barrier of participants that the agents wait at with
  `wait()` shows its last round.
- **`examples/barriers.py`**: every kind of barrier at work in two processes (a tree to start, rounds of a tree, a
  barrier by number, an open group with joins, leaves, timeouts and aborts), to watch them in the Barriers tab of the
  view of each process.
- **The tree of a barrier in the web interface**: the Barriers tab of the view of the whole process draws the tree of
  each barrier and how it fills in, live: which agents arrived, which ones arrived with all the agents below them
  (and told their parent), and the release. It draws thousands of agents (as a circle). The API of the barriers
  (`/api/barriers`) gives the `fanout` of each barrier and, for each agent, its `parent` and `subtree_ready`.

### Fixed

- A metadata with an empty value (`""`) is no longer lost when the message goes through XMPP.
- An agent that joins a barrier after its timeout stops at once (with `barrier.timeout`), instead of waiting forever.
- An agent that starts again with a barrier already released begins at once, and `barrier.wait()` does not block.
- An agent that starts again before the release tells its parent again that it is there (the first message may
  have been lost).

### Changed

- The JIDs of a barrier of known agents are its `participants`; `Barrier(name, jids=...)` still works, with a
  `DeprecationWarning`.
- **Barriers scale to thousands of agents**. The agents of a barrier no longer tell every other agent that they are
  there (N² presences, again every `retry` seconds: a barrier of 200 agents swamped the XMPP server). They form a
  tree, sorted by JID, in which each agent has at most `fanout` children (16 by default, `Barrier(..., fanout=16)`):
  an agent tells its parent when it and all the agents below it have arrived, and the release goes down the tree.
  A barrier of N agents needs about 2N presences, and each agent sends a handful whatever N is. The agents that
  share a `Barrier` send each other nothing, so `start_agents(..., barrier=True)` sends no presence at all.
  Tested with 1000 agents in 10 processes and 2000 in 4 against `spade run`.
- The agents of different SPADE versions cannot share a barrier: the presences carry a `type` (`ready`, `waiting`,
  `release`) and the `fanout`.
- `retry` is now the first delay before an agent that is ready tells its parent again (a safety net, as the parent
  asks its children when it arrives); it doubles each time, up to 32 times `retry`.
- The `barrier.*` events carry counts instead of lists of JIDs (`parties`, `missing`), and `barrier.arrived` is
  published once per agent (by the agent that arrives, or by the one that hears that an agent of another process
  and those below it arrived: `agents`). The Barriers tab lists the first 20 agents that each agent waits for
  (`waiting_for`) and how many more (`waiting_for_more`). The message of `BarrierTimeout` lists the first 10.
- `Barrier.missing` is the agents not *known* to have arrived: with agents in several processes, a process hears of
  the agents below its own in the tree as a group.

### Deprecated

- `await barrier.wait()` of a `spade.Barrier` (SPADE 4.3), which waited until the agents of the program had begun:
  `spade.start_agents(agents, barrier=name, participants=jids)` returns when they have begun.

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
