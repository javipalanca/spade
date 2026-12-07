# The agent model

A SPADE agent is a Python object with a connection to an XMPP server, a message dispatcher and a set of behaviours
that the dispatcher gives the messages to. This page explains these pieces; [Your first agent](first-agent.md) puts
them to work.

```mermaid
flowchart LR
    server[("XMPP server")]
    subgraph agent ["Agent  (name@server)"]
        direction TB
        dispatcher["Message dispatcher"]
        b1["Behaviour A<br/>template: performative=request"]
        b2["Behaviour B<br/>template: sender=friend@server"]
        b3["Behaviour C<br/>(no template)"]
        dispatcher -- matches --> b1
        dispatcher -- matches --> b2
        dispatcher -- matches --> b3
    end
    server <-- "XMPP stream" --> dispatcher
```

## The identity of an agent: its JID

Every agent has an identifier called **Jabber ID** (JID) and a password to connect to its XMPP server. A JID has the
form `username@domain`, like an e-mail address: e.g. `myagent@localhost`. The JID is the name of the agent in the
platform: other agents use it to send it messages, or to subscribe to its presence. `agent.jid` is the JID of an
agent and `agent.name` its username (`myagent`).

## The connection to the platform

Communications in SPADE are handled by means of the [XMPP protocol](https://xmpp.org). XMPP has a mechanism to
register and authenticate users against an XMPP server, and SPADE agents use it to register on the server as XMPP
clients (`agent.start()` registers the agent if it does not exist yet).

After that, each agent keeps an open and persistent XMPP stream with the server. Through it the agent sends and
receives messages, and its presence (whether it is available or not). The server can be any XMPP server, or the one
that SPADE runs for you (see [The XMPP server](xmpp-server.md)).

!!! note
    Agents in the same Python program send their messages to each other directly, without the XMPP server, but the
    result is the same as through XMPP: each agent receives its own copy of the message.

## The message dispatcher

Each agent has an internal message dispatcher. It acts like a mailman: when a message for the agent arrives, it puts
it in the mailbox of the right behaviour; and when a behaviour sends a message, the dispatcher puts it in the
communication stream. It is all done automatically by SPADE.

## The behaviours

A **behaviour** is a task that an agent runs, following a repeating pattern. An agent can have as many behaviours as
needed, and runs them concurrently (they are `asyncio` tasks). SPADE provides several kinds of behaviours:

| Behaviour | Runs its `run()` method |
| --- | --- |
| `CyclicBehaviour` | Again and again, until it is killed. |
| `OneShotBehaviour` | Once. |
| `PeriodicBehaviour` | Every `period` seconds. |
| `TimeoutBehaviour` | Once, at a given time. |
| `FSMBehaviour` | As a finite-state machine: each state is a behaviour, and decides the next one. |

Cyclic and periodic behaviours are useful for repetitive tasks, one-shot and timeout behaviours for occasional tasks,
and finite-state machines for more complex behaviours. See [Behaviours](../guides/behaviours.md).

## Templates: which messages each behaviour receives

Each behaviour can have a **template** attached to it. When a message arrives, the dispatcher compares it with the
templates of the behaviours and delivers it to the behaviours whose templates match it (e.g. the messages with the
performative `request`, or the messages from `friend@server`). A behaviour without template receives every message.
This way, each behaviour selects the kind of messages it wants to receive. See
[Messages and templates](../guides/messages.md).

## Presence and contacts

Agents, like the users of an instant messaging application, have a **presence** (available, away, busy...) and a list
of **contacts**. An agent subscribes to the presence of other agents and is notified in real time when they change it.
See [Presence notification](../guides/presence.md).

## Asynchronous agents

SPADE is built on [asyncio](https://docs.python.org/3/library/asyncio.html): behaviours are coroutines (`async def`)
that run concurrently in the same thread, and they must `await` the operations that wait (receiving a message,
sleeping with `asyncio.sleep()`...), so that the other behaviours and agents can run meanwhile. A SPADE program runs
its main coroutine with `spade.run()`.

!!! warning
    Do not block the event loop in a behaviour: `time.sleep()` or a long computation stops all the agents of the
    program. Use `await asyncio.sleep()`, and run blocking code in a thread with `await asyncio.to_thread(...)`.


## Starting many agents

`await agent.start()` automatically shares a limit of **100 simultaneous
connection attempts** with the other agents in the container. `asyncio.gather`
and `spade.start_agents` use the same protection. Waiting for a turn does not
consume the connection timeout (10 seconds by default); `setup()` and the
post-connection hook run outside the limit, so they can start other agents.

On Unix, the first connection attempt also requests a **16384 soft file
descriptor limit** for the process. It never lowers an existing limit or raises
the hard limit. If the OS refuses the increase, SPADE logs the effective limit.

```python
import spade

spade.run(main(), startup_options=spade.StartupOptions(
    max_concurrent_starts=100,
    fd_limit_target=16384,
))
```

Explicit fields override the environment. Omitted fields read
`SPADE_STARTUP_CONCURRENCY` (default `100`) and `SPADE_FD_LIMIT_TARGET` (default
`16384`) once when constructing the options. Without explicit options, these
are resolved at the first connection attempt. Concurrency must be a positive
integer. Set the FD target to `None` in Python or `0` in either interface to
leave the OS limit unchanged. When using an existing asyncio loop, call
`Container().configure_startup(StartupOptions(...))` before any agent starts.
Settings cannot be changed after connection admission has been initialized.

The XMPP server is a separate process with its own limits. PyJabber's startup
protection is configured with `PYJABBER_NEGOTIATION_CONCURRENCY`,
`PYJABBER_NEGOTIATION_CAPACITY`, `PYJABBER_NEGOTIATION_TIMEOUT`, and
`PYJABBER_FD_LIMIT_TARGET` (requires a PyJabber version providing these settings).
For an embedded server, pass its `Parameters` fields in `xmpp_server_options`.

Native Windows has no `resource.RLIMIT_NOFILE`; FD adjustment is skipped, while
connection admission still applies. These settings do not guarantee a given
agent capacity: each agent still uses a separate XMPP connection, and available
sockets, memory, CPU and server capacity remain constraints. An agent
startup is cleaned up when it fails or is cancelled; cancellation while waiting
for a turn does not open a connection.
