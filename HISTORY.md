# History

## Unreleased

- `agent.web.add_static(prefix, directory)` serves the static files (styles, scripts, images) of the web application of an agent. New guide, *Your own web application*, and example `examples/web_app`: an agent that serves its own application at `/`, next to its pages at `/spade`.
- Barriers to start agents together: `spade.start_agents(agents, barrier=True)` and, for agents of several
  programs or machines, `agent.start(barrier=spade.Barrier(name, jids))`. The behaviours wait until all the agents
  have started and then begin at once; the agents meet with directed presence (no subscriptions). `barrier.*` events
  and a *waiting at barrier* state in the web interface. The view of the whole process has a Barriers tab, with who
  waits for whom.
- New web interface: live dashboard, message timeline and conversations (sequence diagrams), behaviour pages with
  their templates and FSM diagrams, contact chat and a presence page. Light and dark themes, no CDN and no build step
  (Preact and htm are included).
- Event bus `agent.events` (`spade.events`): messages, unmatched messages, behaviours, FSM states and transitions and
  presence, with custom events.
- JSON API under `/spade/api`, with Server-Sent Events and JSON Lines export.
- Presence: `presence.reject_subscription()` and `presence.pending_subscriptions`.
- Web extensions (`WebExtension`, `agent.web.add_extension()`): plugins add their pages, JSON API, dashboard cards,
  behaviour panels and event descriptions (used by the BDI inspector of SPADE-BDI).
- The event bus keeps the last events of each family, so that many events of one kind do not hide the others.
- View of the whole process (`spade.run(main(), web=9000)`, `spade run --web`, `spade.web.system.SystemWeb`): every
  agent of the process, a live graph of who talks to whom, the events, conversations (sequence diagrams between every
  agent) and logs of all of them, and the clients of the XMPP server.
- Live logs: the records of `logging` are `log` events of the agent (and of its behaviour) that wrote them
  (`spade.logs`), with a Logs page in the web interface and `GET /spade/api/logs`.
- Optional access token for the web interfaces (`agent.web.start(token=...)`, `SPADE_WEB_TOKEN`): a login page, a
  cookie per server, or `Authorization: Bearer`. In the web interface of an agent it protects its pages, under
  `/spade`, and the application of the agent (its own routes) stays public (`agent.web.auth.allowed(request)` checks
  it in a controller); in the view of the whole process, every page.
- OpenTelemetry (`pip install spade[otel]`, `spade.otel.instrument()`): messages and FSM states as spans, with the
  trace context in the metadata of the messages (`traceparent`), and links from the web interface to the traces
  (`trace_url`, `SPADE_TRACE_URL`).
- `Container`: `agents`, `add_listener()` (agents that join and leave), `add_message_hook()` (messages sent and
  received) and `events` (the events of the process).
- Ctrl+C with the embedded XMPP server stops the agents and ends the program cleanly: PyJabber no longer turns it into
  `SystemExit(1)`, and its worker processes no longer print `KeyboardInterrupt` tracebacks (macOS, Windows).

## 4.2.1 (2026-12-07)

- Limit simultaneous agent connections to 100 and automatically request a 16384
  soft file descriptor limit on Unix, configurable with `StartupOptions` and
  environment variables. Queueing does not consume the connection timeout.
- Clean up failed or cancelled agent starts, including incomplete XMPP clients.

## 4.2.0 (2026-12-05)

- Requires Python 3.11+, official slixmpp again (uninstall slixmpp-multiplatform first) and PyJabber 0.5.0.
- New abstract base class `Behaviour` for every behaviour; type hints in the whole package (`py.typed`, mypy in CI).
- Behaviours: `receive(timeout=math.inf)`; `kill()` and `Agent.stop(timeout)` interrupt waits and end behaviours.
- Agents: `async with Agent(...)`, `await agent.send(msg)` and `start(timeout)` raising `ConnectionFailure`.
- Faster messaging (~1.7x messages/s, ~30% less CPU) and no event loop policies or polling (Python 3.14 ready).
- FIPA-ACL messages fixed (their metadata was not sent) and documented, with a FIPA Request example.
- Web: `spade.web` package (`WebApp`, `AgentDashboard`, `TemplateRenderer`), `web.stop()`, POST actions.
- `spade run`: `--host` is only the XMPP domain, new `--bind`; `xmpp_server_options` for the embedded server.
- Many fixes (presence, FSM, file transfer, threads, local delivery) and tooling moved to uv (tox removed).
- New documentation with MkDocs Material, with an upgrading guide (Read the Docs and Sphinx removed).

## 4.1.4 (2026-05-26)

- Hotfix in overridable methods for Agent and Behaviour classes.
- Unify overridable methods approach for `__slots__` compatibility.
- Fix Python compatibility range [3.10 - 3.14].
- Added missing dependency (packaging).

## 4.1.3 (2026-04-28)

- Dropped support to Python 3.9 due to incompatibility with some dependencies. SPADE now officially supports Python 3.14
- Added support to UV (pyproject.toml), and migrate in pipelines (build, test, deploy and docs build)
- Added new methods to share large files via HTTP using the XEP 0363 and the own server (PyJabber)
- Added FIPA-ACL messages builder and parser.
- Added support to the XEP 0363 (file upload via HTTP) allowing to share large files between agents
- Use of `__slots__` in class instances to reduce memory usage and improve performance
- Fixed slixmpp default TLS direct connection in versions > 1.10.0. It is encouraged by the RFC to start the bare connection and later upgrade it to TLS
- Fixed data integrity in message's metadata during the reply

