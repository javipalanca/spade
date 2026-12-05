# Extending SPADE with plugins

SPADE is designed as a light platform that provides the core features that a multi-agent system needs: agents,
behaviours, messages, presence and a web interface. Other features are developed as **plugins** that you add to your
application when you need them, without disturbing the development of the core. For example, BDI agents
([spade_bdi](https://github.com/javipalanca/spade_bdi)) and LLM agents
([spade_llm](https://spadeagents.eu/docs/spade_llm/)) are plugins: see the [list of plugins](../index.md#plugins).

There are three ways to extend SPADE, which a plugin can combine (and we are open to suggestions):

| Kind | What it is | Example |
| --- | --- | --- |
| [New behaviours](#new-behaviours) | A new kind of behaviour, with its own control flow. | A BDI reasoning cycle. |
| [Mixins](#mixins) | A class that adds features to existing agents or behaviours. | Sending messages through another channel. |
| [Libraries](#libraries) | Code that your behaviours use. | Parsing a content language. |

!!! info "Official plugins"
    A plugin can be listed as an official SPADE plugin if:

    1. It is open source and published in [PyPI](https://pypi.org).
    2. Its package is called `spade-*` (e.g. `spade-bdi`, `spade-owl`) and it is imported as `import spade_*`.
    3. It is tested.
    4. It follows [PEP 8](https://peps.python.org/pep-0008/).

## New behaviours

A new kind of behaviour is a class that inherits from `spade.behaviour.Behaviour`, the base class of every behaviour,
or from one of the other behaviours (`CyclicBehaviour`, `PeriodicBehaviour`...), and changes its control flow. The
methods that control the flow of a behaviour are:

- **`_run()`**: one iteration of the behaviour. By default it just calls `run()`; e.g. a `PeriodicBehaviour` waits
  until its next activation and then calls `run()`.
- **`_done()`**: whether the behaviour has finished its work (`False` by default: it runs until it is killed; a
  `OneShotBehaviour` returns `True` after one iteration).

Do **not** override the methods that are reserved for the users of your behaviour: `on_start()`, `run()` and
`on_end()`.

For example, a behaviour that runs its `run()` a given number of times:

```python
class RepeatBehaviour(CyclicBehaviour):
    """A behaviour that runs its run() a given number of times."""

    def __init__(self, times: int):
        super().__init__()
        self.times = times
        self.iteration = 0

    async def _run(self):
        await self.run()
        self.iteration += 1

    def _done(self):
        return self.iteration >= self.times
```

The users of the plugin write their behaviours as with any other kind of behaviour:

```python
class SayHello(RepeatBehaviour):
    async def run(self):
        print(f"Hello #{self.iteration + 1}")

agent.add_behaviour(SayHello(times=3))
```

## Mixins

Sometimes you don't want a new behaviour, but to add new features to the existing behaviours or agents. This can be
done by means of **mixins**: classes that a behaviour or an agent inherits from, in addition to its original parent
class, using the multiple inheritance of Python.

For example, a plugin `spade-p2p` could provide a mixin that lets behaviours send messages peer to peer, changing their
`send()` method:

```python
class P2PMixin:
    async def send(self, msg, p2p=False):
        if p2p:
            await self.send_p2p(msg)
        else:
            await super().send(msg)  # the send() of the behaviour

    async def send_p2p(self, msg):
        ...
```

A behaviour of an application uses it by inheriting from the mixin and from its kind of behaviour:

```python
from spade_p2p import P2PMixin

class MyBehaviour(P2PMixin, CyclicBehaviour):
    async def run(self):
        ...
        await self.send(my_message, p2p=True)
```

!!! warning "The order of the classes matters"
    The mixins go first and the base class of SPADE (the behaviour, or `Agent`) **always** last, so that the methods
    of the mixins are found first in the method resolution order. A mixin calls the method that it overrides with
    `super()`, so that the other mixins and the base class run too.

### Hooks for agent mixins

A mixin for agents can run code when the agent starts, by overriding two hook coroutines of `Agent`:

- **`_hook_plugin_before_connection()`**: run before the agent connects to the XMPP server.
- **`_hook_plugin_after_connection()`**: run after the agent connects, and before its `setup()`.

To support several mixins in the same agent, a hook **must** always call the hook of its parent class with `super()`.
This complete example uses both a new behaviour and an agent mixin:

```python
import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour


class RepeatBehaviour(CyclicBehaviour):
    """A behaviour that runs its run() a given number of times."""

    def __init__(self, times: int):
        super().__init__()
        self.times = times
        self.iteration = 0

    async def _run(self):
        await self.run()
        self.iteration += 1

    def _done(self):
        return self.iteration >= self.times


class LoggingMixin:
    """A plugin for agents: it logs when the agent connects."""

    async def _hook_plugin_before_connection(self, *args, **kwargs):
        await super()._hook_plugin_before_connection(*args, **kwargs)
        print(f"{self.jid} is connecting...")

    async def _hook_plugin_after_connection(self, *args, **kwargs):
        await super()._hook_plugin_after_connection(*args, **kwargs)
        print(f"{self.jid} is connected")


class MyAgent(LoggingMixin, Agent):  # the mixins first, Agent the last one
    class SayHello(RepeatBehaviour):
        async def run(self):
            print(f"Hello #{self.iteration + 1}")

        async def on_end(self):
            await self.agent.stop()

    async def setup(self):
        self.add_behaviour(self.SayHello(times=3))


async def main():
    agent = MyAgent("myagent@localhost", "password")
    await agent.start()
    await spade.wait_until_finished(agent)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python plugin.py
myagent@localhost is connecting...
myagent@localhost is connected
Hello #1
Hello #2
Hello #3
```

## Libraries

Finally, the easiest way to add new features to your agents is by means of **libraries**: modules that your behaviours
use, with no changes to SPADE. If you want your agents to support, for example, the OWL content language, make a
library that parses and writes it:

```python
import math

from spade_owl import dump as owl_dump
from spade_owl import parse as owl_parse


class MyBehaviour(CyclicBehaviour):
    async def run(self):
        msg = await self.receive(timeout=math.inf)  # wait for the next message
        owl_content = owl_parse(msg.body)
        ...  # do what you want with the OWL content

        reply = msg.make_reply()
        reply.body = owl_dump(...)  # your OWL reply
        await self.send(reply)
```

## Publishing your plugin

To make your plugin easy to find and use:

- Publish it in PyPI as `spade-yourplugin`, depending on the versions of SPADE that it supports (e.g.
  `spade>=4.2,<5`).
- Document how to install and use it, with examples.
- Tell us about it in a [GitHub issue](https://github.com/javipalanca/spade/issues), so that it can be listed in this
  documentation.
