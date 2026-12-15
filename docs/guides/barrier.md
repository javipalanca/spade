# Starting agents together

A common problem: you start several agents, the first ones begin their work and send messages, and the agents that
should receive them do not exist yet. Those messages are lost.

A **barrier** solves it: each agent connects and runs its `setup()`, but its behaviours wait until all the agents of
the barrier have started. Then they all begin at once.

## Agents of the same program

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

## Agents of several programs or machines

Give each agent a `spade.Barrier` with the same name and the JIDs of all the agents, and start it with it:

```python
barrier = spade.Barrier("market", ["buyer@server", "seller1@server", "seller2@server"])
await agent.start(barrier=barrier)
```

`start()` does not wait for the others: it returns when the agent has connected and run its `setup()`, so you can
start several agents one after another. `await barrier.wait()` waits until the agents of the barrier that this
program started have begun (or raises `BarrierTimeout`).

`spade.Barrier(name, jids, timeout=None, retry=1.0, fanout=16)`:

| Argument | What it is |
| --- | --- |
| `name` | The name of the barrier: the same in every program. |
| `jids` | The JIDs of all the agents of the barrier. |
| `timeout` | Seconds to wait for all of them, from the moment the first agent of this program joins. Then the agents that wait are stopped and `wait()` raises `BarrierTimeout` (with the `missing` agents). `None` (the default) waits forever. |
| `retry` | Seconds before an agent that is ready tells its parent again, if it was not released; the delay doubles each time (up to 32 times `retry`). |
| `fanout` | The most children of an agent in the tree (see below): the same in every program. |

While an agent waits, the messages that it receives are kept in the mailboxes of its behaviours, and the behaviours
that you add then also wait. `agent.waiting_at_barrier` says whether it is waiting.

## How it works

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

## In the web interface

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

The events of the agents say who arrives:

| Event | When |
| --- | --- |
| `barrier.waiting` | The agent is at the barrier (`barrier`; `parties` and `missing`: how many). |
| `barrier.arrived` | The agent arrives, or it hears that an agent of another program arrived with the `agents` below it (`jid`; `arrived` and `missing`: how many). |
| `barrier.released` | Everybody is there: the behaviours begin (`parties`: how many). |
| `barrier.timeout` | The timeout expired (`missing`: how many). |
