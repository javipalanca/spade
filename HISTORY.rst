=======
History
=======

4.2.0 (unreleased)
---------------------
* ``receive(timeout=math.inf)`` waits for a message with no time limit (as ``timeout=1000000`` did before). The three
  ways of calling ``receive()`` (wait, wait up to a timeout, do not wait) are documented in "Waiting for messages".
* A warning is logged (once per behaviour class) when a behaviour calls ``receive()`` without timeout in a busy loop
  with an empty mailbox, which keeps a CPU core at 100%. ``receive()`` still returns ``None`` immediately in that case.
* ``kill()``, ``remove_behaviour()`` and ``Agent.stop()`` interrupt a behaviour waiting in ``receive()``, or sleeping
  in a ``PeriodicBehaviour`` / ``TimeoutBehaviour``: the wait raises ``CancelledError`` and ``on_end()`` is run.
* ``Agent.stop(timeout=5.0)`` kills the behaviours and waits for them to end before disconnecting the agent.
  Behaviours still running after ``timeout`` seconds (e.g. blocked in their own ``await``) are cancelled.
* A behaviour task cancelled from outside ends and runs ``on_end()`` instead of looping again.
* ``Agent.submit()`` keeps a reference to the submitted tasks, so they are not garbage collected while running.
* Messages are delivered to the behaviours without creating a task per message (the mailbox wakes the waiting
  ``receive()`` directly): about 1.7x more messages per second in a burst, and ~35% lower ping-pong latency.
  Behaviours that override ``enqueue()`` keep working (and must keep calling ``super().enqueue()``).
* Fixed the ``receive()`` examples of the documentation.
* Fixed the FIPA-ACL messages: ``FIPAMessageBuilder`` did not send their metadata (performative, conversation-id...),
  so templates did not match them, and ``FIPAMessageParser`` / ``create_response_message`` failed with the received
  messages. ``Message.metadata`` is now a public property.
* ``Agent.start(timeout=10.0)`` raises ``ConnectionFailure`` (a ``DisconnectedException``) when it cannot connect to
  the XMPP server in time, instead of waiting forever. ``timeout=None`` keeps waiting.
* Calling ``Agent.start()`` on a started agent logs a warning and does nothing (it used to open a second connection).
* A stopped agent leaves the container: the messages sent to it from the same process go through XMPP, instead of
  being lost. Stopping an agent also ends the sending task that slixmpp left running for each agent.
* The thread of a message is sent in the standard ``<thread/>`` element: it was lost through XMPP when the message
  had no metadata. It is also kept in the metadata form, for the receivers with older SPADE versions.
* A message delivered in the same process is a copy, as through XMPP: the receiver no longer shares (and changes) the
  sender's object. The metadata dict given to a ``Message`` is copied too.
* ``Message(body=None)`` has an empty body (``""``), as the messages received through XMPP.
* Web interface: stopping the agent from it works (it waited for itself), and the index page no longer fails with a
  contact that sent no presence. An unknown behaviour is a 404 error.
* Stopping an agent right after ``web.start()`` waits for the web server to start before closing it: the server was
  left starting, and could keep listening after the stop.
* ``spade.run()`` raises the exception of the main coroutine after stopping the agents (it was logged in one line and
  the program ended with exit code 0).
* Presence callbacks can be coroutines (``async def on_available(...)``): they were never run. An available resource
  of a contact wins over its unavailable ones.
* ``upload_and_send_file()`` no longer uploads the file twice when the upload fails, and ``download_file()`` checks
  the HTTP status (an error page was saved as the file) and writes the file without blocking the event loop.
* The exceptions of ``on_start()``, ``run()`` and ``on_end()`` of behaviours and FSM states are logged with their
  traceback.
* No event loop policy is set (they are deprecated in Python 3.14): ``spade.run()`` creates its loop with uvloop
  (winloop on Windows) if it is installed, and the global policy of the program is not changed. Agents and behaviours
  no longer call ``asyncio.set_event_loop()``. The ``singletonify`` dependency is no longer needed.
