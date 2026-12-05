---
title: Home
hide:
  - navigation
description: SPADE, the Smart Python Agent Development Environment. A multi-agent systems platform written in Python and based on instant messaging (XMPP).
---

# SPADE { .hero-title }

<div class="hero-section" markdown>
<img src="assets/images/spade_logo.png" alt="SPADE" class="hero-logo">
<p class="hero-subtitle">
Smart Python Agent Development Environment: a multi-agent systems platform written in Python and based on instant
messaging (XMPP). Develop agents that chat with other agents and with humans.
</p>
<div class="hero-buttons">
<a href="getting-started/first-agent/" class="hero-button">🚀 Your first agent</a>
<a href="getting-started/installation/" class="hero-button">📦 Installation</a>
<a href="https://github.com/javipalanca/spade" class="hero-button" target="_blank">📂 GitHub</a>
</div>
</div>

## Key features

<div class="grid cards" markdown>

-   :material-chat-processing:{ .lg .middle } **Based on XMPP**

    ---

    Agents are XMPP clients: they authenticate, find each other and exchange messages through any XMPP server, and
    they can also chat with humans using an XMPP client.

-   :material-server-network:{ .lg .middle } **Built-in XMPP server**

    ---

    `spade run`, or `spade.run(main(), embedded_xmpp_server=True)`, starts an XMPP server
    ([PyJabber](https://github.com/javipalanca/PyJabber)): no server to install for your first agents.

-   :material-state-machine:{ .lg .middle } **Behaviour-based agents**

    ---

    Cyclic, one-shot, periodic, timeout and finite-state-machine behaviours, running concurrently in each agent on
    top of `asyncio`.

-   :material-email-fast:{ .lg .middle } **Messages and templates**

    ---

    Each behaviour receives the messages that match its template. FIPA-ACL fields (performative, ontology,
    conversation-id...) travel as message metadata.

-   :material-account-multiple-check:{ .lg .middle } **Presence notification**

    ---

    Agents keep a list of contacts and are notified in real time when a contact is available, away or offline.

-   :material-monitor-dashboard:{ .lg .middle } **Web interface**

    ---

    Every agent can serve a web page with its behaviours, messages and contacts, and your own pages and JSON
    endpoints.

-   :material-file-upload:{ .lg .middle } **File transfer**

    ---

    Agents share large files through HTTP ([XEP-0363](https://xmpp.org/extensions/xep-0363.html)), supported by the
    built-in server.

-   :material-puzzle:{ .lg .middle } **Extensible**

    ---

    Plugins add BDI agents, LLM agents, PubSub, artifacts, norms... and you can write your own.

</div>

## A first look

An agent with a behaviour that sends a message to itself and prints it. Save it as `hello.py` and run
`python hello.py`: it starts its own XMPP server, so there is nothing else to install or configure.

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.message import Message


class HelloAgent(Agent):
    class HelloBehaviour(OneShotBehaviour):
        async def run(self):
            await self.send(Message(to=str(self.agent.jid), body="Hello World!"))
            msg = await self.receive(timeout=10)
            print(f"{self.agent.name} received: {msg.body}")
            await self.agent.stop()

    async def setup(self):
        self.add_behaviour(self.HelloBehaviour())


async def main():
    agent = HelloAgent("hello@localhost", "password")
    await agent.start()
    await spade.wait_until_finished(agent)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python hello.py
hello received: Hello World!
```

Continue with [Your first agent](getting-started/first-agent.md) for a step-by-step introduction.

## Plugins

SPADE has a small core, and plugins add new kinds of agents and features (see
[Extending SPADE with plugins](guides/extending.md) to write your own):

| Plugin | What it adds |
| --- | --- |
| [spade_llm](https://spadeagents.eu/docs/spade_llm/) | Agents powered by Large Language Models (OpenAI, Ollama, LM Studio...): tools, memory, guardrails, MCP. |
| [spade_bdi](https://github.com/javipalanca/spade_bdi) | BDI (Belief-Desire-Intention) agents programmed in AgentSpeak. |
| [spade_pubsub](https://github.com/javipalanca/spade_pubsub) | The XMPP Publish-Subscribe protocol for agents. |
| [spade_artifact](https://github.com/javipalanca/spade_artifact) | Artifacts: environment objects that agents observe and use. |
| [spade_norms](https://github.com/javipalanca/spade_norms) | Norms that regulate the behaviour of the agents. |
| [spade_bokeh](https://github.com/javipalanca/spade_bokeh) | Bokeh plots in the web interface of the agents. |

## How this documentation is organized

<div class="grid cards" markdown>

-   **[Getting Started](getting-started/installation.md)**

    Install SPADE, learn the agent model, choose an XMPP server and build your first agent step by step.

-   **[Guides](guides/behaviours.md)**

    Behaviours, messages and templates, FIPA-ACL, presence, the web interface, file transfer and plugins.

-   **[API Reference](reference/index.md)**

    The classes and functions of SPADE, generated from the source code.

-   **[Examples](examples.md)**

    Complete programs, ready to run, in the `examples` folder of the repository.

</div>

## License and credits

SPADE is free software ([MIT license](https://github.com/javipalanca/spade/blob/master/LICENSE)), developed at the
[Valencian Research Institute for Artificial Intelligence (VRAIN)](https://vrain.upv.es) of the Universitat Politècnica
de València. See the [credits](about/authors.md) and the [official website](https://spadeagents.eu).
