# Your first agent

This tutorial builds a SPADE agent step by step: an agent that says hello, then one with a behaviour, how to finish
behaviours and agents, and finally two agents that talk to each other. Every example is a complete program: copy it
to a file and run it with `python file.py` (or `uv run python file.py`). They use the
[embedded XMPP server](xmpp-server.md#embedded-server), so you don't need anything else.

## Step 1: an agent that says hello

A SPADE agent is a class that inherits from `spade.agent.Agent`. Create a file called `dummyagent.py`:

```python
import spade
from spade.agent import Agent


class DummyAgent(Agent):
    async def setup(self):
        print(f"Hello World! I'm agent {self.jid}")


async def main():
    dummy = DummyAgent("dummy@localhost", "password")
    await dummy.start()
    await dummy.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python dummyagent.py
Hello World! I'm agent dummy@localhost
```

That's it: our first SPADE agent. Let's see its parts:

1. **`setup()`** is a coroutine of the agent that is run when the agent starts, once it is connected. It is the
   place to prepare the agent: initialize its data and add its behaviours.
2. **`DummyAgent("dummy@localhost", "password")`** creates the agent with its [JID](agent-model.md) and password.
3. **`await dummy.start()`** connects the agent to the XMPP server (registering it the first time) and runs its
   `setup()`. **`await dummy.stop()`** stops it.
4. **`spade.run(main(), embedded_xmpp_server=True)`** runs the coroutine `main()` with an XMPP server running.

!!! note "SPADE is asynchronous"
    A SPADE agent is asynchronous: its code runs in an [asyncio](https://docs.python.org/3/library/asyncio.html) event
    loop, which is why `setup()` and `main()` are coroutines (`async def`) and you `await` them. `spade.run()` creates
    the event loop, runs `main()` in it, and stops the agents that are still running at the end.

## Step 2: an agent with a behaviour

An agent does its work in its **behaviours**. Let's add a behaviour that counts, one number per second. A
`CyclicBehaviour` runs its `run()` method again and again:

```python
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour


class DummyAgent(Agent):
    class CounterBehaviour(CyclicBehaviour):
        async def on_start(self):
            print("Starting behaviour...")
            self.counter = 0

        async def run(self):
            print(f"Counter: {self.counter}")
            self.counter += 1
            await asyncio.sleep(1)

    async def setup(self):
        print("Agent starting...")
        self.add_behaviour(self.CounterBehaviour())


async def main():
    dummy = DummyAgent("dummy@localhost", "password")
    await dummy.start()
    print("DummyAgent started. Press ctrl+C to stop it.")
    await spade.wait_until_finished(dummy)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python dummyagent.py
Agent starting...
DummyAgent started. Press ctrl+C to stop it.
Starting behaviour...
Counter: 0
Counter: 1
Counter: 2
Counter: 3
...
```

What is new:

- **The behaviour** is a class that inherits from `CyclicBehaviour` and overrides its methods:
    - **`on_start()`** is run once, before the first iteration: here it initializes the counter.
    - **`run()`** is the body of the loop, run on each iteration: it prints the counter, increments it and sleeps one
      second. This is where the work of a behaviour is done.
    - **`on_end()`** (not used here) is run once, when the behaviour ends.
- **`self.add_behaviour(...)`** in `setup()` adds the behaviour to the agent, which starts running it. A behaviour can
  also be added later, while the agent runs. The second, optional, argument of `add_behaviour()` is a
  [template](../guides/messages.md#templates) that selects the messages that the behaviour receives.
- **`await spade.wait_until_finished(dummy)`** waits until the agent is stopped. As the counter never ends, the
  program runs until you press ctrl+C, which stops the agent.

!!! warning "`run()` is a coroutine"
    `run()` is `async`: use `await asyncio.sleep(1)`, never `time.sleep(1)`, which would block the whole program (the
    other behaviours and agents too). See [Asynchronous agents](agent-model.md#asynchronous-agents).

Besides `CyclicBehaviour`, SPADE has one-shot, periodic, timeout and finite-state-machine behaviours: they are
explained in [Behaviours](../guides/behaviours.md).

## Step 3: finishing a behaviour

A behaviour ends when it is **killed** with `self.kill()`. Its optional `exit_code` (of any type: a number, a string,
a dict, an exception...) can be read later, e.g. by the agent. Let's count to 3:

```python
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour


class DummyAgent(Agent):
    class CounterBehaviour(CyclicBehaviour):
        async def on_start(self):
            self.counter = 0

        async def run(self):
            print(f"Counter: {self.counter}")
            self.counter += 1
            if self.counter > 3:
                self.kill(exit_code=10)
                return
            await asyncio.sleep(1)

        async def on_end(self):
            print(f"Behaviour finished with exit code {self.exit_code}.")

    async def setup(self):
        self.counter_behaviour = self.CounterBehaviour()
        self.add_behaviour(self.counter_behaviour)


async def main():
    dummy = DummyAgent("dummy@localhost", "password")
    await dummy.start()
    await dummy.counter_behaviour.join()  # wait until the behaviour ends
    print(f"Exit code: {dummy.counter_behaviour.exit_code}")
    await dummy.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python killbehaviour.py
Counter: 0
Counter: 1
Counter: 2
Counter: 3
Behaviour finished with exit code 10.
Exit code: 10
```

- **`self.kill(exit_code=10)`** marks the behaviour to end: it is not run again, and its `on_end()` is run.
- **`await behaviour.join()`** waits until a behaviour ends (`join(timeout=5)` waits at most 5 seconds).
- **`behaviour.exit_code`** is the exit code, and `behaviour.is_killed()` tells whether it was killed.

!!! note "`kill()` does not interrupt `run()`"
    `kill()` does not stop the code that is running in `run()`: it is not run again, but the current iteration goes on
    until it ends, which is why the example `return`s just after `kill()`. A wait in `receive()` is interrupted,
    though (see [Behaviours](../guides/behaviours.md#finishing-a-behaviour)).

!!! tip "Exceptions"
    If an exception is raised in `on_start()`, `run()` or `on_end()`, the behaviour is killed, the exception is logged
    with its traceback, and it is stored as its `exit_code`.

## Step 4: stopping the agent

A SPADE program runs until its main coroutine ends: then `spade.run()` stops the agents that are still running. An
agent is stopped by:

- **`await agent.stop()`**, from the main coroutine or from one of its behaviours (`await self.agent.stop()`). It kills
  the behaviours of the agent, waits for them to end (5 seconds at most, `stop(timeout=5.0)`) and disconnects the
  agent from the server.
- **ctrl+C**, which stops all the agents.

`await spade.wait_until_finished(agent)` waits until an agent is stopped (or a list of agents, until all of them are).

An agent can also be used as an asynchronous context manager: `async with` starts it and stops it at the end of the
block, even if an exception is raised:

```python
async def main():
    async with DummyAgent("dummy@localhost", "password") as dummy:
        await asyncio.sleep(5)  # the agent runs for 5 seconds
    # here the agent is stopped
```

## Step 5: two agents that talk

Agents communicate by sending **messages**. A behaviour sends one with `await self.send(msg)` and waits for one with
`await self.receive(timeout=...)`. Here a sender agent sends a greeting to a receiver agent:

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.message import Message


class SenderAgent(Agent):
    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            msg = Message(to="receiver@localhost", body="Hello, receiver!")
            await self.send(msg)
            print("Message sent!")

    async def setup(self):
        self.add_behaviour(self.SendBehaviour())


class ReceiverAgent(Agent):
    class ReceiveBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)  # wait 10 seconds at most
            if msg:
                print(f"{msg.sender} says: {msg.body}")
            else:
                print("No message after 10 seconds")
            await self.agent.stop()

    async def setup(self):
        self.add_behaviour(self.ReceiveBehaviour())


async def main():
    receiver = ReceiverAgent("receiver@localhost", "password")
    await receiver.start()
    sender = SenderAgent("sender@localhost", "password")
    await sender.start()

    await spade.wait_until_finished(receiver)
    await sender.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python talk.py
Message sent!
sender@localhost says: Hello, receiver!
```

A `OneShotBehaviour` runs its `run()` once and ends. The receiver is started first, so that it is ready when the
message arrives. [Messages and templates](../guides/messages.md) explains messages in depth: their fields, how each
behaviour selects the messages it receives, and the different ways of waiting for them.

## More things you can do

### Sharing data between behaviours

The behaviours of an agent can share data through the agent: as attributes of the agent (`self.agent.counter`), or
with its knowledge base, `set()` and `get()`, which the behaviours use as `self.set()` and `self.get()`:

```python
agent.set("receiver_jid", "receiver@localhost")  # e.g. before starting the agent

class SendBehaviour(OneShotBehaviour):
    async def run(self):
        msg = Message(to=self.get("receiver_jid"), body="Hello!")
        await self.send(msg)
```

### Starting several agents

`await spade.start_agents([agent1, agent2, agent3])` starts several agents concurrently, which is faster than starting
them one by one when there are many of them. With `barrier=True` they begin together: their behaviours wait until all
of them have started, so none sends a message to an agent that does not exist yet (see
[starting agents together](../guides/barrier.md)).

### Creating an agent from another agent

A behaviour can create and start new agents. As everything happens in the same event loop, just `await` its
`start()`:

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour


class AgentExample(Agent):
    async def setup(self):
        print(f"{self.jid} created.")


class CreateBehaviour(OneShotBehaviour):
    async def run(self):
        agent2 = AgentExample("agent2_example@localhost", "password")
        await agent2.start()


async def main():
    agent1 = AgentExample("agent1_example@localhost", "password")
    behaviour = CreateBehaviour()
    agent1.add_behaviour(behaviour)
    await agent1.start()

    await behaviour.join()  # wait until the behaviour is finished


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

## Next steps

- [Behaviours](../guides/behaviours.md): all the kinds of behaviours, and their life cycle.
- [Messages and templates](../guides/messages.md): communication between agents.
- [Web interface](../guides/web.md): see what your agents are doing in your browser.
- [Examples](../examples.md): complete programs.