* ``behaviour.join()`` and ``spade.wait_until_finished()`` wake up when the behaviour or the agents end, instead of
  polling every millisecond and every second. ``join(timeout)`` raises the builtin ``TimeoutError`` in every version.
* ``PeriodicBehaviour`` and ``TimeoutBehaviour`` accept a timezone-aware ``start_at`` (it failed), and their
  activations follow a monotonic clock: a change of the wall clock (DST, NTP) no longer delays or repeats them.
* Lower cost per message (about 30% less CPU in a burst): the debug logs no longer format the message when debug
  is off, the name of a behaviour is computed once per class, and the trace store is a ``deque`` (adding an event
  was O(n) with the default 1000 events). ``TraceStore.store`` is now a ``deque``, with the newest event first, as
  before.
* An FSM no longer resets its states (new mailbox, links to the agent) on each transition.
* ``kill()`` logs at DEBUG level (it was INFO).
* ``async with Agent(jid, password) as agent:`` starts the agent and stops it at the end of the block.
* ``await agent.send(msg)`` sends a message from the agent itself (e.g. from ``setup()`` or the main coroutine), as
  ``behaviour.send()`` does.
* Web interface: stopping the agent, killing a behaviour and unsubscribing from a contact are ``POST`` requests (a
  link or a page of another site could run them with a ``GET``). The internal templates use forms; custom templates
  linking to these URLs must be updated.
* Web interface: the templates are rendered by SPADE (``agent.web.env`` is the Jinja2 environment):
  ``aiohttp_jinja2`` is no longer a dependency. Templates and controllers work as before; the ``url()`` and
  ``static()`` helpers of ``aiohttp_jinja2`` are not available in the templates.
* Requires Python 3.11 or later (Python 3.10 reached its end of life in October 2026).
* SPADE depends on ``slixmpp`` again, instead of the ``slixmpp-multiplatform`` fork: slixmpp 1.17 in Python 3.11 and
  3.12, and slixmpp 1.18 in Python 3.13 and later. Their Rust extension is optional, so they install without a Rust
  compiler in Windows and macOS (where slixmpp has no wheels), with the pure Python version. The deprecation warnings
  of ``asyncio.iscoroutinefunction`` in Python 3.14 are gone. Both packages install the ``slixmpp`` module: if
  ``slixmpp-multiplatform`` is installed, uninstall it before upgrading SPADE (uninstalling it afterwards removes the
  files of ``slixmpp``, which can be restored with ``pip install --force-reinstall slixmpp`` or
  ``uv sync --reinstall-package slixmpp``). A ``uv sync`` from the old to the new version does it right.
* Type hints: every function and method of SPADE is annotated, and the package has a ``py.typed`` marker, so type
  checkers (mypy, pyright) use them in the projects that use SPADE. Some wrong hints were fixed (e.g.
  ``Agent.remove_behaviour()`` takes a behaviour, not its class; ``Message.from_node()`` returns a message;
  ``PresenceManager.get_presence()`` may return ``None``). ``make typecheck`` runs mypy, which the CI runs too, and
  ruff requires the type hints in the functions of ``spade`` (``ANN`` rules).
* ``spade.web`` is a package: ``WebApp`` (``agent.web``, the web server and the routes added with ``add_get()`` /
  ``add_post()``), ``AgentDashboard`` (``agent.web.dashboard``, the pages of the agent under ``/spade``) and
  ``TemplateRenderer`` (``agent.web.renderer``, the Jinja2 templates). ``from spade.web import WebApp`` and the public
  API of ``agent.web`` (``start()``, ``add_get()``, ``add_post()``, ``add_menu_entry()``, ``add_template_path()``,
  ``env``...) work as before. The controllers of the internal pages (``index()``, ``get_behaviour()``...),
  ``agent_processor()`` (now ``page_context()``) and ``timeago()`` moved to ``agent.web.dashboard``;
  ``agent.web.menu_entries`` to ``agent.web.dashboard.menu_entries``; ``agent.web.loaders`` to
  ``agent.web.renderer.loaders``. ``start_server_in_loop()`` was removed.
