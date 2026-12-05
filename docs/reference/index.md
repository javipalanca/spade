# API Reference

The reference of the public API of SPADE, generated from its docstrings. The guides explain how to use it.

| Module | What it has |
| --- | --- |
| [`spade`](spade.md) | `spade.run()`, `start_agents()` and `wait_until_finished()`: run your agents. |
| [`spade.agent`](agent.md) | `Agent`: the base class of every agent. |
| [`spade.behaviour`](behaviour.md) | `Behaviour` and its kinds: cyclic, one-shot, periodic, timeout and FSM behaviours. |
| [`spade.message`](message.md) | `Message`: the messages that agents send and receive. |
| [`spade.template`](template.md) | `Template`: the patterns that select the messages of a behaviour. |
| [`spade.fipa_message`](fipa_message.md) | `FIPAMessageBuilder` and `FIPAMessageParser`: FIPA-ACL messages. |
| [`spade.presence`](presence.md) | `PresenceManager` and `Contact`: presence and contacts of an agent. |
| [`spade.web`](web.md) | `WebApp`, `AgentDashboard` and `TemplateRenderer`: the web interface. |
| [`spade.container`](container.md) | `Container`: delivers the messages between agents of the same process. |
| [`spade.trace`](trace.md) | `TraceStore`: the history of the messages of an agent. |
