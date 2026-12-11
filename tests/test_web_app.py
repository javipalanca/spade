"""An agent that serves its own web application, besides its pages under /spade."""

import importlib.util
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiohttp import web

from .factories import MockedAgentFactory, MockedConnectedAgent

EXAMPLE = Path(__file__).parent.parent / "examples" / "web_app" / "station.py"


@pytest.fixture
def app_dir(tmp_path):
    (tmp_path / "templates").mkdir()
    (tmp_path / "templates" / "home.html").write_text(
        "<!DOCTYPE html><title>Shop</title><h1>Shop of {{ agent.jid }}</h1>"
        "<p class=items>{{ items | length }} items</p>"
    )
    (tmp_path / "static").mkdir()
    (tmp_path / "static" / "app.css").write_text("h1 { color: red; }")
    return tmp_path


async def _client(aiohttp_client, agent, token=None):
    if not agent.is_alive():
        await agent.start(auto_register=False)
    agent.web.auth.configure(token, 1234)
    agent.web.setup_routes()
    return await aiohttp_client(agent.web.app)


async def test_an_application_at_the_root_next_to_the_pages_of_the_agent(
    aiohttp_client, app_dir
):
    agent = MockedAgentFactory(jid="shop@server")
    items = ["apples", "pears"]

    async def home(request):
        return {"items": items}

    async def add(request):
        form = await request.post()
        items.append(form["item"])
        return {"items": items}

    agent.web.add_template_path(str(app_dir / "templates"))
    agent.web.add_get("/", home, "home.html")
    agent.web.add_get("/api/items", home, None)
    agent.web.add_post("/api/items", add, None)
    agent.web.add_static("/assets", app_dir / "static")
    client = await _client(aiohttp_client, agent)

    # the page of the application: its own template, not the look of SPADE
    response = await client.get("/")
    assert response.status == 200
    html = await response.text()
    assert "<h1>Shop of shop@server</h1>" in html
    assert "2 items" in html
    assert "spade.css" not in html

    response = await client.post("/api/items", data={"item": "plums"})
    assert await response.json() == {"items": ["apples", "pears", "plums"]}
    assert await (await client.get("/api/items")).json() == {"items": items}

    response = await client.get("/assets/app.css")
    assert response.status == 200 and "color: red" in await response.text()
    assert (await client.get("/assets/missing.css")).status == 404

    # the pages of the agent are still there
    response = await client.get("/spade/")
    assert response.status == 200 and "spade.css" in await response.text()
    assert (await client.get("/spade/api/agent")).status == 200
    await agent.stop()


def test_static_files_cannot_take_every_path_or_the_pages_of_the_agent(app_dir):
    agent = MockedAgentFactory(jid="shop@server")
    for prefix in ("/", "", "/spade", "/spade/static"):
        with pytest.raises(ValueError):
            agent.web.add_static(prefix, app_dir / "static")


async def test_the_token_protects_the_pages_of_the_agent_not_the_application(
    aiohttp_client,
):
    agent = MockedAgentFactory(jid="shop@server")

    async def home(request):
        return {"ok": True}

    async def admin(request):
        # a page of the application that wants the token too
        if not agent.web.auth.allowed(request):
            raise web.HTTPUnauthorized()
        return {"admin": True}

    agent.web.add_get("/", home, None)
    agent.web.add_get("/spadeshop", home, None)  # not under /spade
    agent.web.add_get("/admin", admin, None)
    client = await _client(aiohttp_client, agent, token="secret")
    bearer = {"Authorization": "Bearer secret"}

    # the application is public
    response = await client.get("/")
    assert response.status == 200 and await response.json() == {"ok": True}
    assert (await client.get("/spadeshop")).status == 200

    # the pages of the agent need the token
    for path in ("/spade", "/spade/", "/spade/api/agent"):
        assert (await client.get(path, allow_redirects=False)).status == 401, path
    assert (await client.get("/spade/api/agent", headers=bearer)).status == 200

    # a controller can ask for it, by header or by the cookie of the login page
    assert (await client.get("/admin")).status == 401
    assert await (await client.get("/admin", headers=bearer)).json() == {"admin": True}
    login = await (await client.get("/spade/login?next=/admin")).text()
    assert 'name="next" value="/admin"' in login
    response = await client.post(
        "/spade/login", data={"token": "secret", "next": "/admin"}
    )
    assert response.status == 200 and await response.json() == {"admin": True}
    await agent.stop()


# The example examples/web_app/station.py


@pytest.fixture
def station_module():
    spec = importlib.util.spec_from_file_location("station_example", EXAMPLE)
    module = importlib.util.module_from_spec(spec)
    sys.modules["station_example"] = module
    spec.loader.exec_module(module)
    yield module
    del sys.modules["station_example"]


async def test_the_weather_station_example(aiohttp_client, station_module):
    class Station(station_module.Station, MockedConnectedAgent):
        pass

    station = Station("station@server", "x", owner="owner@server")
    assert station.threshold == 24.0
    await station.start(auto_register=False)
    station.web.add_template_path(str(EXAMPLE.parent / "templates"))
    client = await _client(aiohttp_client, station)

    # it measures every second; here, one measure at a time, from a known state
    # (the behaviour may have measured once already, maybe above the threshold)
    measure = next(b for b in station.behaviours if isinstance(b, Station.Measure))
    measure.kill()
    station.readings.clear()
    station.alerts.clear()
    station.too_hot = False
    station.threshold = 100.0  # never reached by the simulated thermometer
    measure.send = AsyncMock()
    await measure.run()
    [(_, first)] = station.readings

    response = await client.get("/")
    assert response.status == 200
    html = await response.text()
    assert f'<span id="temperature">{first}</span>' in html
    assert '<script src="/static/station.js"></script>' in html
    for path in ("/static/station.js", "/static/station.css"):
        assert (await client.get(path)).status == 200

    data = await (await client.get("/api/readings")).json()
    assert data["temperature"] == first and data["threshold"] == 100.0
    assert len(data["readings"]) == 1 and not data["too_hot"]
    assert data["alerts"] == [] and measure.send.await_count == 0

    # the form: a new threshold, and back to the page
    response = await client.post(
        "/threshold", data={"threshold": "-50"}, allow_redirects=False
    )
    assert response.status == 302 and response.headers["Location"] == "/"
    assert station.threshold == -50
    assert (await client.post("/threshold", data={"threshold": "hot"})).status == 400

    # too hot: it warns its owner, once, while it stays too hot
    await measure.run()
    await measure.run()
    [call] = measure.send.await_args_list
    msg = call.args[0]
    assert str(msg.to) == "owner@server" and "more than -50.0" in msg.body
    data = await (await client.get("/api/readings")).json()
    assert data["too_hot"] and data["alerts"][0]["text"] == msg.body

    # it is in the menu of the pages of the agent
    assert "Weather station" in await (await client.get("/spade/")).text()
    await station.stop()
