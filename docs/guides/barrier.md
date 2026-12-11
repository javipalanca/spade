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

`spade.Barrier(name, jids, timeout=None, retry=1.0)`:

| Argument | What it is |
| --- | --- |
| `name` | The name of the barrier: the same in every program. |
| `jids` | The JIDs of all the agents of the barrier. |
| `timeout` | Seconds to wait for all of them. Then the agents that wait are stopped and `wait()` raises `BarrierTimeout` (with the `missing` agents). `None` (the default) waits forever. |
| `retry` | Seconds between the announcements to the agents not heard yet. |

While an agent waits, the messages that it receives are kept in the mailboxes of its behaviours, and the behaviours
that you add then also wait. `agent.waiting_at_barrier` says whether it is waiting.

## How it works

The agents tell each other that they are at the barrier with presence. An agent sends a *directed presence* with a
`<barrier xmlns="urn:spade:barrier" name="market"/>` element to each agent of the barrier that it has not heard yet,
again every `retry` seconds, and answers once to each agent that tells it. A directed presence needs no subscription,
so the rosters of the agents do not change, and it works with any XMPP server. An agent that arrives late hears the
others, as they answer it. The agents of the same program that share a `Barrier` see each other at once, so they
begin at the same time.

The agents of several programs are released a moment apart, as each one hears the others: an agent may receive a
message while it still waits. The message is not lost: it waits in the mailbox of its behaviour, which reads it when
it begins.

## In the web interface

The page of an agent that waits shows *waiting at market (2 missing)*. The
[view of the whole process](web.md#the-view-of-the-whole-process) has a **Barriers** tab with every barrier of the
process: each agent, whether it is of this process or another one, when it arrived and which agents it is still waiting
for. A barrier that timed out stays there, with the agents that did not arrive.

![Barriers in the view of the whole process](../assets/images/spade_barriers.png)

The events of the agents say who arrives:

| Event | When |
| --- | --- |
| `barrier.waiting` | The agent is at the barrier (`barrier`, `parties`, `missing`). |
| `barrier.arrived` | An agent arrives (`jid`, `missing`). |
| `barrier.released` | Everybody is there: the behaviours begin. |
| `barrier.timeout` | The timeout expired (`missing`). |
