# The XMPP server

SPADE agents communicate through an XMPP server: they connect to it with their JID and password, and the server routes
their messages and presence. There are three ways to have one, from the simplest to the most flexible:

| Option | How | Use it for |
| --- | --- | --- |
| [Embedded server](#embedded-server) | `spade.run(main(), embedded_xmpp_server=True)` | Your first agents, examples, tests: the program runs its own server. |
| [`spade run`](#the-spade-run-command) | `spade run` in a terminal | Several programs whose agents talk to each other; a log of the server. |
| [A dedicated server](#a-dedicated-xmpp-server) | Prosody, ejabberd, Openfire... | Production systems, agents on several machines, chatting with humans. |

All of them work with the same agent code: only the JIDs (their domain) and the way you start the program change.

## Embedded server

`spade.run()` runs the main coroutine of your program (see [Your first agent](first-agent.md)). With
`embedded_xmpp_server=True`, it also starts an XMPP server ([PyJabber](https://github.com/javipalanca/PyJabber)) before
running it, and stops it at the end:

```python
import spade


async def main():
    agent = MyAgent("agent1@localhost", "password")
    await agent.start()
    ...


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

This is the easiest way to run SPADE: there is no server to install or manage, and the agents are registered
automatically (with an in-memory database, which is lost when the program ends).

!!! note "The domain is `localhost`"
    The embedded server uses `localhost` as its XMPP domain: the JIDs of your agents must be like `agent1@localhost`.

The embedded server listens on the default XMPP ports: **5222** for the agents and **5269** for other servers. If they
are in use (e.g. by another XMPP server), `spade.run()` raises an `OSError` before running the coroutine. The optional
parameter `xmpp_server_options` configures the embedded server: `client_port`, `server_port`, `host` (the XMPP domain,
`localhost` by default) and the other parameters of the PyJabber server. The agents connect to a port other than 5222
with the `port` parameter of the agent:

```python
async def main():
    agent = MyAgent("agent1@localhost", "password", port=6222)
    await agent.start()


if __name__ == "__main__":
    spade.run(
        main(),
        embedded_xmpp_server=True,
        xmpp_server_options={"client_port": 6222, "server_port": 6269},
    )
```

!!! note
    The HTTP server for the [file transfers](../guides/files.md) of PyJabber always listens on port 9090.

!!! warning "Always use `if __name__ == "__main__":`"
    Call `spade.run()` inside `if __name__ == "__main__":` when you use the embedded server, as in the examples.
    PyJabber runs some work in other processes and, since Python 3.14, Python starts them by importing the main module
    again (the `forkserver` method on Linux, `spawn` on Windows and macOS): without that guard the program is run
    again in each process, and the agents cannot connect.

## The `spade run` command

The same server can be launched on its own, apart from any agent, with the `spade run` command. This is useful when
several programs (or machines) run agents that talk to each other, and to see a log of the messages that the agents
exchange:

```console
$ spade run
╭─────────────────────────────── SPADE ────────────────────────────────╮
│ SPADE - Smart Python Agent Development Environment                   │
│ ...                                                                  │
╰──────────────────────────────────────────────────────────────────────╯
INFO: Starting protocols...
INFO: Serving admin webpage on http://localhost:9090
INFO: Client domain => localhost
INFO: Server is listening clients on [('127.0.0.1', 5222), ('192.168.1.10', 5222)]
INFO: Server is listening servers on [('127.0.0.1', 5269), ('192.168.1.10', 5269)]
SUCCESS: Server started...
```

Then run your programs with `spade.run(main())`, **without** `embedded_xmpp_server=True` (the ports of the server are
already in use). As with the embedded server, the XMPP domain is `localhost` by default, so the JIDs of the agents are
like `agent1@localhost`.

The main options of `spade run` (see `spade run --help` for all of them):

| Option | Meaning |
| --- | --- |
| `--host` | The XMPP domain of the server (default `localhost`). The JIDs of the agents are `name@<host>`. |
| `--bind` | An IPv4 address (or host name) to listen on; it can be repeated (e.g. `--bind 0.0.0.0` to listen on all the interfaces). By default, the server listens on the host and on the local IP of the machine. |
| `--client_port` / `--server_port` | The ports for the agents (default 5222) and for other servers (default 5269). |
| `--memory` | Keep the database in memory (nothing is saved). |
| `--db` / `--purge` | The database file (default `server.db`), and empty it. |
| `--debug` | Debug mode: a more detailed log. |

!!! warning "Changed in SPADE 4.2"
    Up to SPADE 4.1, `--host` was also the address to listen on, and its default was `0.0.0.0`. Now `--host` is only
    the XMPP domain: `--host 0.0.0.0` is translated into `--host localhost --bind 0.0.0.0`.

## A dedicated XMPP server

Any XMPP server can be used with SPADE. [Prosody](https://prosody.im) is a well-tested solution, but there is a wide
range of [XMPP servers](https://xmpp.org/software/servers/) with large communities. A dedicated server is the right
choice for agents in several machines, or for humans that chat with the agents from their XMPP clients.

- The JIDs of the agents use the domain of the server (e.g. `agent1@myserver.org`).
- The agents register themselves (`agent.start(auto_register=True)`, the default) if the server allows in-band
  registration ([XEP-0077](https://xmpp.org/extensions/xep-0077.html)); otherwise, create their accounts in the server
  (see [Getting started with XMPP](https://xmpp.org/getting-started/)).
- For [file transfers](../guides/files.md), the server must support HTTP File Upload
  ([XEP-0363](https://xmpp.org/extensions/xep-0363.html)).
- Do not use `embedded_xmpp_server=True` in the same machine: its ports would conflict with the ones of your server.

## Connecting to the server

`await agent.start()` connects the agent to the server of its domain, registering it if needed. If the server cannot
be reached, it keeps retrying for `timeout` seconds (10 by default) and then raises `spade.agent.ConnectionFailure`:

```python
from spade.agent import ConnectionFailure

try:
    await agent.start(timeout=30)  # None waits forever
except ConnectionFailure:
    print("Is the XMPP server running?")
```

| Parameter | Where | Meaning |
| --- | --- | --- |
| `port` | `Agent(jid, password, port=5222)` | The port of the server (5222 by default). |
| `verify_security` | `Agent(jid, password, verify_security=False)` | Verify the TLS certificate of the server (off by default, as the embedded server uses a self-signed one). |
| `auto_register` | `agent.start(auto_register=True)` | Register the agent in the server if it does not exist. |
| `timeout` | `agent.start(timeout=10.0)` | Seconds to keep trying to connect. |