## 4.1.2 (2025-08-08)

- Use the new slixmpp-multiplatform fork and manage existing slixmpp installations
- Hotfix in cli error
- Added official website link to README and usage documentation

## 4.1.0 (2025-05-22)

- XMPP server is now auto launched transparently with agents.
- Added support for Python 3.13.
- Added end2end tests.
- Memory database integration for the XMPP server.
- Server parameter configurations improved.
- Enhanced presence management and subscription process.
- Added embedded server capability for examples.
- Dropped Python 3.8 support.
- Added overloadable presence_received handler.
- Fixed slixmpp address kwarg error.
- Improved type hints and code structure in agent and message modules.

## 4.0.3 (2025-02-17)

- Prepare XMPP messages linked to client stream.
- Added CLI support for in-memory database in the XMPP server.
- Added CLI support for custom connection timeout.
- Fixed bug in XMPP sending method.

## 4.0.2 (2025-01-09)

- Fixed bug sending messages to external agents.

## 4.0.1 (2024-12-26)

- Fixed minor bugs.
- Agents are now stopped when Ctrl+C is pressed.
- Added --debug flag to the CLI.
- Updated documentation config file.
- Lint examples.

## 4.0.0 (2024-12-19)

- Added custom XMPP server as cli.
- Migrated to pyproject.
- Migrated linter to ruff.
- Improved presence management API.
- Agents can now select the XMPP port.
- Use uvloop or winloop if available.

## 3.3.3 (2024-09-05)

- Added support to Python 3.11 and 3.12
- Upgraded aiohttp to 3.10.5.
- Fixed viz.js CDN

## 3.3.2 (2023-09-18)

- Added add_template_path function to the web component.

## 3.3.1 (2023-09-18)

- Added menu entries support for the web interface.
- Minor typos in documentation.

## 3.3.0 (2023-06-13)

- Updated to Python>=3.8
- Changed the way agents are launched (now with <span class="title-ref">spade.run()</span>)
- Python 3.11 still not supported due to a bug in <span class="title-ref">aiohttp</span>
- Deprecated support for Python<=3.7

## 3.2.3 (2022-12-13)

- Updated third-party libs

## 3.2.2 (2021-11-25)

- Hotfix for the event loop in windows when python is 3.6

## 3.2.1 (2021-11-16)

- Fixed event loop for windows

## 3.2.0 (2021-07-13)

- Added support for Python 3.8 and 3.9
- Fixed support for Linux, Windows and macOS

## 3.1.9 (2021-07-08)

- Minor fix in docs.

## 3.1.8 (2021-07-08)

- Added examples.
- Fixed documentation examples.
- Added Github CI support.

## 3.1.7 (2021-06-25)

- Added hooks for plugins.
- Minor bug fixings.

## 3.1.6 (2020-05-22)

- Fixed coverage and ci.

## 3.1.5 (2020-05-21)

- Fixed how to stop behaviours.
- Fixed some tests.
- Blackstyled code.

## 3.1.4 (2019-11-04)

- Fixed issue with third party versions.
- Use factories in tests.
- Updated documentation and examples.
- Minor bug fixing.

## 3.1.3 (2019-07-18)

- Added BDI plugin (<https://github.com/javipalanca/spade_bdi>).
- Improved the platform stop (quit_spade).
- Minor bug fixing.

## 3.1.2 (2019-05-14)

- Hotfix docs.

## 3.1.1 (2019-05-14)

- Added Python 3.7 support.
- Added Code of Conduct.
- Minor bugs fixed.

## 3.1.0 (2019-03-22)

- Agents now run in a single event loop managed by the container.
- Behaviors can be waited for using the "join" method.
- To check if a behaviours is done you can now use the "is_done" method.
- The "setup" method is now a coroutine.
- New "quit_spade" helper to stop the whole process.
- The "start" and "stop" methods change depending on the context, since it is the container who will properly start or stop the agent. They return a coroutine or a future depending on whether they are called from a coroutine or a synchronous method.

## 3.0.9 (2018-10-24)

- Added raw parameter to allow raw web responses.
- Changed default agent urls to the "/spade" namespace to avoid conflicts.

## 3.0.8 (2018-10-02)

- Added a container mechanism to speedup local sends.
- Added performance example.
- Improved API doc.
- Added container tests.

## 3.0.7 (2018-09-27)

- Fixed bug when running FSM states.
- Improved Message `__str__`.
- Fixed bug when thread is not defined in a message.
- aioxmpp send method is now in client instead of stream.

## 3.0.6 (2018-09-27)

- Added statement to relinquish the cpu at each behaviour loop.
- Message Thread is now stored as metadata for simplicity.

## 3.0.5 (2018-09-21)

- Added JSON responses in web module.
- Some improvements in aiothread management.

## 3.0.4 (2018-09-20)

- Added coroutines to start agents from within other agents.
- Improved API doc format.

## 3.0.3 (2018-09-12)

- Rename internal templates to avoid conflicts.
- Added API doc.
- Minor bug fixes.

## 3.0.2 (2018-09-12)

- Fixed presence notification updates.
- Fixed FSM graphviz visualization.
- Raise AuthenticationFailure Exception when user is not registered or user or password is wrong.
- Import init improvements.
- Attribute auto_register is now default True.
- Improved documentation.
- Other minor fixes.

## 3.0.1 (2018-09-07)

- Minor doc fixings and improvements.

## 3.0.0 (2017-10-06)

- Started writing 3.0 version.
