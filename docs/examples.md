# Examples

The [`examples/`](https://github.com/javipalanca/spade/tree/master/examples) folder of the repository has complete
programs that show the main features of SPADE. Each of them is explained in a page of this documentation.

## Running the examples

Get the examples with the source code of SPADE (or download them from GitHub), and run them with Python:

```console
$ git clone https://github.com/javipalanca/spade.git
$ cd spade/examples
$ python dummyagent.py
JID> dummy@localhost
Password:
```

Most examples run the [embedded XMPP server](getting-started/xmpp-server.md#embedded-server), so you don't need
anything else. They ask for the JID and the password of their agents: use JIDs with the `localhost` domain (e.g.
`agent1@localhost`, `agent2@localhost`) and any password, as the agents are registered automatically.

!!! note
    The examples that use the embedded server need the ports 5222 and 5269 free: stop `spade run` or any other XMPP
    server of your machine before running them.

## The examples

### Agents and behaviours

| Example | What it shows | Guide |
| --- | --- | --- |
| [`dummyagent.py`](https://github.com/javipalanca/spade/blob/master/examples/dummyagent.py) | The simplest agent: it says hello when it starts. | [Your first agent](getting-started/first-agent.md#step-1-an-agent-that-says-hello) |
| [`dummybehavior.py`](https://github.com/javipalanca/spade/blob/master/examples/dummybehavior.py) | An agent with a cyclic behaviour. | [Your first agent](getting-started/first-agent.md#step-2-an-agent-with-a-behaviour) |
| [`counter_behav.py`](https://github.com/javipalanca/spade/blob/master/examples/counter_behav.py) | A cyclic behaviour that counts, with `on_start()` and `on_end()`. | [Behaviours](guides/behaviours.md) |
| [`kill_behavior.py`](https://github.com/javipalanca/spade/blob/master/examples/kill_behavior.py) | A behaviour that kills itself with an exit code. | [Your first agent](getting-started/first-agent.md#step-3-finishing-a-behaviour) |
| [`join.py`](https://github.com/javipalanca/spade/blob/master/examples/join.py) | Waiting until a behaviour ends with `join()`. | [Behaviours](guides/behaviours.md) |
| [`periodic_example.py`](https://github.com/javipalanca/spade/blob/master/examples/periodic_example.py) | A periodic behaviour that sends a message every few seconds. | [Behaviours](guides/behaviours.md#periodicbehaviour) |
| [`timeout_example.py`](https://github.com/javipalanca/spade/blob/master/examples/timeout_example.py) | A timeout behaviour that runs once, at a given time. | [Behaviours](guides/behaviours.md#timeoutbehaviour) |
| [`fsm_example.py`](https://github.com/javipalanca/spade/blob/master/examples/fsm_example.py) | A finite-state machine behaviour with three states. | [Behaviours](guides/behaviours.md#fsmbehaviour-finite-state-machines) |
| [`agent_inside_agent.py`](https://github.com/javipalanca/spade/blob/master/examples/agent_inside_agent.py) | A behaviour that creates and starts another agent. | [Your first agent](getting-started/first-agent.md#creating-an-agent-from-another-agent) |

### Messages

| Example | What it shows | Guide |
| --- | --- | --- |
| [`send_and_recv.py`](https://github.com/javipalanca/spade/blob/master/examples/send_and_recv.py) | Two agents: one sends an `inform` message, and the other receives it with a template. | [Messages and templates](guides/messages.md#sending-and-receiving) |
| [`fipa_request.py`](https://github.com/javipalanca/spade/blob/master/examples/fipa_request.py) | A FIPA-ACL `request`/`agree`/`inform` conversation built with `FipaMessage`. It needs no input. | [FIPA-ACL messages](guides/fipa.md) |
| [`performance.py`](https://github.com/javipalanca/spade/blob/master/examples/performance.py) | Measures the time to send many messages between two agents. | [Messages and templates](guides/messages.md) |

### Presence

| Example | What it shows | Guide |
| --- | --- | --- |
| [`presence_subscribe_friends.py`](https://github.com/javipalanca/spade/blob/master/examples/presence_subscribe_friends.py) | Two agents that subscribe to each other's presence and receive its notifications. | [Presence notification](guides/presence.md) |
| [`sub_both.py`](https://github.com/javipalanca/spade/blob/master/examples/sub_both.py) | An agent that subscribes to the presence of another and approves its subscription requests. | [Presence notification](guides/presence.md#subscriptions) |
| [`humanintheloop.py`](https://github.com/javipalanca/spade/blob/master/examples/humanintheloop.py) | An agent that chats with a human: it subscribes to the human's presence and echoes their messages. Use an XMPP client (e.g. [Gajim](https://gajim.org) or [Conversations](https://conversations.im)) for the human. | [Presence notification](guides/presence.md) |

### Barriers

| Example | What it shows | Guide |
| --- | --- | --- |
| [`barriers.py`](https://github.com/javipalanca/spade/blob/master/examples/barriers.py) | Every kind of barrier at work in two processes: agents that start together (a tree across both), workers that wait for each other step after step, a referee that seats each 4 players at a table (by number), and a chair whose meeting agents join and leave (an open group), with timeouts and aborts. Open the Barriers tab at <http://localhost:9000/> and <http://localhost:9001/>. It runs its own XMPP server. | [Barriers](guides/barrier.md) |

### Web interface

| Example | What it shows | Guide |
| --- | --- | --- |
| [`web_app/station.py`](https://github.com/javipalanca/spade/tree/master/examples/web_app) | A weather station that serves its own web application at `/`: a live page with a chart, a JSON API, a form and its static files, next to the pages of the agent at `/spade`. It runs its own XMPP server. | [Your own web application](guides/web-app.md) |
| [`web_dashboard.py`](https://github.com/javipalanca/spade/blob/master/examples/web_dashboard.py) | A buyer and two sellers that negotiate (an FSM, presence, unmatched messages), to explore the pages of the agent. It runs its own XMPP server. | [Web interface](guides/web.md) |
| [`web_interface.py`](https://github.com/javipalanca/spade/blob/master/examples/web_interface.py) | An agent with its web interface, fake contacts and messages, and a page of its own (`/hello`, with the template `hello.html`). | [Web interface](guides/web.md) |

`web_interface.py` does not run the embedded server: start one with `spade run` in another terminal, and then run the
example (from the `examples/` folder, where its template is). Its options are `--jid`, `--pwd` and `--port` (the port
of the web interface, 10000 by default):

```console
$ python web_interface.py --jid webagent@localhost --pwd secret
Agent web at localhost:10000
```

Then open <http://localhost:10000/spade> in your browser.
