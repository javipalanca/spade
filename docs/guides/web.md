# Web interface

Every SPADE agent can serve a web interface. It has two parts:

- **The pages of the agent**, under `/spade`: they show its behaviours, its messages and its contacts, and let you
  stop the agent, kill a behaviour or send a message to a contact. They are ready to use: just start the web server.
- **Your own pages**: the agent can serve the pages (and JSON endpoints) of your application, with the data of the
  agent, as a small web application.

## Starting the web interface

Start the web server of an agent with `agent.web.start()`, after or during the start of the agent (e.g. in its
`setup()`):

```python
agent = MyAgent("myagent@localhost", "password")
await agent.start()
agent.web.start(hostname="127.0.0.1", port=10000)
```

Then open <http://127.0.0.1:10000/spade> in your browser. The web server is stopped with the agent, or on its own with
`await agent.web.stop()`.

| Argument of `start()` | Default | Meaning |
| --- | --- | --- |
| `hostname` | `"localhost"` | The address to listen on: `localhost` (only this computer), a public IP, or `0.0.0.0` (every interface). |
| `port` | A free port | The port to listen on. `agent.web.port` is the port used. |
| `templates_path` | `None` | A directory with your [templates](#templates). |
| `token` | `SPADE_WEB_TOKEN` or none | The [access token](#access-token) of the pages of the agent, under `/spade` (`True`: a random one). |
| `log_level` | Every record `logging` lets through | The lowest level of the [logs](#logs-of-the-agent) shown. |
| `trace_url` | `SPADE_TRACE_URL` or none | The address of a trace in Jaeger, Tempo, Langfuse... with `{trace_id}` (see [OpenTelemetry](opentelemetry.md)). |

!!! caution "One port per agent"
    Each agent has its own web server: if you run several agents with the web interface, each one **must** have a
    different port (or let SPADE choose a free one for each agent).

## The pages of the agent

The pages of the agent are updated live: they receive the [events](#events-of-the-agent) of the agent as they happen,
without reloading. They work offline (they load nothing from the Internet), have a light and a dark theme (the button
at the top right) and adapt to small screens.

The **dashboard** (`/spade`) shows the identity and presence of the agent, counters of messages and behaviours with
their recent activity, the behaviours, the contacts, the live activity of the agent and its last messages:

![SPADE dashboard](../assets/images/spade_index.png)

Click the **kill** button of a behaviour to stop it, or its name to see its page:

![SPADE behaviour page](../assets/images/spade_behaviour.png)

The **behaviour page** shows its kind and status, its mailbox, the template with which it was registered (in a readable
form, e.g. `performative=inform AND sender=seller@server`), when it started and ended, its exit code, the messages that
it has sent and received, and its lifecycle. A finite-state machine shows a diagram of its states and transitions, with
the current state and the transitions it has taken; the messages sent from a state show that state.

The **messages page** (`/spade/messages/`) is the trace of the messages of the agent, sent and received, with the
behaviours that received each one, or a warning if no behaviour matched it. Filter them by contact, thread, behaviour,
performative or text, pause the live view, or export them. Click a message to see all its details and its
conversation:

![SPADE message detail](../assets/images/spade_msg.png){ width="50%" }

The **Conversations** tab groups the messages by thread (or by contact) and draws each conversation as a sequence
diagram:

![SPADE conversations](../assets/images/spade_conversations.png)

The **contact page** (click a contact) shows its presence and resources, its subscription (subscribe, unsubscribe,
approve or reject its requests), the chat with it, where you can send it a message, and its presence history:

![SPADE contact page](../assets/images/spade_friend.png)

The **presence page** (`/spade/presence/`) manages the presence of the agent: change its availability, show and status,
accept or reject the subscription requests, add contacts and follow the presence changes of the roster:

![SPADE presence page](../assets/images/spade_presence.png)

| Page | Path |
| --- | --- |
| Dashboard | `/spade` |
| Messages and conversations | `/spade/messages/` |
| Presence and contacts | `/spade/presence/` |
| Logs | `/spade/logs/` |
| A behaviour | `/spade/behaviours/<id>/` (the old `/spade/behaviour/<kind>/<name>/` redirects to it) |
| A contact | `/spade/agent/<jid>/` |

!!! note "Actions are POST requests"
    The actions that change the agent (stopping it, killing a behaviour, sending a message, changing the presence...)
    are `POST` requests with a JSON body, sent by the interface: a link, a crawler or a page of another site cannot run
    them. Without a [token](#access-token), anyone who reaches its port can use it, so keep the default
    `hostname="localhost"` or use a token.

## Logs of the agent

The **logs page** (`/spade/logs/`) shows, live, what the agent writes with
[`logging`](https://docs.python.org/3/library/logging.html): its own loggers, the ones of SPADE and the ones of the
libraries it uses. Filter them by level, logger, behaviour or text, pause them, export them, and click one to see where
it was written and its traceback:

![Logs of an agent](../assets/images/spade_logs.png)

```python
logger = logging.getLogger("market")


class Sell(CyclicBehaviour):
    async def run(self):
        msg = await self.receive(timeout=10)
        if msg:
            logger.info("Proposal for %s", msg.sender)  # shown in the page of the agent
```

A record belongs to an agent if it is written while one of its behaviours runs (the page shows which one), or from a
task of the agent: its XMPP client, its web server or `agent.submit()`. The records of no agent (e.g. of the main
coroutine) are shown in the [view of the whole process](#the-view-of-the-whole-process). The warnings and errors also
appear in the live activity of the dashboard.

The pages show the records that `logging` lets through, without changing what your handlers print:

- If your program does not configure `logging` (no handlers: only warnings are printed), SPADE lowers the root logger to
  `INFO`, which prints nothing new, so the pages show the `INFO` records too.
- If it does (e.g. `logging.basicConfig(level=logging.WARNING)`), its levels are kept: lower the level of a logger to
  see more of it, e.g. `logging.getLogger("market").setLevel(logging.DEBUG)`.
- `agent.web.start(log_level="WARNING")` shows only the records of that level and above.

Each record is a `log` event of the agent (see [events](#events-of-the-agent)), also available in the
[JSON API](#json-api) (`GET /spade/api/logs?level=WARNING`).

## Access token

With a token, every request under `/spade` needs it: the pages of the agent, its API and the pages of the extensions.
The [pages of your application](#your-own-pages) (your routes outside `/spade`) stay public.

```python
agent.web.start(port=10000, token="my-secret")  # or the variable SPADE_WEB_TOKEN
agent.web.start(port=10000, token=True)         # a random token, printed with the address
```

The browser asks for the token once and keeps it in a cookie (`HttpOnly`, `SameSite=Strict`) for that server. The
address printed with a random token, `http://localhost:10000/spade/?token=...`, signs in directly. Other programs send
the header `Authorization: Bearer <token>`:

```bash
curl -H "Authorization: Bearer my-secret" http://localhost:10000/spade/api/agent
```

A controller of your application that needs the token too checks it with `agent.web.auth.allowed(request)`, which
accepts the header and the cookie of the login page (see
[Security](web-app.md#security) in the guide of your own web application).

In the [view of the whole process](#the-view-of-the-whole-process), the token protects every page.

A web interface that listens beyond this computer (e.g. `hostname="0.0.0.0"`) without a token logs a warning. The
token travels in clear over HTTP: on an untrusted network, put the web interface behind an HTTPS proxy.

## The view of the whole process

Each agent has its own web interface. The **view of the whole process** is one more web server, for every agent of the
process together:

```python
spade.run(main(), web=9000)  # or web={"port": 9000, "token": True, "hostname": "localhost"}
```

Open <http://localhost:9000/>. It shows:

- **Overview**: every agent of the process, with its presence, behaviours, messages, plugins (e.g. BDI, LLM) and a link
  to its own web interface, if it started one, and a **graph of who talks to whom**, live: the width of an arrow grows
  with its messages and the recent ones glow. The agents of other processes that talk to these appear with a dashed
  border. Click an agent to see its behaviours and contacts, or to stop it.
- **Timeline**: the events of every agent, together, with filters by agent and kind.
- **Conversations**: the messages between the agents grouped by thread, as sequence diagrams with every agent that
  took part (e.g. a whole contract net).
- **Logs**: the [logs](#logs-of-the-agent) of every agent and of the process, with a filter by agent.
- **Barriers**: with agents started at a [barrier](barrier.md), who has arrived, who is still missing and **who
  waits for whom**, until they are released (or the timeout expires). The tab appears when there is a barrier.
- **XMPP server**: with the embedded server (`embedded_xmpp_server=True`), the clients connected to it, from this
  process or others.

![SPADE system view](../assets/images/spade_system.png)

It works with the agents of the process whether they start a web interface or not. `spade run --web` serves the page
of the XMPP server, with its clients, next to the server:

```bash
spade run --web            # http://localhost:10000/
spade run --web 9000 --web-token random
```

In a program that does not use `spade.run()`, start it yourself:

```python
from spade.web.system import SystemWeb

system = SystemWeb()
await system.start(port=9000)
...
await system.stop()
```

Its JSON API is under `/api/`: `GET /api/system` (the agents and the server), `GET /api/events` and
`GET /api/events/stream` (the events of every agent, each with its `agent`), `GET /api/events/export`,
`GET /api/graph` (who talks to whom), `GET /api/agents/<jid>` and `POST /api/agents/<jid>/stop`.

## Events of the agent

Everything the agent does is published in its **event bus**, `agent.events`: the messages it sends and receives
(and the ones no behaviour matched), the behaviours that are added, start, end and are removed, the states and
transitions of finite-state machines, the presence of the agent and its contacts, and its logs (`log`). The web pages are built on it,
and your code can use it too:

```python
# The last events (newest last), optionally of some kinds
for event in agent.events.list(kinds=["message", "behaviour.ended"]):
    print(event.id, event.kind, event.data)

# Wait for new events
with agent.events.subscribe(kinds=["presence"]) as subscription:
    async for event in subscription:
        print(event.to_dict())
```

A kind matches its sub-kinds: `"message"` matches `message.sent`, `message.received` and `message.unmatched`. The bus
keeps the last 5000 events of each family (the first part of the kind: `message`, `behaviour`, `bdi`...), so that a
family with many events does not make the agent forget the others. Publish your own events, which the dashboard shows in its live activity, with
`agent.events.publish(kind, **data)`:

```python
agent.events.publish("negotiation.decision", winner="seller1@localhost", price=42)
```

| Kind | When |
| --- | --- |
| `agent.started`, `agent.stopped` | The agent starts or stops. |
| `message.sent`, `message.received`, `message.unmatched` | A message is sent, received by some behaviours, or received but no behaviour matched it. |
| `behaviour.added`, `behaviour.started`, `behaviour.ended`, `behaviour.removed` | The life of a behaviour. |
| `behaviour.fsm.state`, `behaviour.fsm.transition` | A finite-state machine runs a state or changes of state. |
| `presence.changed`, `presence.own`, `presence.subscription`, `presence.roster` | The presence of a contact or of the agent, a subscription request or answer, a change in the roster. |

`agent.traces` (the messages of the agent) works as before.

## JSON API

The pages of the agent use a JSON API, under `/spade/api`, that other programs can use too:

| Method and path | Meaning |
| --- | --- |
| `GET /spade/api/agent` | The agent: JID, presence, counters, behaviours and contacts. |
| `GET /spade/api/events?since=&kind=&limit=&each=` | The events of the agent (`each`: the last ones of each family). |
| `GET /spade/api/events/stream?kind=` | The events as they happen ([Server-Sent Events](https://developer.mozilla.org/en-US/docs/Web/API/Server-sent_events)), resuming after `Last-Event-ID`. |
| `GET /spade/api/events/export` | All the events, in [JSON Lines](https://jsonlines.org). |
| `GET /spade/api/messages?with=&thread=&behaviour=&since=&limit=` | The messages sent and received. |
| `GET /spade/api/logs?level=&since=&limit=` | The [logs](#logs-of-the-agent) of the agent, and the lowest level captured. |
| `POST /spade/api/messages` | Send a message: `{"to": ..., "body": ..., "thread": ..., "metadata": {...}}`. |
| `GET /spade/api/behaviours`, `GET /spade/api/behaviours/<id>` | The behaviours, with their template, status, FSM... |
| `POST /spade/api/behaviours/<id>/kill` | Kill a behaviour. |
| `GET /spade/api/contacts`, `GET /spade/api/contacts/<jid>` | The contacts and their presence. |
| `POST /spade/api/contacts/<jid>/<action>` | `subscribe`, `unsubscribe`, `approve` or `reject`. |
| `POST /spade/api/presence` | Change the presence: `{"available": true, "show": "dnd", "status": ..., "priority": 0}`. |
| `POST /spade/api/agent/stop` | Stop the agent. |

```console
$ curl -N http://localhost:10000/spade/api/events/stream?kind=message
```

The `POST` requests must have a JSON body (`Content-Type: application/json`), and are rejected if they come from a page
of another site.

## Your own pages

The web interface can also serve the pages of your application, at `/` or at any other path outside `/spade`,
following the model-view-controller pattern: for each path, a **controller** (a coroutine) reads the data of the agent
(the model) and returns it, and a **template** (the view) turns it into a web page.

!!! tip "A complete application"
    [Your own web application](web-app.md) builds, step by step, a small application served by an agent at `/`: a
    page of its own that updates itself, a JSON API, a form, and its styles and scripts. This section is the
    reference of each piece.

```mermaid
flowchart LR
    browser["Browser"] -- "GET /hello" --> controller["Controller<br/>hello_controller(request)"]
    controller -- "{'number': 42, ...}" --> template["Template<br/>hello.html"]
    template -- HTML --> browser
    controller -. reads .-> agent[("Agent")]
```

This agent serves a page at `/hello`, with a template, and a JSON endpoint at `/status`, and adds the page to the menu
of its interface. Save the template as `templates/hello.html`:

```html
<html>
  <head>
    <title>{{ agent.name }}</title>
  </head>
  <body>
    <h1>Hello from {{ agent.jid }}</h1>
    <p>My favourite number is {{ number }}</p>
    <h2>My behaviours</h2>
    <ul>
    {% for b in behaviours %}
      <li>{{ b }}</li>
    {% endfor %}
    </ul>
  </body>
</html>
```

and the agent as `web_agent.py`:

```python
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour


class WebAgent(Agent):
    class Working(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(1)

    async def hello_controller(self, request):
        return {
            "number": 42,
            "behaviours": [str(b) for b in self.behaviours],
        }

    async def status_controller(self, request):
        return {"jid": str(self.jid), "behaviours": len(self.behaviours)}

    async def setup(self):
        self.add_behaviour(self.Working())
        self.web.add_get("/hello", self.hello_controller, "hello.html")
        self.web.add_get("/status", self.status_controller, template=None)  # JSON
        self.web.add_menu_entry("Hello", "/hello", "fa fa-hand-paper")
        self.web.start(port=10000, templates_path="templates")


async def main():
    agent = WebAgent("webagent@localhost", "password")
    await agent.start()
    print("Open http://localhost:10000/spade or http://localhost:10000/hello")
    await spade.wait_until_finished(agent)


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

Run it and open <http://localhost:10000/hello> (and <http://localhost:10000/status>):

```console
$ curl http://localhost:10000/status
{"jid": "webagent@localhost", "behaviours": 1}
```

Let's see each part.

### Routes: `add_get()` and `add_post()`

`agent.web.add_get(path, controller, template)` registers a controller for the `GET` requests of a path, and
`agent.web.add_post(path, controller, template)` for the `POST` requests (e.g. the forms that send data to the agent).
Register them before starting the web server.

Your pages can be at any path, `/` included, except under `/spade`, which is the path of the pages of the agent. Do
not add routes that match every path (like `/{tail:.*}`) either: they would hide the pages of the agent.

Paths can have variable parts, with the [aiohttp syntax](https://docs.aiohttp.org/en/stable/web_quickstart.html#variable-resources):
`/contacts/{jid}` matches `/contacts/friend@localhost`, and the controller gets the value from the request:

```python
async def contact_controller(request):
    jid = request.match_info["jid"]
    return {"jid": jid}

agent.web.add_get("/contacts/{jid}", contact_controller, "contact.html")
```

### Controllers

A controller is a coroutine (`async def`) that receives the request (an
[aiohttp request](https://docs.aiohttp.org/en/stable/web_reference.html#request)) and returns a dict: the data that the
template renders. It can be a method of the agent, as in the example (then it accesses the agent with `self`), or any
coroutine (e.g. a function inside `setup()`). Inside a controller you can do anything with the agent: read its
data, send messages, add or kill behaviours...

!!! tip
    A controller runs in the event loop of the agent: keep it short, and do not block it (as in behaviours).

A controller of a `POST` route reads the data of the form with `await request.post()`, and can redirect the browser to
another page by raising `HTTPFound`:

```python
from aiohttp import web

async def send_controller(request):
    form = await request.post()
    await agent.send(Message(to=form["to"], body=form["message"]))
    raise web.HTTPFound("/hello")  # redirect

agent.web.add_post("/send", send_controller, None)
```

### JSON responses

With `template=None`, the dict that the controller returns is sent as a JSON response, instead of rendering a
template. It is the way to build an API for other programs (like `/status` in the example).

With `raw=True` (`add_get(path, controller, None, raw=True)`), the controller returns the response itself, e.g. an
`aiohttp.web.Response` with any content type: SPADE does not process it.

### Templates

Templates are HTML files in the [Jinja2](https://jinja.palletsprojects.com) format: variables are written with double
curly brackets (`{{ number }}`) and control structures with `{% ... %}` (e.g. `{% for b in behaviours %}` and
`{% if ... %}`). The values are escaped, so a message cannot inject HTML in your page.

Besides the data of the controller, every template can use these variables:

| Variable | Value |
| --- | --- |
| `agent` | The agent itself (e.g. `{{ agent.jid }}`, `{{ agent.name }}`). |
| `request` | The request. |
| `messages` | The last 5 received messages of the agent, as `(time ago, message)` pairs. |
| `menu` | The entries of the menu. |

SPADE looks for templates, in this order, in the directories given with `templates_path` (or added with
`agent.web.add_template_path(path)`; the last one added is looked up first), in the templates of SPADE, and in the
current directory.

!!! tip "Using the look of the SPADE pages"
    Your templates can extend the base template of the agent pages to get its menu bar and style, filling its
    `content_title` and `content` blocks:

    ```html
    {% extends "internal_tpl_base.html" %}
    {% block content_title %}Hello{% endblock %}
    {% block content %}
      <p>My favourite number is {{ number }}</p>
    {% endblock %}
    ```

    The templates of SPADE (in the `spade/templates` folder) are examples of it.

### Static files

`agent.web.add_static(prefix, directory)` serves the files of a directory (styles, scripts, images...) under a path.
Add it before starting the web server, like the routes:

```python
agent.web.add_static("/static", "static")  # static/app.css at /static/app.css
```

The prefix cannot be `/` (the files would take every path) or `/spade` (the pages of the agent).

### Menu entries

`agent.web.add_menu_entry(name, url, icon)` adds an entry to the side menu of the agent pages, under
**Application**. The icon is the name of an icon of SPADE (`dashboard`, `messages`, `presence`, `behaviour`, `send`,
`list`, `activity`, `star`, `user-plus`, `code`, `zap`...) or, as before, a
[Font Awesome](https://fontawesome.com/v4/icons/) class (e.g. `"fa fa-user"`, which loads Font Awesome from its CDN):

```python
agent.web.add_menu_entry("My entry", "/my_entry", "star")
agent.web.add_menu_entry("Old entry", "/old_entry", "fa fa-user")
```

## Extensions

A plugin (e.g. [SPADE-BDI](https://github.com/javipalanca/spade_bdi)) adds its own page, JSON API and panels to
the web interface of the agent with a `WebExtension`, added with `agent.web.add_extension()` before the web server
starts. Its page is in the side menu, under **Extensions**:

```python
from pathlib import Path

from spade.web import WebExtension
from spade.web.api import action, json_body, json_response


class CounterExtension(WebExtension):
    def __init__(self):
        super().__init__(
            "counter",                      # the page is /spade/ext/counter/
            "Counter",                      # its title in the menu
            icon="activity",                # an icon of SPADE
            static_path=Path(__file__).parent / "static",  # served at /spade/ext/counter/static/
            module="counter.js",            # the JavaScript module of the extension
            version="1.0",
        )
        self.value = 0

    def routes(self, router):
        router.add_get("/spade/api/counter", self.get)
        router.add_post("/spade/api/counter", self.add)

    async def get(self, request):
        return json_response({"value": self.value})

    @action  # a JSON request from a page of the agent
    async def add(self, request):
        data = await json_body(request)
        self.value += data.get("by", 1)
        self.agent.events.publish("counter.added", value=self.value)
        return json_response({"value": self.value})


agent.web.add_extension(CounterExtension())
```

Every page of the agent imports the module of each extension. It imports the interface of SPADE from `spade/` (its
[Preact](https://preactjs.com) components and its helpers), exports `Page`, the component of its page, and can export
`setup(spade)`, to describe its events and add panels to the pages of SPADE:

```javascript
import { html, useResource, api } from "spade/lib.js";
import { Card, Stat, run } from "spade/ui.js";

export function Page() {
  // loaded again when an event "counter.*" arrives
  const counter = useResource("/spade/api/counter", ["counter"]);
  if (!counter.data) return null;
  return html`<${Card} title="Counter" icon="activity">
    <${Stat} label="Value" value=${counter.data.value} />
    <button class="btn" onClick=${() => run(api.post("/spade/api/counter", { by: 1 }))}>Add one</button>
  <//>`;
}

export function setup(spade) {
  // how its events are shown in the activity of the agent
  spade.registerEventKind("counter.", (event) => ({ icon: "plus", tone: "teal", text: `Counter: ${event.data.value}` }));
  // a card in the dashboard, and a panel in the page of some behaviours
  spade.registerDashboardCard(() => html`<${Card} title="Counter">…<//>`);
  spade.registerBehaviourPanel((behaviour) => behaviour.class === "Counting", ({ behaviour }) => html`…`);
}
```

## How it is built

The web interface is the `spade.web` package, built on [aiohttp](https://docs.aiohttp.org):

- `agent.web` is a `WebApp`: the web server (`start()`, `stop()`), the routes of your application (`add_get()`,
  `add_post()`) and `agent.web.app`, the `aiohttp.web.Application`, for anything else aiohttp can do (e.g. serving
  static files with `agent.web.app.router.add_static("/static", "static")`).
- `agent.web.dashboard` is the `AgentDashboard`: the pages of the agent under `/spade`.
- `agent.web.renderer` is the `TemplateRenderer`: the Jinja2 templates (`agent.web.env` is its Jinja2 environment).
- `agent.web.dashboard.api` is the `AgentAPI`: the [JSON API](#json-api), and `agent.web.dashboard.inspector` the
  `AgentInspector`, which describes the behaviours (with their templates and state machines) and the contacts.
- `agent.events` is the `EventBus` of the agent (`spade.events`).
- `agent.web.dashboard.extensions` are the [extensions](#extensions) (`WebExtension`) of plugins.
- `agent.web.auth` is the `TokenAuth` of the [access token](#access-token) (`spade.web.auth`).
- `spade.logs` publishes the records of `logging` as `log` events, and `spade.web.system` is the
  [view of the whole process](#the-view-of-the-whole-process).

The pages are small JavaScript modules (in `spade/static/js`) built with [Preact](https://preactjs.com) and
[htm](https://github.com/developit/htm), included in SPADE (13 KB): there is nothing to build or install, and no request
leaves the computer.

See the [API reference](../reference/web.md).
