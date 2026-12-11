# Upgrading to SPADE 4.2

SPADE 4.2 keeps the API of SPADE 4.1: most programs work without changes. This page lists what you may have to change,
and the new features that make your code simpler. The [release history](history.md) summarizes all the changes.

## Installation

- **Python 3.11 or later** is required.
- SPADE depends on the official **`slixmpp`** package again, instead of the `slixmpp-multiplatform` fork. Both install
  the `slixmpp` module, so uninstall the fork **before** upgrading SPADE:

    ```console
    $ pip uninstall slixmpp-multiplatform
    $ pip install --upgrade spade
    ```

    If you uninstalled it afterwards, restore `slixmpp` with `pip install --force-reinstall slixmpp` (or
    `uv sync --reinstall-package slixmpp`). A `uv sync` from the old to the new version does it right.

- SPADE requires **PyJabber 0.5.0** or later (installed with SPADE).

## Changes that may affect your code

### The `spade run` command

`--host` is now only the XMPP domain of the server, and its default is `localhost`. The new `--bind` option sets the
addresses to listen on. `--host 0.0.0.0` still works: it is translated into `--host localhost --bind 0.0.0.0`. See
[The `spade run` command](../getting-started/xmpp-server.md#the-spade-run-command).

### Connecting

`await agent.start()` no longer waits forever when the XMPP server cannot be reached: after `timeout` seconds (10 by
default) it raises `spade.agent.ConnectionFailure`. Use `start(timeout=None)` to keep waiting as before.

### Behaviours

- **Stopping interrupts the waits.** `kill()`, `agent.remove_behaviour()` and `agent.stop()` interrupt a behaviour that
  is waiting in `receive()`, or sleeping in a `PeriodicBehaviour` or a `TimeoutBehaviour`: its `run()` ends with
  `asyncio.CancelledError` (its `finally` blocks are run), and then its `on_end()` is run. Do not catch
  `CancelledError` without raising it again.
- **`agent.stop(timeout=5.0)`** kills the behaviours and waits for them to end before disconnecting the agent; the ones
  still running after `timeout` seconds are cancelled.
- **`behaviour.join(timeout)`** raises the builtin `TimeoutError`.
- **`spade.behaviour.Behaviour`** is the base class of every behaviour. `CyclicBehaviour` is still the base of the
  other kinds, so `isinstance(b, CyclicBehaviour)` is still true for all of them.
- An `FSMBehaviour` state that does not call `set_next_state()` is a final state, as documented (it repeated its
  previous transition).

### Messages

- `Message(body=None)` has an empty body (`""`), like the messages received through XMPP.
- `Message.metadata` is a public property.
- The thread of a message is sent in the standard XMPP `<thread/>` element (and still in the metadata, for older
  SPADE versions).
- A message delivered to an agent of the same program is a copy: the receiver no longer shares (and changes) the
  object of the sender.
- `agent.traces.store` is a `deque` (newest event first).

### Web interface

- **Stopping the agent, killing a behaviour and unsubscribing from a contact are `POST` requests.** The internal
  templates use forms: if your own templates link to these URLs, change the links into forms (see
  [Web interface](../guides/web.md)).
- The templates are rendered by SPADE (`agent.web.env` is the Jinja2 environment), and `aiohttp_jinja2` is no longer a
  dependency: your templates and controllers work as before, but the `url()` and `static()` helpers of
  `aiohttp_jinja2` are not available in the templates.
- `spade.web` is a package. `from spade.web import WebApp` and the public API of `agent.web` (`start()`, `add_get()`,
  `add_post()`, `add_menu_entry()`, `add_template_path()`, `env`...) work as before. These internal parts moved:

    | Before | Now |
    | --- | --- |
    | The controllers of the internal pages (`agent.web.index()`, `agent.web.get_behaviour()`...) | `agent.web.dashboard` |
    | `agent.web.agent_processor()` | `agent.web.dashboard.page_context()` |
    | `agent.web.timeago()` | `agent.web.dashboard.timeago()` |
    | `agent.web.menu_entries` | `agent.web.dashboard.menu_entries` |
    | `agent.web.loaders` | `agent.web.renderer.loaders` |
    | `start_server_in_loop()` | removed |

!!! note "SPADE 4.3 (unreleased)"
    - The internal templates were rewritten: they no longer use AdminLTE, Bootstrap or jQuery, and
      `internal_tpl_macros.html` was removed. Your templates that extend `internal_tpl_base.html` with its
      `content_title` and `content` blocks keep working, with the new look.
    - The behaviour page is `/spade/behaviours/<id>/`; the old `/spade/behaviour/<kind>/<name>/` redirects to it.
    - Menu entries use the icons of SPADE (Font Awesome classes still work, loading it from its CDN).
    - Starting a web interface shows the logs of the agents: if your program does not configure `logging` (the root
      logger has no handlers), SPADE lowers the root logger to `INFO`. Nothing new is printed (without handlers only
      warnings are printed), but call `logging.basicConfig(...)` with its `level` if you configure `logging` later.
    - The listeners of the container (`Container.add_listener()`) are told about an agent when it is created: its
      event bus (`agent.events`) exists before it registers.

### Event loop

SPADE no longer sets an event loop policy (they are deprecated since Python 3.14): `spade.run()` creates its loop with
uvloop (winloop on Windows) if it is installed, without changing the global policy of your program. Agents and
behaviours no longer call `asyncio.set_event_loop()`.

## New features you may want to use

- **Wait for a message without time limit:** `await self.receive(timeout=math.inf)` (instead of a huge timeout). See
  [Waiting for messages](../guides/messages.md#waiting-for-messages).
- **Agents as context managers:** `async with MyAgent(jid, password) as agent:` starts the agent and stops it at the
  end of the block.
- **Send from the agent:** `await agent.send(msg)`, e.g. from `setup()` or from the main coroutine.
- **Configure the embedded server:** `spade.run(main(), embedded_xmpp_server=True, xmpp_server_options={...})`. See
  [Embedded server](../getting-started/xmpp-server.md#embedded-server).
- **Coroutines as presence handlers:** `async def on_available(...)` works.
- **Stop only the web server:** `await agent.web.stop()`.
- **Type hints:** SPADE is fully annotated and has a `py.typed` marker, so mypy and pyright check your code against
  its API.
- **FIPA-ACL messages** work with templates (their metadata was not sent). See
  [FIPA-ACL messages](../guides/fipa.md).
