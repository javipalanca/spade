# Barriers

Barriers make agents wait for each other: to [start together](#starting-agents-together), to
[wait at the same point](#waiting-at-a-barrier-at-any-moment) again and again, to gather
[a number of agents](#by-number) whoever they are, or the members of [a group](#open-groups) that agents join and leave.
An agent gets a barrier with `self.barrier(...)` (in the agent or in one of its behaviours). The name comes first; the
other arguments say which kind it is:

```python
self.barrier("market", participants=["a@server", "b@server"])  # these agents
self.barrier("batch", parties=50)                               # each 50 agents, coordinated by this one
self.barrier("phase")                                           # a group of agents, coordinated by this one
self.barrier("batch", coordinator="boss@server")                # a barrier of another agent
```

What it gets is the barrier as this agent sees it: `await barrier.wait()` waits at it, the same in every kind of
barrier; `join()` and `leave()` an open group; `abort()` in the agent that coordinates it.

## Starting agents together

A common problem: you start several agents, the first ones begin their work and send messages, and the agents that
should receive them do not exist yet. Those messages are lost.

A **barrier** solves it: each agent connects and runs its `setup()`, but its behaviours wait until all the agents of
the barrier have started. Then they all begin at once.

### Agents of the same program

Start them with `start_agents(..., barrier=True)`:

```python
import spade


async def main():
    buyer = Buyer("buyer@localhost", "secret")
    sellers = [Seller(f"seller{i}@localhost", "secret") for i in range(3)]

    await spade.start_agents([buyer, *sellers], barrier=True)
    # here the behaviours of all of them have begun
    await spade.wait_until_finished(buyer)


spade.run(main())
```

The code of the agents does not change. `start_agents` returns when their behaviours have begun. With
`timeout=30`, if not all of them start in 30 seconds, it stops them and raises `BarrierTimeout`; and if one of them
cannot start (e.g. a wrong password), it stops the others and raises its error.

### Agents of several programs or machines

Give the barrier a name and the JIDs of all its agents (its *participants*), in every program. Each program starts its
own agents with them:

```python
everybody = ["buyer@server", "seller1@server", "seller2@server"]
await spade.start_agents([buyer], barrier="market", participants=everybody, timeout=60)
```

`start_agents` returns when all the agents of the barrier, in every program, have started, and the behaviours of
these ones have begun. With `timeout`, if not all of them start in time, it stops the agents of this program and
raises `BarrierTimeout` (with the `missing` agents). The agents can wait at the same barrier again later, with
`self.barrier("market", participants=everybody)` (see [below](#waiting-at-a-barrier-at-any-moment)).

To start an agent without waiting for the others, give `start()` the barrier:

```python
market = agent.barrier("market", participants=everybody)
await agent.start(barrier=market)
```

`start()` returns when the agent has connected and run its `setup()`, so you can start several agents one after
another. Nothing else is needed: its behaviours wait until all the agents of the barrier have started, and then they
begin on their own (the messages that arrive meanwhile wait in their mailboxes). `agent.waiting_at_barrier` says whether
it is still waiting.

!!! note "SPADE 4.3"
    `agent.start(barrier=spade.Barrier(name, jids))` still works. `await barrier.wait()`, which waited until the
    agents of the program had begun, works with a `DeprecationWarning`: `start_agents(..., barrier=name,
    participants=jids)` returns when they have begun.

While an agent waits, the messages that it receives are kept in the mailboxes of its behaviours, and the behaviours
that you add then also wait. `agent.waiting_at_barrier` says whether it is waiting.

### How it works

The agents of the barrier, sorted by JID, form a tree in which each agent has at most `fanout` children (16 by
default): the first agent is the root, the next 16 are its children, and so on. Every program computes the same tree
from the JIDs, without talking.

1. An agent is *ready* when it and all the agents below it have arrived. Then it tells its parent.
2. When an agent arrives, it tells those of its children that are not ready yet that it is waiting for them, so a
   child that was ready before its parent connected tells it again.
3. When the root is ready, everybody is there: the root releases its children, and the release goes down the tree.

The agents tell each other with *directed presences* with a
`<barrier xmlns="urn:spade:barrier" name="market" type="ready" fanout="16"/>` element. A directed presence needs no
subscription, so the rosters of the agents do not change, and it works with any XMPP server. The agents of the same
program that share a `Barrier` send each other nothing: they see each other at once. `start_agents(..., barrier=True)`
sends no presence at all.

So the barrier scales: N agents need about 2N presences (a few more if some connect long before their parents), each
agent sends a handful of them whatever N is, and the release takes as many steps as the tree is deep (3 for 1000
agents). Starting 1000 agents is limited by connecting them to the XMPP server, not by the barrier: with many agents,
give `start()` a longer `timeout` if the server is slow to accept them.

The agents of several programs are released a moment apart, as the release goes down the tree: an agent may receive
a message while it still waits. The message is not lost: it waits in the mailbox of its behaviour, which reads it
when it begins.

A program knows which agents of other programs arrived only through the tree: it hears that an agent *and all those
below it* arrived. So, until the release, `barrier.missing` (and the `missing` of `BarrierTimeout`) is the agents not
*known* to have arrived, and may include some that did arrive.

## Waiting at a barrier at any moment

`await barrier.wait()` waits at a barrier, at any moment and as many times as it needs. With a barrier of
participants, each wait is a *round*: the agents wait for each other again, by the same tree.

```python
class Simulation(CyclicBehaviour):
    async def on_start(self):
        self.step = self.barrier("step", participants=SIMULATED_AGENTS, timeout=60)

    async def run(self):
        await self.compute_step()
        done = await self.step.wait()
        # here every agent has finished the step done.generation
```

`self.barrier(name, participants=None, *, parties=None, coordinator=None, timeout=None, retry=1.0, fanout=16)`:

| Argument | What it is |
| --- | --- |
| `name` | The name of the barrier: the same in every agent and program. |
| `participants` | The JIDs of all the agents of the barrier: they wait for each other, with no coordinator. |
| `parties` | How many agents a barrier coordinated by this agent releases at once (see [below](#by-number)). |
| `coordinator` | The JID of the agent that coordinates the barrier, if it is another one. |
| `timeout` | The default `timeout` of `wait()`, in seconds. `None` (the default) waits forever. |
| `retry` | Seconds before an agent tells the barrier again that it waits, if it was not released; the delay doubles each time (up to 32 times `retry`). |
| `fanout` | The most children of an agent in the tree of a barrier of participants (see [below](#how-it-works)): the same in every program. |

The agents of a program that ask for the same barrier share it: they send each other nothing. Asking again for a
barrier gives the same one.

`wait(timeout=None)` returns a `BarrierPass`:

| Field | What it is |
| --- | --- |
| `barrier` | The name of the barrier. |
| `generation` | Which release it was: 0, 1, 2… (for a tree, the round minus one). |
| `index` | The place of the agent in the order of arrival (`None` for a tree). Place 0 can act as the leader. |
| `agents` | The JIDs of the agents released, if they are 100 or fewer (else `None`). |

If it is not released in `timeout` seconds (by default, the `timeout` of the barrier), it raises `BarrierTimeout`.
A timeout only gives up that wait: the agent goes on running, and if it waits again it waits for the same round. The
behaviours of an agent that wait at the same barrier at the same time count as one arrival.

## Barriers with a coordinator

Sometimes the agents do not know each other: you know that 50 agents must gather, not which ones; or agents come and
go. Then one agent *coordinates* the barrier: the one that asks for it without `participants` nor `coordinator`. It is
the only one that knows who waits there. The other agents refer to it by its name and the JID of the coordinator:

```python
class Boss(Agent):
    async def setup(self):
        self.batch = self.barrier("batch", parties=50)


class Worker(Agent):
    class Work(CyclicBehaviour):
        async def on_start(self):
            self.batch = self.barrier("batch", coordinator="boss@server", timeout=30)

        async def run(self):
            result = await self.batch.wait()
            if result.index == 0:
                ...  # the first one of each batch
```

Only the coordinator says how many (`parties`): a barrier of another agent with `parties` is an error. An agent never creates a
barrier in another one: if the coordinator does not have it (yet), it answers that it does not know it, and the agents
that wait ask again (every second at most) until it has it or their timeout expires (`BarrierTimeout`: *boss@server
has no barrier 'batch'*). So the agents and their coordinator can start in any order.

### By number

`self.barrier(name, parties=N)` releases the agents each time N of them have arrived, in batches: the
next one to arrive starts the next batch. The `index` of each agent is its place in the order of arrival.

### Open groups

`self.barrier(name)` is a group: the agents join it and leave it when they like, and the coordinator releases the
members when all of them have arrived.

```python
phase = self.barrier("phase", coordinator="boss@server")
await phase.join()     # from now on, the releases wait for this agent
for step in range(10):
    await phase.wait()
await phase.leave()    # it no longer waits for it
```

An agent that joins while some members wait is waited for too. If a member leaves (or stops) while the others wait,
they may be released at once. An agent that waits at a group it did not join gets a `BarrierError`, and so does `join()` on a barrier that is not
a group. The group is
released whenever its *current* members have all arrived: if some agents must all take part from the first release,
let them join before anyone waits (for instance, gather them first with a barrier by number).

### Timeouts, abort and agents that stop

- A timeout of `wait()` only gives up that wait: the agent leaves the count, and the others go on waiting.
- `barrier.abort()`, only in the coordinator, gives the agents that wait a `BarrierBroken`. The barrier goes on: the
  agents that arrive later wait for the next release.
- An agent that stops leaves the barriers it waits at and the groups it joined.
- If the coordinator stops and starts again, the agents that wait tell it again. A coordinator in a new process does
  not know the members of its group until they wait again, so its first release may not wait for those that have not
  waited yet.

### How it works

The agents and the coordinator talk with directed presences with a
`<barrier xmlns="urn:spade:barrier:groups" name="batch" type="arrive"/>` element: an agent that waits tells the
coordinator that it arrived, the coordinator answers that it counts it and, when the barrier is released, tells each
agent its generation, its index and (up to 100 agents) the JIDs of all of them. So a release of N agents takes about
3N presences, all through the coordinator. An agent tells it again from time to time while it waits (the delay doubles
up to 32 times `retry`), so a lost message, or a coordinator that starts again, only delays the release. An agent that
waits at a barrier of its own talks to itself without the network.

## In the web interface

!!! tip "See them all"
    `python examples/barriers.py` runs every kind of barrier in two processes, with the view of each one at
    <http://localhost:9000/> and <http://localhost:9001/>: the tree of the start, the rounds of a tree, a barrier by
    number, an open group, and how a process that only uses them sees them.

The page of an agent that waits shows *waiting at market (2 missing)*. The
[view of the whole process](web.md#the-view-of-the-whole-process) has a **Barriers** tab with every barrier of the
process: each agent, whether it is of this process or another one, when it arrived and which agents it is still waiting
for (the first 20). A barrier that timed out stays there, with the agents that did not arrive.

![Barriers in the view of the whole process](../assets/images/spade_barriers.png)

Its **Tree** view draws the tree of the barrier as it fills in: an agent turns amber when it arrives, and green when
it and all the agents below it have arrived (the moment it tells its parent). When the root turns green, everybody is
there and the release goes down the tree. The agents of other processes have a dashed border; click an agent of this
process to open it. Up to 24 leaves the tree is drawn top-down with the names of the agents; a larger one is drawn as
a circle, with the root in the middle.

![The tree of a barrier of 14 agents in two processes, filling in](../assets/images/spade_barrier_tree.png)

The **Tree** view of a barrier of participants that the agents wait at with `wait()` shows its last round.

The barriers with a coordinator are shown in full only in the process of the coordinator, the only one that knows who
waits there. A barrier by number is a grid that fills up in the order of arrival: place 0 has a dark ring, the agents
of this process are filled and those of other processes are outlined. Beside it, the last releases: how long each
batch took to fill up and who arrived last.

![A barrier by number, coordinated by this process](../assets/images/spade_barrier_count.png)

An open group is a ring of its members: green when they have arrived, hollow while they have not, outside the ring
(dashed) those that joined since the last release. Its **Releases** view is a grid of members and releases, with the
member that arrived last (the one the others waited for) of each release in amber.

![An open group: its members and its last releases](../assets/images/spade_barrier_group.png)

In the other processes, a barrier of another agent shows the agents of this process that use it: whether they wait and
the coordinator counts them, whether they are still asking a coordinator that does not have it or does not answer,
whether they are members of the group, and their last release.

![The agents of a process that use a barrier of another one](../assets/images/spade_barrier_reference.png)

The events of the agents say who arrives:

| Event | When |
| --- | --- |
| `barrier.waiting` | The agent is at the barrier (`barrier`; `parties` and `missing`: how many). |
| `barrier.arrived` | The agent arrives, or it hears that an agent of another program arrived with the `agents` below it (`jid`; `arrived` and `missing`: how many). |
| `barrier.released` | Everybody is there: the behaviours begin (`parties`: how many). |
| `barrier.timeout` | The timeout expired (`missing`: how many). |
| `barrier.joined` | An agent joined an open group (in the coordinator: `jid`, `members`). |
| `barrier.left` | An agent left an open group (in the coordinator: `jid`, `members`). |
| `barrier.aborted` | The coordinator aborted the barrier (`agents`: how many waited). |

The events of the rounds of `wait()` carry the `round`; those of a barrier with a coordinator carry the
`generation` (and, in the agents that wait, their `index`).