* ``await agent.web.stop()`` stops the web server of an agent without stopping the agent.
* An ``FSMBehaviour`` without an initial state is killed with a ``NotValidState`` exit code ("The FSM has no initial
  state"): it failed with ``KeyError: None``.
* The contacts read from the roster have a ``JID`` in ``Contact.jid`` (it was a ``str``), as the other contacts.
* ``spade.behaviour.Behaviour`` is the abstract base class of every behaviour, with what all of them have in common
  (it was ``CyclicBehaviour``, now an empty subclass of it). ``Agent.add_behaviour()`` and the other methods that take
  a behaviour are typed with ``Behaviour``. The other behaviours still derive from ``CyclicBehaviour``, so
  ``isinstance(b, CyclicBehaviour)`` is still true for all of them.
* Documentation: new page "FIPA-ACL messages" (``FIPAMessageBuilder`` and ``FIPAMessageParser``): the FIPA-ACL
  fields in SPADE, the default values, the performatives, conversations with templates and an example of the FIPA
  Request protocol.
* Requires PyJabber 0.5.0 or later.
* Updated dependencies, to the latest versions that work in Python 3.11 to 3.14: aiohttp 3.14.5, rich 15.0.0,
  packaging 26.4 (it was pinned to an exact version), uvloop 0.23.0 (0.21 could not be imported in Python 3.14, which
  ran without uvloop) and winloop 0.8.4. ``click`` and ``loguru`` are declared (SPADE imports them; they were only
  installed through PyJabber). ``pytz`` is no longer a dependency (it was not used).
* Development tools updated: ruff 0.17, pytest 9, pytest-asyncio 1.5, Sphinx 8.1 (6.0 did not run in Python 3.13+),
  coverage 7.16 and others. ``pytest-runner`` and ``python-coveralls`` (unused) were removed.
* ``tox`` was removed: ``make test-all`` runs the tests on Python 3.11 to 3.14 with ``uv run --isolated --python``,
  and the Makefile uses uv (``make lint``, ``make test``, ``make coverage``, ``make docs``, ``make xmpp-server``...).
* Releases are built with ``uv build`` and uploaded with ``uv publish`` (``make release``, token in
  ``UV_PUBLISH_TOKEN``): ``twine``, ``build``, ``wheel`` and ``setuptools`` are no longer development dependencies.
* A version tag (``X.Y.Z`` or ``vX.Y.Z``) publishes the release on PyPI (``publish.yml`` workflow, with PyPI Trusted
  Publishing), once checked that the tag is the version of the package.
* The version is bumped with ``bump-my-version`` (``.bumpversion.toml``): ``bump2version`` and the old ``setup.cfg``
  (which still said 4.1.3) were removed. The wheel is tagged ``py3`` (it was ``py2.py3``).
* The coverage also measures the code run in subprocesses (``spade.run()``, the cli): the ``pragma: no cover`` of
  the container and of the connection were removed. New tests for presence, FIPA messages, the web interface, the
  cli, the registration and the connection errors: 99% of coverage.
* The API documentation understands the Google style docstrings (``sphinx.ext.napoleon``): ``Args:``,
  ``Returns:`` and ``Raises:`` are shown as fields, instead of docutils errors.
* ``spade.run(main(), embedded_xmpp_server=True, xmpp_server_options={...})`` configures the embedded XMPP server
  (``client_port``, ``server_port``, ``host``, ...: the parameters of the PyJabber server). If its ports are in use,
  ``spade.run()`` raises an ``OSError`` that says so (it ended with exit code 1 and no message). The ``port`` of
  ``Agent`` (the port of the XMPP server) is documented. The documentation warns that, with the embedded server,
  ``spade.run()`` must be called inside ``if __name__ == "__main__":`` (in Python 3.14 the agents could not connect
  without it, because the processes of PyJabber import the main module again).
* The documentation builds without warnings, and the API reference includes ``spade.fipa_message``.
* Fixed ``PresenceManager.unsubscribed()``: when a contact cancels (or denies) our subscription, ``both`` becomes
  ``from`` and ``to`` becomes ``none`` (RFC 6121). It did the opposite (as if the contact had unsubscribed from us).
* Fixed a ``FSMBehaviour`` state that runs again and does not call ``set_next_state()``: it repeated the transition
  of its previous run (which could loop forever), and now it is a final state, as documented.
* ``spade run`` uses ``localhost`` as XMPP domain by default (``--host``), and the new ``--bind`` option sets the
  listening addresses. ``--host 0.0.0.0`` is translated into ``--host localhost --bind 0.0.0.0``.
* Fixed the plugin hooks (``_hook_plugin_before_connection`` / ``_hook_plugin_after_connection``): mixins that call
  ``super()`` as documented work again, and every plugin of an agent is run (#165).
* Fixed the warning ``Unknown stanza interface: ask`` on every subscription stanza (#165).
* Fixed removing a running behaviour (it raised ``ValueError`` when it ended) and adding a removed behaviour again.
* Python 3.14 patch releases (3.14.1+) are allowed by ``requires-python``.
* The Linux CI runs the end-to-end tests against the PyJabber version of ``uv.lock``.

4.1.3 (2026-04-28)
---------------------
* Dropped support to Python 3.9 due to incompatibility with some dependencies. SPADE now officially supports Python 3.14
* Added support to UV (pyproject.toml), and migrate in pipelines (build, test, deploy and docs build)
* Added new methods to share large files via HTTP using the XEP 0363 and the own server (PyJabber)
* Added FIPA-ACL messages builder and parser.
* Added support to the XEP 0363 (file upload via HTTP) allowing to share large files between agents
* Use of __slots__ in class instances to reduce memory usage and improve performance
* Fixed slixmpp default TLS direct connection in versions > 1.10.0. It is encouraged by the RFC to start the bare connection and later upgrade it to TLS
* Fixed data integrity in message's metadata during the reply

4.1.2 (2025-08-08)
---------------------
* Use the new slixmpp-multiplatform fork and manage existing slixmpp installations
* Hotfix in cli error
* Added official website link to README and usage documentation


4.1.0 (2025-05-22)
---------------------

* XMPP server is now auto launched transparently with agents.
* Added support for Python 3.13.
* Added end2end tests.
* Memory database integration for the XMPP server.
* Server parameter configurations improved.
* Enhanced presence management and subscription process.
* Added embedded server capability for examples.
* Dropped Python 3.8 support.
* Added overloadable presence_received handler.
* Fixed slixmpp address kwarg error.
* Improved type hints and code structure in agent and message modules.


4.0.3 (2025-02-17)
--------------------
* Prepare XMPP messages linked to client stream.
* Added CLI support for in-memory database in the XMPP server.
* Added CLI support for custom connection timeout.
* Fixed bug in XMPP sending method.

4.0.2 (2025-01-09)
--------------------
* Fixed bug sending messages to external agents.

4.0.1 (2024-12-26)
--------------------

* Fixed minor bugs.
* Agents are now stopped when Ctrl+C is pressed.
* Added --debug flag to the CLI.
* Updated documentation config file.
* Lint examples.

4.0.0 (2024-12-19)
--------------------

* Added custom XMPP server as cli.
* Migrated to pyproject.
* Migrated linter to ruff.
* Improved presence management API.
* Agents can now select the XMPP port.
* Use uvloop or winloop if available.

3.3.3 (2024-09-05)
------------------

* Added support to Python 3.11 and 3.12
* Upgraded aiohttp to 3.10.5.
* Fixed viz.js CDN

3.3.2 (2023-09-18)
------------------

* Added add_template_path function to the web component.

3.3.1 (2023-09-18)
------------------

* Added menu entries support for the web interface.
* Minor typos in documentation.

3.3.0 (2023-06-13)
------------------

* Updated to Python>=3.8
* Changed the way agents are launched (now with `spade.run()`)
* Python 3.11 still not supported due to a bug in `aiohttp`
* Deprecated support for Python<=3.7

3.2.3 (2022-12-13)
------------------

* Updated third-party libs

3.2.2 (2021-11-25)
------------------

* Hotfix for the event loop in windows when python is 3.6

3.2.1 (2021-11-16)
------------------

* Fixed event loop for windows

3.2.0 (2021-07-13)
------------------

* Added support for Python 3.8 and 3.9
* Fixed support for Linux, Windows and macOS

3.1.9 (2021-07-08)
------------------

* Minor fix in docs.

3.1.8 (2021-07-08)
------------------

* Added examples.
* Fixed documentation examples.
* Added Github CI support.

3.1.7 (2021-06-25)
------------------

* Added hooks for plugins.
* Minor bug fixings.

3.1.6 (2020-05-22)
------------------

* Fixed coverage and ci.

3.1.5 (2020-05-21)
------------------

* Fixed how to stop behaviours.
* Fixed some tests.
* Blackstyled code.

3.1.4 (2019-11-04)
------------------

* Fixed issue with third party versions.
* Use factories in tests.
* Updated documentation and examples.
* Minor bug fixing.

3.1.3 (2019-07-18)
------------------

* Added BDI plugin (https://github.com/javipalanca/spade_bdi).
* Improved the platform stop (quit_spade).
* Minor bug fixing.

3.1.2 (2019-05-14)
------------------

* Hotfix docs.

3.1.1 (2019-05-14)
------------------

* Added Python 3.7 support.
* Added Code of Conduct.
* Minor bugs fixed.

3.1.0 (2019-03-22)
------------------

* Agents now run in a single event loop managed by the container.
* Behaviors can be waited for using the "join" method.
* To check if a behaviours is done you can now use the "is_done" method.
* The "setup" method is now a coroutine.
* New "quit_spade" helper to stop the whole process.
* The "start" and "stop" methods change depending on the context, since it is the container who will properly start or stop the agent.
  They return a coroutine or a future depending on whether they are called from a coroutine or a synchronous method.

3.0.9 (2018-10-24)
------------------

* Added raw parameter to allow raw web responses.
* Changed default agent urls to the "/spade" namespace to avoid conflicts.

3.0.8 (2018-10-02)
------------------

* Added a container mechanism to speedup local sends.
* Added performance example.
* Improved API doc.
* Added container tests.

3.0.7 (2018-09-27)
------------------

* Fixed bug when running FSM states.
* Improved Message __str__.
* Fixed bug when thread is not defined in a message.
* aioxmpp send method is now in client instead of stream.

3.0.6 (2018-09-27)
------------------

* Added statement to relinquish the cpu at each behaviour loop.
* Message Thread is now stored as metadata for simplicity.

3.0.5 (2018-09-21)
------------------

* Added JSON responses in web module.
* Some improvements in aiothread management.

3.0.4 (2018-09-20)
------------------

* Added coroutines to start agents from within other agents.
* Improved API doc format.


3.0.3 (2018-09-12)
------------------

* Rename internal templates to avoid conflicts.
* Added API doc.
* Minor bug fixes.

3.0.2 (2018-09-12)
------------------

* Fixed presence notification updates.
* Fixed FSM graphviz visualization.
* Raise AuthenticationFailure Exception when user is not registered or user or password is wrong.
* Import init improvements.
* Attribute auto_register is now default True.
* Improved documentation.
* Other minor fixes.

3.0.1 (2018-09-07)
------------------

* Minor doc fixings and improvements.


3.0.0 (2017-10-06)
------------------

* Started writing 3.0 version.
