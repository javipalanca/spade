# Behaviours

Behaviours are the tasks of an agent: an agent does its work in its behaviours, and it runs all of them concurrently.
This guide explains the life cycle of a behaviour and each kind of behaviour that SPADE provides.

## The kinds of behaviours

Every behaviour derives from the abstract class `spade.behaviour.Behaviour`, which has what all of them have in common
(`run()`, `on_start()`, `on_end()`, `send()`, `receive()`, `kill()`, `join()`...). `Agent.add_behaviour()` takes any
of them:

```text
Behaviour
└── CyclicBehaviour          runs run() until it is killed
    ├── OneShotBehaviour     runs run() once
    │   ├── TimeoutBehaviour runs run() once, at a given time
    │   └── State            a state of an FSMBehaviour
    ├── PeriodicBehaviour    runs run() every period seconds
    └── FSMBehaviour         a finite-state machine of states
```

To create a behaviour, inherit from the class of the kind you need and override `run()`. (All of them are also
`CyclicBehaviour` subclasses, as in previous versions of SPADE.)

## The life cycle of a behaviour

```mermaid
flowchart LR
    add["add_behaviour()"] --> start["on_start()"] --> run["run()"]
    run -- "not done" --> run
    run -- "done or killed" --> end_["on_end()"]
```

