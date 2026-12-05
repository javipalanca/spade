<p align="center">
  <img src="https://raw.githubusercontent.com/javipalanca/spade/master/docs/assets/images/spade_logo.png" alt="SPADE" width="420">
</p>

<p align="center">
  <b>Smart Python Agent Development Environment</b><br>
  A multi-agent systems platform written in Python and based on instant messaging (XMPP).
</p>

<p align="center">
  <a href="https://pypi.org/project/spade/"><img src="https://img.shields.io/pypi/v/spade.svg" alt="PyPI"></a>
  <a href="https://pypi.org/project/spade/"><img src="https://img.shields.io/pypi/pyversions/spade.svg" alt="Python versions"></a>
  <a href="https://opensource.org/licenses/MIT"><img src="https://img.shields.io/pypi/l/spade" alt="MIT License"></a>
  <a href="https://pepy.tech/project/spade"><img src="https://pepy.tech/badge/spade" alt="Downloads"></a>
  <a href="https://github.com/javipalanca/spade/actions/workflows/python-package.yml"><img src="https://github.com/javipalanca/spade/actions/workflows/python-package.yml/badge.svg" alt="Continuous Integration"></a>
  <a href="https://coveralls.io/github/javipalanca/spade?branch=master"><img src="https://coveralls.io/repos/github/javipalanca/spade/badge.svg?branch=master" alt="Coverage"></a>
  <a href="https://spadeagents.eu/docs/spade/"><img src="https://img.shields.io/badge/docs-spadeagents.eu-2f6bff" alt="Documentation"></a>
</p>

---

Develop agents that can chat both with other agents and with humans. SPADE agents connect to an XMPP server, run
their tasks as asynchronous **behaviours**, exchange **messages** (with FIPA-ACL metadata) and know in real time who
is available thanks to **presence notification**.

🌐 **Official website:** <https://spadeagents.eu>

📖 **Documentation:** [stable](https://spadeagents.eu/docs/spade/) · [develop](https://spadeagents.eu/docs/spade/develop/)

## Features

- **Multi-agent platform based on [XMPP](https://xmpp.org)**: agents are XMPP clients, and can talk to humans with any
  XMPP client.
- **Built-in XMPP server** ([PyJabber](https://github.com/javipalanca/PyJabber)): run your agents with
  `spade.run(main(), embedded_xmpp_server=True)` or `spade run`, with nothing else to install. Or use any XMPP server.
- **Agent model based on behaviours**: cyclic, one-shot, periodic, timeout and finite-state machines.
- **Messages and templates**: each behaviour receives the messages that match its template; FIPA metadata travels in
  XMPP Data Forms ([XEP-0004](https://xmpp.org/extensions/xep-0004.html)).
- **Presence notification**: the system knows the current state of the agents in real time.
- **Web interface** for every agent, which you can extend with your own pages.
- **Large file sharing** via HTTP ([XEP-0363](https://xmpp.org/extensions/xep-0363.html)).
- **Asyncio-based**, fully type-annotated, for Python 3.11+.
- **Extensible with plugins**: LLM agents, BDI, artifacts, norms, publish-subscribe...

## Installation

```bash
pip install spade
```

or, with [uv](https://docs.astral.sh/uv/):

```bash
uv add spade
```

## A first agent

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour


class HelloAgent(Agent):
    class SayHello(OneShotBehaviour):
        async def run(self):
            print(f"Hello World! I'm agent {self.agent.jid}")
            await self.agent.stop()

    async def setup(self):
        self.add_behaviour(self.SayHello())


async def main():
    agent = HelloAgent("hello@localhost", "password")
    await agent.start()
    await spade.wait_until_finished(agent)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python hello.py
Hello World! I'm agent hello@localhost
```

Continue with [Your first agent](https://spadeagents.eu/docs/spade/getting-started/first-agent/) in the documentation.

## Plugins

| Plugin | Description |
| --- | --- |
| [spade_llm](https://spadeagents.eu/docs/spade_llm/) | Agents powered by Large Language Models: tools, memory, guardrails, MCP. |
| [spade_bdi](https://github.com/javipalanca/spade_bdi) | BDI (Belief-Desire-Intention) agents programmed in AgentSpeak. |
| [spade_pubsub](https://github.com/javipalanca/spade_pubsub) | The XMPP Publish-Subscribe protocol for agents. |
| [spade_artifact](https://github.com/javipalanca/spade_artifact) | Artifacts: environment objects that agents observe and use. |
| [spade_norms](https://github.com/javipalanca/spade_norms) | Norms that regulate the behaviour of the agents. |
| [spade_bokeh](https://github.com/javipalanca/spade_bokeh) | Bokeh plots in the web interface of the agents. |

## Contributing

Contributions are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and our [Code of Conduct](CODE_OF_CONDUCT.md).
The changes of each release are in [HISTORY.md](HISTORY.md).

## License and credits

SPADE is free software under the [MIT license](LICENSE), developed at the
[VRAIN](https://vrain.upv.es) institute of the Universitat Politècnica de València. See [AUTHORS.md](AUTHORS.md).
