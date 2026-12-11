# Your own web application

Besides its pages under `/spade` (to inspect the agent), an agent can serve **its own web application**: the pages,
API and files that the users of your application see, at `/` or at any other path. Both live in the same web server,
on the same port:

| Path | What it is |
| --- | --- |
| `/`, `/api/...`, `/static/...` (any path you choose) | Your application. |
| `/spade/...` | The pages of SPADE to inspect the agent (messages, behaviours, presence...). |

This guide builds a small application step by step: a **weather station**. The agent measures the temperature every
second and serves a page that shows it live, with a chart of the last minute and a form to change an alarm threshold.
When it gets too hot, the agent warns its owner (another agent) with a message.

![The web application of the weather station](../assets/images/web_app_station.png)

The complete example is in [`examples/web_app`](https://github.com/javipalanca/spade/tree/master/examples/web_app):

```text
web_app/
├── station.py            # the agents: the station and its owner
├── templates/
│   └── station.html      # the page (a Jinja2 template)
└── static/
    ├── station.css       # its styles
    └── station.js        # updates the page every 2 seconds
```

Run it (it starts its own XMPP server) and open <http://localhost:10000/>:

```console
$ python examples/web_app/station.py
Weather station: http://localhost:10000/
Inside the agent: http://localhost:10000/spade/
Press Ctrl+C to stop
```

## 1. The agent and its data

The station is a normal agent. Its data (the **model** of the application) are attributes of the agent, and a
periodic behaviour updates them:

```python
class Station(Agent):
    def __init__(self, jid, password, owner, **kwargs):
        super().__init__(jid, password, **kwargs)
        self.owner = owner
        self.readings = deque(maxlen=60)  # (time, temperature), the last minute
        self.alerts = deque(maxlen=10)    # (time, text), the last warnings sent
        self.threshold = 24.0
        self.too_hot = False

    class Measure(PeriodicBehaviour):
        async def run(self):
            station = self.agent
            now = datetime.datetime.now()
            temperature = read_thermometer()
            station.readings.append((now, round(temperature, 1)))

            too_hot = temperature > station.threshold
            if too_hot and not station.too_hot:  # only when it starts being too hot
                text = f"It is {temperature:.1f} °C (more than {station.threshold} °C)"
                await self.send(Message(to=station.owner, body=text))
                station.alerts.appendleft((now, text))
            station.too_hot = too_hot
```

The web application only reads and changes these attributes: the agent keeps working in the same way whether someone
looks at the page or not.

## 2. Routes and controllers

Each path of the application has a **controller**: a coroutine that receives the request and returns the data of the
answer. The controllers can be methods of the agent, so they reach its data with `self`:

```python
    async def index(self, request):
        """The page of the station."""
        return self.state()

    async def readings_api(self, request):
        """The readings, as JSON."""
        return self.state()

    def state(self):
        last = self.readings[-1][1] if self.readings else None
        return {
            "temperature": last,
            "threshold": self.threshold,
            "too_hot": self.too_hot,
            "readings": [{"time": t.isoformat(timespec="seconds"), "value": v} for t, v in self.readings],
            "alerts": [{"time": t.strftime("%H:%M:%S"), "text": text} for t, text in self.alerts],
        }
```

The routes are added in `setup()`, with `agent.web.add_get()` and `agent.web.add_post()`:

```python
    async def setup(self):
        self.add_behaviour(self.Measure(period=1))

        self.web.add_get("/", self.index, "station.html")          # a page, with its template
        self.web.add_get("/api/readings", self.readings_api, None)  # None: a JSON answer
        self.web.add_post("/threshold", self.set_threshold, None)  # the form
        self.web.add_static("/static", HERE / "static")            # styles, scripts, images
        self.web.add_menu_entry("Weather station", "/", "activity")
```

What a controller returns depends on the third argument, the template:

| Route | The controller returns | The answer is |
| --- | --- | --- |
| `add_get(path, controller, "page.html")` | a dict | the template rendered with the dict (HTML) |
| `add_get(path, controller, None)` | a dict (or a list) | JSON |
| `add_get(path, controller, None, raw=True)` | an `aiohttp.web.Response` | that response, as it is (any content type) |

Paths can have variable parts (`/sensors/{name}`, read with `request.match_info["name"]`): see
[Routes](web.md#routes-add_get-and-add_post) in the web interface guide.

!!! warning "Add the routes before starting the web server"
    The routes, static files and template paths must be added **before** `agent.web.start()`. The natural place is
    `setup()`, which runs when the agent starts; start the web server after `agent.start()` (or at the end of
    `setup()`).

## 3. The page: a template

The page is a [Jinja2](https://jinja.palletsprojects.com) template (`templates/station.html`), rendered with the
dict of the controller. It is a complete HTML page of your own, with your own styles: it does not need anything from
the pages of SPADE.

```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Weather station · {{ agent.name }}</title>
  <link rel="stylesheet" href="/static/station.css">
</head>
<body>
  <h1>Weather station</h1>
  <p>Served by the agent <strong>{{ agent.jid }}</strong> · <a href="/spade/">look inside the agent</a></p>

  <section id="reading" class="{% if too_hot %}hot{% endif %}">
    <span id="temperature">{{ temperature if temperature is not none else "—" }}</span> °C
    <span id="status">{{ "Too hot!" if too_hot else "OK" }}</span>
  </section>

  <form method="post" action="/threshold">
    <label>Warn the owner above
      <input type="number" name="threshold" step="0.5" value="{{ threshold }}" required> °C
    </label>
    <button type="submit">Save</button>
  </form>

  <ul id="alerts">
    {% for alert in alerts %}
      <li><time>{{ alert.time }}</time> {{ alert.text }}</li>
    {% else %}
      <li>None yet.</li>
    {% endfor %}
  </ul>

  <script src="/static/station.js"></script>
</body>
</html>
```

Besides the data of the controller, a template can use `agent` (the agent), `request` (the request), `messages`
(the last messages received) and `menu`. The values are escaped: a message cannot inject HTML in your page.

The web server finds the template in the directory given with `templates_path` when it starts:

```python
station.web.start(hostname="localhost", port=10000, templates_path=HERE / "templates")
```

!!! tip "Or with the look of SPADE"
    If you prefer a page inside the pages of SPADE, with their menu and styles, extend their base template and fill
    its `content_title` and `content` blocks (see [Templates](web.md#templates)):

    ```html
    {% extends "internal_tpl_base.html" %}
    {% block content_title %}Weather station{% endblock %}
    {% block content %}<p>It is {{ temperature }} °C</p>{% endblock %}
    ```

## 4. Static files: styles, scripts and images

`agent.web.add_static(prefix, directory)` serves the files of a directory under a path:
`add_static("/static", HERE / "static")` serves `static/station.css` at `/static/station.css`.

The prefix cannot be `/` (the files would take every path, the pages of the application and those of the agent) or
`/spade`, which is the path of the pages of the agent: both raise `ValueError`.

## 5. A live page

The template shows the state of the moment when the page is loaded. To keep it up to date, a small script asks the
JSON route for the readings every two seconds and updates the page (`static/station.js`, plain JavaScript, no
libraries):

```javascript
function render(state) {
  document.getElementById("temperature").textContent = state.temperature ?? "—";
  document.getElementById("status").textContent = state.too_hot ? "Too hot!" : "OK";
  document.getElementById("reading").classList.toggle("hot", state.too_hot);
  // ... the chart and the list of warnings
}

async function update() {
  const response = await fetch("/api/readings");
  if (response.ok) render(await response.json());
}

update();
setInterval(update, 2000);
```

Write texts that come from the agent with `textContent` (not `innerHTML`), so that they cannot inject HTML in the
page.

The same JSON route serves other programs too:

```console
$ curl http://localhost:10000/api/readings
{"temperature": 23.4, "threshold": 24.0, "too_hot": false, "readings": [...], "alerts": []}
```

## 6. Forms: sending data to the agent

The form of the page sends the new threshold with a `POST` to `/threshold`. Its controller reads the form with
`await request.post()`, changes the agent, and sends the browser back to the page by raising `HTTPFound` (an
answer with an error, like `HTTPBadRequest`, is raised in the same way):

```python
from aiohttp import web

    async def set_threshold(self, request):
        form = await request.post()
        try:
            threshold = float(form["threshold"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="The threshold must be a number") from None
        self.threshold = threshold
        raise web.HTTPFound("/")  # back to the page
```

A plain HTML form works even without JavaScript. From a script, send it with
`fetch("/threshold", {method: "POST", body: new FormData(form)})`, or read a JSON body in the controller with
`await request.json()`.

A controller can do anything with the agent: send messages, add or kill behaviours, change its presence... Like a
behaviour, it runs in the event loop of the agent: keep it short and do not block it.

## 7. Starting it all

```python
async def main():
    owner = Owner("owner@localhost", "secret")
    station = Station("station@localhost", "secret", owner="owner@localhost")
    # they begin together: the station never warns an owner that does not exist yet
    await spade.start_agents([owner, station], barrier=True)
    station.web.start(hostname="localhost", port=10000, templates_path=HERE / "templates")
    await spade.wait_until_finished(station)


spade.run(main(), embedded_xmpp_server=True)
```

`hostname="localhost"` (the default) serves the application only to your own computer. Use `hostname="0.0.0.0"` to
serve it to other computers, and then protect it (see below).

## The pages of SPADE, next to your application

Your application and the pages of the agent work at the same time: <http://localhost:10000/spade/> shows the
messages that the station sends, its behaviours, its presence, its logs... The entry added with
`add_menu_entry("Weather station", "/", "activity")` takes you from there back to the application, under
**Application** in the side menu.

!!! note "Leave `/spade` free"
    All the pages of SPADE are under `/spade`. Do not add routes under `/spade`, nor routes that match every path
    (like `/{tail:.*}`): they would hide the pages of the agent.

## Security

- **Access token.** With `agent.web.start(token=...)` (or the `SPADE_WEB_TOKEN` environment variable), the token
  protects the pages of the agent, under `/spade`, and **your application stays public**: anyone who reaches the
  server sees the weather station, and only who has the token looks inside the agent. See
  [Access token](web.md#access-token).
- **Forms from other sites.** The JSON API of SPADE rejects the requests that come from pages of other sites, but your
  own `POST` routes do not check it: if your application changes important things, check the token or the origin of
  the request (`request.headers.get("Origin")`) in their controllers.
- **Escape what you show.** The templates escape the values; in JavaScript, use `textContent`.

If some pages of your application need the token too (e.g. an administration page), check it in their
controllers with `agent.web.auth.allowed(request)`. It accepts the header `Authorization: Bearer <token>` and the
cookie of the login page of SPADE (`/spade/login?next=/admin` signs in and comes back):

```python
async def admin(self, request):
    if not self.web.auth.allowed(request):
        raise web.HTTPFound("/spade/login?next=/admin")  # or web.HTTPUnauthorized()
    return {...}
```

## Testing it

The web server of an agent is an [aiohttp](https://docs.aiohttp.org) application (`agent.web.app`), so the
[pytest-aiohttp](https://github.com/aio-libs/pytest-aiohttp) client tests it without opening a port: start the agent
(with an XMPP server, or with a fake connection as the tests of SPADE do), call `agent.web.setup_routes()` and make
requests. The tests of the example are in
[`tests/test_web_app.py`](https://github.com/javipalanca/spade/blob/master/tests/test_web_app.py):

```python
async def test_the_page(aiohttp_client):
    station = Station("station@localhost", "secret", owner="owner@localhost")
    await station.start()
    station.web.add_template_path("examples/web_app/templates")
    station.web.setup_routes()
    client = await aiohttp_client(station.web.app)

    response = await client.get("/")
    assert response.status == 200

    response = await client.post("/threshold", data={"threshold": "hot"})
    assert response.status == 400
```