1. **`agent.add_behaviour(behaviour, template=None)`** adds the behaviour to the agent, and starts it if the agent is
   running (or when the agent starts). The optional [template](messages.md#templates) selects the messages that the
   behaviour receives.
2. **`on_start()`** is run once, before the first iteration: initialize the data of the behaviour here.
3. **`run()`** is run once per iteration, until the behaviour is done (a one-shot behaviour, after one iteration) or
   killed.
4. **`on_end()`** is run once, when the behaviour ends.

`on_start()`, `run()` and `on_end()` are coroutines (`async def`). Inside them, the behaviour has access to its agent
(`self.agent`), can send and receive messages (`await self.send(msg)`, `await self.receive(timeout)`) and use the
knowledge base of the agent (`self.set(name, value)`, `self.get(name)`).

### Finishing a behaviour

A behaviour ends when it is **killed**: by itself with `self.kill(exit_code=None)`, from another behaviour or from
outside with `behaviour.kill()`, when it is removed from the agent (`agent.remove_behaviour(behaviour)`), or when the
agent is stopped. Then it is not run again, and its `on_end()` is run.

- **`behaviour.exit_code`** is the exit code given to `kill()`, or set by the behaviour (`self.exit_code = ...`). It can
  be of any type. If `on_start()`, `run()` or `on_end()` raises an exception, the behaviour is killed and the
  exception is its exit code (and it is logged with its traceback).
- **`behaviour.is_killed()`** tells whether it was killed, and **`behaviour.is_done()`** whether it has finished its
  work (e.g. a one-shot behaviour after its iteration).
- **`await behaviour.join(timeout=None)`** waits until the behaviour ends. With a `timeout` (in seconds), it raises
  `TimeoutError` if the behaviour has not ended in time.

!!! warning "`kill()` does not interrupt the code of `run()`"
    `kill()` marks the behaviour to end: the current iteration of `run()` goes on until it returns (`return` after
    `self.kill()` to end it at once). But a behaviour **waiting** in `receive()`, or sleeping between activations of a
    `PeriodicBehaviour` or `TimeoutBehaviour`, is interrupted: the wait raises `asyncio.CancelledError` (`finally`
    blocks are run), and then its `on_end()` is run.

`await agent.stop(timeout=5.0)` kills all the behaviours of the agent and waits for them to end before disconnecting
it. A behaviour that is still running after `timeout` seconds (e.g. blocked in its own `await`) is cancelled.

### Adding and removing behaviours

Behaviours can be added at any moment: in the `setup()` of the agent, from another behaviour, or from outside the
agent. `agent.remove_behaviour(behaviour)` kills a behaviour and removes it from the agent;
`agent.has_behaviour(behaviour)` tells whether it is in the agent. `agent.behaviours` is the list of behaviours of the
agent. A removed (or ended) behaviour can be added again: it starts from the beginning, with its `on_start()`.

## CyclicBehaviour and OneShotBehaviour

A **`CyclicBehaviour`** runs its `run()` again and again until it is killed: it is the loop of an agent that, e.g.,
attends the requests it receives. A **`OneShotBehaviour`** runs its `run()` once and ends: a single task, like
sending a message. Both were introduced in [Your first agent](../getting-started/first-agent.md):

```python
import math

from spade.behaviour import CyclicBehaviour, OneShotBehaviour


class AnswerRequests(CyclicBehaviour):
    async def run(self):
        msg = await self.receive(timeout=math.inf)  # wait for the next message
        await self.send(msg.make_reply())


class SayHello(OneShotBehaviour):
    async def run(self):
        await self.send(Message(to="friend@localhost", body="Hello!"))
```

## PeriodicBehaviour

A `PeriodicBehaviour` runs its `run()` every `period` seconds. By default, the first run is right after it starts;
`start_at` (a `datetime`) delays it. The activations follow a monotonic clock, so a change of the clock of the
computer (DST, NTP) does not delay or repeat them. `period` can be changed while the behaviour runs
(`self.period = 5`).

In this example, an agent sends a message every 2 seconds, starting 5 seconds after it starts, and another agent
receives them:

```python
import datetime

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, PeriodicBehaviour
from spade.message import Message


class PeriodicSenderAgent(Agent):
    class InformBehav(PeriodicBehaviour):
        async def on_start(self):
            self.counter = 0

        async def run(self):
            print(f"PeriodicSenderBehaviour running at {datetime.datetime.now().time()}: {self.counter}")
            msg = Message(to=self.get("receiver_jid"), body="Hello World")
            await self.send(msg)
            print("Message sent!")

            if self.counter == 5:
                self.kill()
            self.counter += 1

        async def on_end(self):
            await self.agent.stop()

    async def setup(self):
        print(f"PeriodicSenderAgent started at {datetime.datetime.now().time()}")
        start_at = datetime.datetime.now() + datetime.timedelta(seconds=5)
        self.add_behaviour(self.InformBehav(period=2, start_at=start_at))


class ReceiverAgent(Agent):
    class RecvBehav(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)  # wait for a message for 10 seconds
            if msg:
                print(f"Message received with content: {msg.body}")
            else:
                print("Did not receive any message after 10 seconds")
                self.kill()

        async def on_end(self):
            await self.agent.stop()

    async def setup(self):
        print("ReceiverAgent started")
        self.add_behaviour(self.RecvBehav())


async def main():
    receiver = ReceiverAgent("receiver@localhost", "password")
    await receiver.start()

    sender = PeriodicSenderAgent("sender@localhost", "password")
    sender.set("receiver_jid", "receiver@localhost")  # store it in the knowledge base of the sender
    await sender.start()

    await spade.wait_until_finished([receiver, sender])
    print("Agents finished")


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python periodic.py
ReceiverAgent started
PeriodicSenderAgent started at 17:40:39.901903
PeriodicSenderBehaviour running at 17:40:44.905227: 0
Message sent!
Message received with content: Hello World
PeriodicSenderBehaviour running at 17:40:46.906229: 1
Message sent!
Message received with content: Hello World
...
PeriodicSenderBehaviour running at 17:40:54.904886: 5
Message sent!
Message received with content: Hello World
Did not receive any message after 10 seconds
Agents finished
```

## TimeoutBehaviour

A `TimeoutBehaviour` runs its `run()` once, like a one-shot behaviour, but at a given time (`start_at`, a
`datetime`). If `start_at` is in the past, it is run right away:

```python
import datetime

import spade
from spade.agent import Agent
from spade.behaviour import TimeoutBehaviour


class AlarmAgent(Agent):
    class Alarm(TimeoutBehaviour):
        async def run(self):
            print(f"Ring! It is {datetime.datetime.now().time()}")

        async def on_end(self):
            await self.agent.stop()

    async def setup(self):
        print(f"AlarmAgent started at {datetime.datetime.now().time()}")
        start_at = datetime.datetime.now() + datetime.timedelta(seconds=5)
        self.add_behaviour(self.Alarm(start_at=start_at))


async def main():
    agent = AlarmAgent("alarm@localhost", "password")
    await agent.start()
    await spade.wait_until_finished(agent)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python timeout.py
AlarmAgent started at 18:12:09.620316
Ring! It is 18:12:14.625403
```

!!! tip "Time zones"
    `start_at` can be a naive `datetime` (local time, as `datetime.now()`) or a timezone-aware one (e.g.
    `datetime.now(timezone.utc) + timedelta(minutes=1)`), in both `PeriodicBehaviour` and `TimeoutBehaviour`.

## FSMBehaviour: finite-state machines

An `FSMBehaviour` is a behaviour made of **states** and **transitions**: each state is a behaviour that does its work
and then chooses the next state. It is the way to build complex behaviours, like the steps of a protocol.

- **States** are instances of `State` (a one-shot behaviour: override its `run()`, and also `on_start()` and
  `on_end()` if you need them). Register them with `fsm.add_state(name, state, initial=False)`: a name (a string) and
  the state. Exactly one state is the initial one (`initial=True`; if several states are registered as initial, the
  last one is).
- **Transitions** are the allowed changes of state: `fsm.add_transition(source, dest)`, with the names of the states.
- In its `run()`, a state chooses the next state with **`self.set_next_state(name)`**. After running a state, the FSM
  goes to that state, if the transition is registered.
- A state that does not set a next state is a **final** state: the FSM ends after it.
- `fsm.current_state` is the name of the current state.

!!! warning
    If a state sets a next state without a registered transition, the FSM ends with a `NotValidTransition` exception
    as exit code. If the next state is not a registered state, it ends with `NotValidState`, and so does an FSM without
    initial state.

All the states share the template of the `FSMBehaviour` (there is one template for the FSM), and so its mailbox: a
message received by the FSM can be read by any of its states.

This example has three states that go from one to the next in order. The first state sends a message to the agent
itself, which the third (and final) state receives:

```mermaid
stateDiagram-v2
    direction LR
    [*] --> STATE_ONE
    STATE_ONE --> STATE_TWO
    STATE_TWO --> STATE_THREE
    STATE_THREE --> [*]
```

```python
import spade
from spade.agent import Agent
from spade.behaviour import FSMBehaviour, State
from spade.message import Message

STATE_ONE = "STATE_ONE"
STATE_TWO = "STATE_TWO"
STATE_THREE = "STATE_THREE"


class ExampleFSMBehaviour(FSMBehaviour):
    async def on_start(self):
        print(f"FSM starting at initial state {self.current_state}")

    async def on_end(self):
        print(f"FSM finished at state {self.current_state}")
        await self.agent.stop()


class StateOne(State):
    async def run(self):
        print("I'm at state one (initial state)")
        msg = Message(to=str(self.agent.jid), body="msg_from_state_one_to_state_three")
        await self.send(msg)
        self.set_next_state(STATE_TWO)


class StateTwo(State):
    async def run(self):
        print("I'm at state two")
        self.set_next_state(STATE_THREE)


class StateThree(State):
    async def run(self):
        print("I'm at state three (final state)")
        msg = await self.receive(timeout=5)
        print(f"State Three received message {msg.body}")
        # no next state is set: this is a final state


class FSMAgent(Agent):
    async def setup(self):
        fsm = ExampleFSMBehaviour()
        fsm.add_state(name=STATE_ONE, state=StateOne(), initial=True)
        fsm.add_state(name=STATE_TWO, state=StateTwo())
        fsm.add_state(name=STATE_THREE, state=StateThree())
        fsm.add_transition(source=STATE_ONE, dest=STATE_TWO)
        fsm.add_transition(source=STATE_TWO, dest=STATE_THREE)
        self.add_behaviour(fsm)


async def main():
    agent = FSMAgent("fsmagent@localhost", "password")
    await agent.start()
    await spade.wait_until_finished(agent)
    print("Agent finished")


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python fsm.py
FSM starting at initial state STATE_ONE
I'm at state one (initial state)
I'm at state two
I'm at state three (final state)
State Three received message msg_from_state_one_to_state_three
FSM finished at state STATE_THREE
Agent finished
```

!!! tip
    `fsm.to_graphviz()` returns the FSM in the [Graphviz](https://graphviz.org) DOT language, and the
    [web interface](web.md) draws it in the page of the behaviour.

## Waiting for a behaviour

`await behaviour.join()` waits until a behaviour ends: from the main coroutine, or from another behaviour. Here one
behaviour waits for another:

```python
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour


class DummyAgent(Agent):
    class LongBehav(OneShotBehaviour):
        async def run(self):
            await asyncio.sleep(5)
            print("Long Behaviour has finished")

    class WaitingBehav(OneShotBehaviour):
        async def run(self):
            await self.agent.long_behav.join()  # wait for the other behaviour
            print("Waiting Behaviour has finished")

    async def setup(self):
        print("Agent starting...")
        self.long_behav = self.LongBehav()
        self.add_behaviour(self.long_behav)
        self.waiting_behav = self.WaitingBehav()
        self.add_behaviour(self.waiting_behav)


async def main():
    dummy = DummyAgent("dummy@localhost", "password")
    await dummy.start()

    await dummy.waiting_behav.join()
    print("Stopping agent.")
    await dummy.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python join.py
Agent starting...
Long Behaviour has finished
Waiting Behaviour has finished
Stopping agent.
```

!!! warning
    A behaviour must not `join()` itself: it would wait forever.
