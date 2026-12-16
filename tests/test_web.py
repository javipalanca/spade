import json
import asyncio
from unittest.mock import Mock

import pytest
import requests
from aiohttp import web
from jinja2 import ChoiceLoader, FileSystemLoader, PackageLoader
from parsel import Selector
from slixmpp import JID, Presence
from testfixtures import LogCapture

from spade.agent import Agent
from spade.behaviour import OneShotBehaviour, CyclicBehaviour
from spade.message import Message
from spade.presence import PresenceType, PresenceShow
from .factories import MockedAgentFactory, MockedPresenceAgentFactory


async def test_web():
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    agent.web.start(port=10000)

    assert agent.web.app is not None

    counter = 0
    while counter < 4:
        if agent.web.server is not None:
            break
        counter += 1
        await asyncio.sleep(0.1)
    assert agent.web.server is not None
    await agent.stop()


async def test_is_started():
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    assert not agent.web.is_started()

    agent.web.start(port=10001)
    assert agent.web.is_started()

    await agent.stop()


async def test_default_template_path():
    agent = Agent("jid@server", "password")

    env = agent.web.env
    loader = env.loader

    package_loader = loader.loaders[0]
    filesystem_loader = loader.loaders[1]

    assert isinstance(loader, ChoiceLoader)
    assert len(loader.loaders) == 2
    assert isinstance(package_loader, PackageLoader)
    assert isinstance(filesystem_loader, FileSystemLoader)

    assert "internal_tpl_agent.html" in package_loader.list_templates()
    assert "internal_tpl_agent.html" not in filesystem_loader.list_templates()
    assert filesystem_loader.searchpath == ["."]

    await agent.stop()


async def test_add_template_path_init():
    agent = Agent("jid@server", "password")

    agent.web.start(templates_path="/tmp/spade")

    env = agent.web.env
    loader = env.loader

    assert isinstance(loader, ChoiceLoader)
    assert len(loader.loaders) == 3
    assert isinstance(loader.loaders[0], FileSystemLoader)
    assert isinstance(loader.loaders[1], PackageLoader)
    assert isinstance(loader.loaders[2], FileSystemLoader)

    filesystem_loader = loader.loaders[0]

    assert filesystem_loader.list_templates() == []
    assert filesystem_loader.searchpath == ["/tmp/spade"]

    await agent.stop()


async def test_add_template_path():
    agent = Agent("jid@server", "password")

    agent.web.start()
    agent.web.add_template_path(templates_path="/tmp/spade")

    env = agent.web.env
    loader = env.loader

    assert isinstance(loader, ChoiceLoader)
    assert len(loader.loaders) == 3
    assert isinstance(loader.loaders[0], FileSystemLoader)
    assert isinstance(loader.loaders[1], PackageLoader)
    assert isinstance(loader.loaders[2], FileSystemLoader)

    filesystem_loader = loader.loaders[0]

    assert filesystem_loader.list_templates() == []
    assert filesystem_loader.searchpath == ["/tmp/spade"]

    await agent.stop()


async def test_check_server(aiohttp_client):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)

    agent.web.setup_routes()

    client = await aiohttp_client(agent.web.app)
    response = await client.get("/spade")

    assert response.status == 200

    text = await response.text()

    sel = Selector(text=text)

    assert sel.css("title::text").get() == "fake agent"
    assert sel.css(".identity [data-avatar]::attr(data-avatar)").get() == agent.jid.bare
    # the page is rendered in the browser with the data of the API
    assert sel.css("#spade-app")
    boot = json.loads(sel.css("#spade-boot::text").get())
    assert boot["page"] == "index"
    assert boot["agent"]["jid"] == str(agent.jid)

    await agent.stop()


async def test_request_home(aiohttp_client):
    agent = MockedAgentFactory(jid="jid@server", password="password")
    await agent.start(auto_register=False)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/spade")
    response = await response.text()

    sel = Selector(text=response)

    assert sel.css("title::text").get() == "jid agent"
    assert sel.css(".identity [data-avatar]::attr(data-avatar)").get() == "jid@server"
    assert (
        sel.css("script[type=module]::attr(src)")
        .get()
        .startswith("/spade/static/js/app.js")
    )

    await agent.stop()


async def test_get_messages(aiohttp_client):
    agent = Agent("jid@server", "password")
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    # messages received (that no behaviour accepts)
    for i in range(5):
        msg = Message(body=str(i), sender="{}@server".format(i), to="jid@server")
        agent.dispatch(msg)

    response = await client.get("/spade/messages/")
    assert response.status == 200
    sel = Selector(text=await response.text())
    assert json.loads(sel.css("#spade-boot::text").get())["page"] == "messages"

    response = await client.get("/spade/api/messages")
    events = (await response.json())["events"]
    assert [e["data"]["message"]["body"] for e in events] == ["0", "1", "2", "3", "4"]
    assert {e["kind"] for e in events} == {"message.unmatched"}

    await agent.stop()


async def test_get_behaviour(aiohttp_client):
    class EmptyOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            self.kill()

    agent = Agent("jid@server", "password")
    behaviour = EmptyOneShotBehaviour()
    agent.add_behaviour(behaviour)
    agent.web.setup_routes()

    client = await aiohttp_client(agent.web.app)

    # the old address of the page redirects to its new one (by id)
    response = await client.get(
        "/spade/behaviour/OneShotBehaviour/EmptyOneShotBehaviour/"
    )
    assert str(response.url.relative()) == f"/spade/behaviours/{behaviour.id}/"
    response = await response.text()

    sel = Selector(text=response)

    assert sel.css("h1.content-title::text").get().strip() == "EmptyOneShotBehaviour"
    await agent.stop()


async def test_kill_behaviour(aiohttp_client):
    class EmptyCyclicBehaviour(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.1)

    agent = Agent("jid@server", "password")
    behaviour = EmptyCyclicBehaviour()
    agent.add_behaviour(behaviour)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    await client.post("/spade/behaviour/CyclicBehaviour/EmptyCyclicBehaviour/kill/")

    assert behaviour.is_killed()

    await agent.stop()


async def test_get_agent(aiohttp_client):
    agent = MockedPresenceAgentFactory(jid="jid@server.com/work", password="password")
    await agent.start(auto_register=False)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    jid = JID("friend@server.com/work")
    # Create a presence stanza with the desired change
    stanza = Presence()
    stanza["from"] = jid
    stanza["show"] = PresenceShow.CHAT.value
    # Trigger the 'changed_status' event with the presence stanza
    agent.client.event("changed_status", stanza)

    response = await client.get(f"/spade/agent/{jid.bare}/")
    response = await response.text()

    sel = Selector(text=response)

    assert sel.css("h1.content-title::text").get().strip() == jid.bare
    boot = json.loads(sel.css("#spade-boot::text").get())
    assert boot["data"] == {"jid": jid.bare}

    response = await client.get(f"/spade/api/contacts/{jid.bare}")
    contact = (await response.json())["contact"]
    assert contact["presence"]["show"] == "chat"
    assert contact["resources"][0]["resource"] == "work"

    await agent.stop()


async def test_unsubscribe_agent(aiohttp_client, jid):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)

    agent.client.send_presence = Mock()

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    agent.client.update_roster(jid=jid, name="friend", subscription="both")

    response = await client.post(f"/spade/agent/unsubscribe/{jid}/")

    assert str(response.url.relative()) == "/spade"

    assert agent.client.send_presence.mock_calls
    arg = agent.client.send_presence.call_args[1]

    assert arg["pto"] == jid.bare
    assert arg["ptype"] == PresenceType.UNSUBSCRIBE.value

    await agent.stop()


async def test_send_agent(aiohttp_client, jid, iq):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)

    agent.client.send = Mock()
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    agent.presence.handle_roster_update(iq)

    msg = "Hello World"

    response = await client.post(f"/spade/agent/{jid}/send/", data={"message": msg})

    assert response.status == 200
    assert str(response.url.relative()) == f"/spade/agent/{jid}/"

    sent = agent.traces.all()[0]

    assert sent[1].sent
    assert sent[1].body == "Hello World"

    await agent.stop()


async def test_find_behaviour():
    class EmptyOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            pass

    agent = MockedAgentFactory()
    behaviour = EmptyOneShotBehaviour()
    agent.add_behaviour(behaviour)
    found_behaviour = agent.web.find_behaviour("OneShotBehaviour/EmptyOneShotBehaviour")

    assert found_behaviour == behaviour

    await agent.stop()


async def test_find_behaviour_fail():
    agent = Agent("jid@server", "password")
    found_behaviour = agent.web.find_behaviour("OneShotBehaviour/EmptyOneShotBehaviour")

    assert found_behaviour is None

    await agent.stop()


async def test_add_get(aiohttp_client):
    agent = MockedAgentFactory()

    async def controller(request):
        return {"number": 42}

    agent.web.add_get("/test", controller, "tests/hello.html")

    await agent.start(auto_register=False)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/test")

    assert response.status == 200

    response = await response.text()

    sel = Selector(text=response)
    assert sel.css("h1::text").get().strip() == "42"

    await agent.stop()


async def test_add_get_raw(aiohttp_client):
    agent = Agent("jid@server", "password")

    async def raw_controller(request):  # a controller is a coroutine function
        return web.Response(text="Hello Raw Get")

    agent.web.add_get("/test", raw_controller, template=None, raw=True)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/test")
    response = await response.text()

    assert response == "Hello Raw Get"

    await agent.stop()


async def test_add_post(aiohttp_client):
    agent = Agent("jid@server", "password")

    async def handle_post(request):
        form = await request.post()
        number = form["number"]
        return {"number": number}

    agent.web.add_post("/test", handle_post, "tests/hello.html")
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.post("/test", data={"number": 1024})
    response = await response.text()

    sel = Selector(text=response)
    assert sel.css("h1::text").get() == "1024"

    await agent.stop()


async def test_add_post_raw(aiohttp_client):
    agent = Agent("jid@server", "password")

    async def handle_post(request):
        form = await request.post()
        number = form["number"]
        return web.Response(text="Hello Raw Post Number={}".format(number))

    agent.web.add_post("/test", handle_post, template=None, raw=True)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.post("/test", data={"number": 1024})
    response = await response.text()

    assert response == "Hello Raw Post Number=1024"

    await agent.stop()


async def test_stop(aiohttp_client):
    agent = Agent("jid@server", "password")
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.post("/spade/stop")
    assert response.status == 200

    response = await response.text()

    sel = Selector(text=response)
    assert (
        sel.css("div.alert-warning > span::text").get().strip()
        == "Agent is stopping now."
    )

    with LogCapture() as log:
        try:
            await client.post("/spade/stop/now/", timeout=0.05)
        except requests.exceptions.ReadTimeout:
            pass
        except asyncio.exceptions.TimeoutError:
            pass

        log.check_present(
            ("spade.Web", "WARNING", "Stopping agent from web interface.")
        )

    counter = 5
    while agent.is_alive() and counter > 0:
        counter -= 0.5
        await asyncio.sleep(0.5)

    assert not agent.is_alive()


async def test_add_get_json(aiohttp_client):
    async def controller(request):
        return {"number": 42}

    agent = Agent("jid@server", "password")
    agent.web.add_get("/test", controller, None)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/test")
    assert response.status == 200

    data = await response.json()
    assert data["number"] == 42

    await agent.stop()


async def test_add_post_json(aiohttp_client):
    async def handle_post(request):
        form = await request.post()
        number = form["number"]
        return {"number": int(number)}

    agent = Agent("jid@server", "password")
    agent.web.add_post("/test", handle_post, None)

    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.post("/test", data={"number": 1024})
    assert response.status == 200

    data = await response.json()
    assert data["number"] == 1024

    await agent.stop()


async def test_add_menu_entry(aiohttp_client):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    agent.web.setup_routes()

    agent.web.add_menu_entry("Test", "/test", "fa fa-test")
    agent.web.add_menu_entry("Star", "/star", "star")

    client = await aiohttp_client(agent.web.app)
    response = await client.get("/spade")

    assert response.status == 200

    # get html from response
    response = await response.text()
    # look for menu entry
    sel = Selector(text=response)

    entries = sel.css("nav.sidebar-menu > a")
    # Dashboard, Messages, Presence, Logs and the entries of the application
    assert len(entries) == 6
    assert entries[3].css("a::attr(href)").get() == "/spade/logs/"
    menu_entry = entries[4]
    assert menu_entry.css("span::text").get().strip() == "Test"
    assert menu_entry.css("i::attr(class)").get().strip() == "fa fa-test"
    assert menu_entry.css("a::attr(href)").get().strip() == "/test"
    # a Font Awesome icon loads Font Awesome; the icons of SPADE are built in
    assert sel.css('link[href*="font-awesome"]')
    assert entries[5].css("use::attr(href)").get().endswith("icons.svg#star")

    await agent.stop()


async def test_font_awesome_is_only_loaded_for_its_icons(aiohttp_client):
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    agent.web.add_menu_entry("Default icon", "/default")
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    sel = Selector(text=await (await client.get("/spade")).text())

    # the pages of SPADE need nothing from the Internet
    assert not sel.css('link[href^="http"], script[src^="http"]')
    assert sel.css('nav.sidebar-menu use[href$="#dot"]')
    await agent.stop()


async def test_index_with_a_contact_without_presence(aiohttp_client):
    from spade.presence import Contact

    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    # subscribed, but it never sent its presence (e.g. it is offline)
    agent.presence.contacts["friend@server"] = Contact(
        jid=JID("friend@server"),
        name="friend",
        subscription="both",
        ask="",
        groups=[],
    )
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/spade")
    assert response.status == 200  # it was a 500 error

    response = await client.get("/spade/api/contacts")
    assert response.status == 200
    (contact,) = (await response.json())["contacts"]
    assert contact["jid"] == "friend@server"
    assert contact["available"] is False
    assert contact["presence"]["type"] == "unavailable"
    await agent.stop()


async def test_unknown_behaviour_is_not_found(aiohttp_client):
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/spade/behaviour/X/Y/")
    assert response.status == 404  # they were 500 errors
    response = await client.post("/spade/behaviour/X/Y/kill/", allow_redirects=False)
    assert response.status == 404
    await agent.stop()


async def test_stop_now_stops_the_agent_with_its_web_server():
    import socket
    import time

    import aiohttp

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    await agent.web.start(port=port)

    start = time.monotonic()
    timeout = aiohttp.ClientTimeout(total=5)
    async with aiohttp.ClientSession(timeout=timeout) as session:
        async with session.post(f"http://localhost:{port}/spade/stop/now/") as r:
            assert r.status == 200
    for _ in range(50):
        if not agent.is_alive():
            break
        await asyncio.sleep(0.1)

    # it used to wait for itself: no answer, and the agent was not stopped
    assert not agent.is_alive()
    assert time.monotonic() - start < 5


async def test_stop_right_after_starting_the_web_server():
    from spade.web import unused_port

    agent = Agent("jid@server", "password")
    port = unused_port("localhost")
    agent.web.start(port=port)
    await agent.stop()

    # the server is not left starting (and listening) after the stop
    assert not agent._tasks
    await asyncio.sleep(0.1)
    with pytest.raises(OSError):
        _, writer = await asyncio.open_connection("localhost", port)
        writer.close()


async def test_actions_that_change_the_agent_are_post_only(aiohttp_client):
    class Looping(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.1)

    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    behaviour = Looping()
    agent.add_behaviour(behaviour)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    for url in (
        "/spade/stop",
        "/spade/stop/now/",
        "/spade/behaviour/CyclicBehaviour/Looping/kill/",
    ):
        response = await client.get(url, allow_redirects=False)
        assert response.status == 405, url
    agent.client.send_presence = Mock()
    # a GET is the page of a contact named "unsubscribe/...": not found
    response = await client.get("/spade/agent/unsubscribe/friend@localhost/")
    assert response.status == 404
    agent.client.send_presence.assert_not_called()
    assert agent.is_alive() and not behaviour.is_killed()
    await agent.stop()


async def test_internal_templates_post_the_actions(aiohttp_client):
    class Looping(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.1)

    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    agent.add_behaviour(Looping())
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    sel = Selector(text=await (await client.get("/spade/")).text())
    actions = sel.css("form[method=post]::attr(action)").getall()
    assert "/spade/stop" in actions
    assert not sel.css('a[href$="/kill/"], a[href="/spade/stop"]')
    await agent.stop()


async def test_get_agent_that_is_not_a_contact(aiohttp_client):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    # the page of any agent: e.g. one that only sent messages
    response = await client.get("/spade/agent/friend@localhost/")
    assert response.status == 200
    sel = Selector(text=await response.text())
    assert sel.css("h1.content-title::text").get().strip() == "friend@localhost"

    response = await client.get("/spade/api/contacts/friend@localhost")
    assert response.status == 404

    await agent.stop()


async def test_get_agent_is_not_a_jid_without_node(aiohttp_client):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.get("/spade/agent/server.com/")

    assert response.status == 404
    await agent.stop()


async def test_unsubscribe_agent_error_is_logged(aiohttp_client, jid):
    agent = MockedPresenceAgentFactory()
    await agent.start(auto_register=False)
    agent.client.send_presence = Mock(side_effect=RuntimeError("boom"))
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    with LogCapture("spade.Web") as log:
        response = await client.post(f"/spade/agent/unsubscribe/{jid}/")

    assert str(response.url.relative()) == "/spade"
    log.check_present(("spade.Web", "ERROR", "boom"))

    agent.client.send_presence = Mock()
    await agent.stop()


async def _client_with_controller(aiohttp_client, controller, template, tmp_path):
    agent = MockedAgentFactory()
    agent.web.add_template_path(str(tmp_path))
    agent.web.add_get("/test", controller, template)
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    return agent, await aiohttp_client(agent.web.app)


async def test_a_template_gets_the_context_of_every_page(aiohttp_client, tmp_path):
    (tmp_path / "page.html").write_text(
        "{{ agent.jid }}|{{ active }}|{{ request.method }}|{{ menu|length }}|{{ value }}"
    )

    async def controller(request):
        return {"value": "mine"}

    agent, client = await _client_with_controller(
        aiohttp_client, controller, "page.html", tmp_path
    )
    response = await client.get("/test")

    assert response.status == 200
    assert response.content_type == "text/html"
    assert await response.text() == f"{agent.jid}|/test|GET|0|mine"
    await agent.stop()


async def test_the_values_are_escaped_in_the_templates(aiohttp_client, tmp_path):
    (tmp_path / "page.html").write_text("<p>{{ body }}</p>")

    async def controller(request):
        return {"body": "<script>alert(1)</script>"}

    agent, client = await _client_with_controller(
        aiohttp_client, controller, "page.html", tmp_path
    )
    response = await client.get("/test")

    assert await response.text() == "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>"
    await agent.stop()


async def test_a_controller_with_template_may_return_a_response(
    aiohttp_client, tmp_path
):
    async def controller(request):
        return web.Response(text="not rendered")

    agent, client = await _client_with_controller(
        aiohttp_client, controller, "missing.html", tmp_path
    )
    response = await client.get("/test")

    assert await response.text() == "not rendered"
    await agent.stop()


@pytest.mark.parametrize(
    "template, result, error",
    [
        ("missing.html", {}, "Template 'missing.html' not found"),
        ("page.html", ["not", "a", "dict"], "must return a dict, not list"),
    ],
)
async def test_template_errors(aiohttp_client, tmp_path, template, result, error):
    (tmp_path / "page.html").write_text("page")

    async def controller(request):
        return result

    agent, client = await _client_with_controller(
        aiohttp_client, controller, template, tmp_path
    )
    response = await client.get("/test")

    assert response.status == 500
    assert error in await response.text()
    await agent.stop()


def test_template_renderer_on_its_own(tmp_path):
    from jinja2 import TemplateNotFound

    from spade.web import TemplateRenderer

    renderer = TemplateRenderer(globals={"site": "SPADE"})
    (tmp_path / "hello.html").write_text("{{ site }}: {{ name }}")
    with pytest.raises(TemplateNotFound):
        renderer.render("hello.html", {})

    renderer.add_path(str(tmp_path))
    # the values are escaped
    assert renderer.render("hello.html", {"name": "<b>"}) == "SPADE: &lt;b&gt;"
    # the templates of SPADE are still found
    assert renderer.get_template("internal_tpl_index.html") is not None


def test_template_renderer_paths_added_later_are_looked_up_first(tmp_path):
    from spade.web import TemplateRenderer

    first, second = tmp_path / "first", tmp_path / "second"
    for directory in (first, second):
        directory.mkdir()
        (directory / "page.html").write_text(directory.name)

    renderer = TemplateRenderer()
    renderer.add_path(str(first))
    renderer.add_path(str(second))

    assert renderer.render("page.html", {}) == "second"


async def test_the_web_server_can_be_stopped_on_its_own():
    from spade.web import unused_port

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    await agent.web.stop()  # not started: nothing to do

    port = unused_port("localhost")
    await agent.web.start(port=port)
    _, writer = await asyncio.open_connection("localhost", port)
    writer.close()
    await writer.wait_closed()

    await agent.web.stop()

    with pytest.raises(OSError):
        _, writer = await asyncio.open_connection("localhost", port)
        writer.close()
    assert agent.is_alive()  # only the web server was stopped
    await agent.stop()  # and stopping it again is harmless


async def test_the_pages_of_the_agent_are_in_its_dashboard(aiohttp_client):
    from spade.web import AgentDashboard

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    assert isinstance(agent.web.dashboard, AgentDashboard)
    agent.web.add_menu_entry("Example", "/example", "fa fa-star")
    assert agent.web.dashboard.menu_entries == {"Example": ("/example", "fa fa-star")}

    app = web.Application()
    agent.web.dashboard.register(app.router)
    paths = {resource.canonical for resource in app.router.resources()}
    assert "/spade/messages/" in paths
    assert "/spade/behaviour/{behaviour_type}/{behaviour_class}/kill/" in paths
    await agent.stop()


async def test_the_page_of_the_presence(aiohttp_client):
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)
    response = await client.get("/spade/presence/")
    assert response.status == 200
    assert "presence" in await response.text()
    await agent.stop()


async def test_the_address_of_the_traces_given_to_start(unused_tcp_port):
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    await agent.web.start(port=unused_tcp_port, trace_url="http://traces/{trace_id}")
    assert agent.web.dashboard.trace_url == "http://traces/{trace_id}"
    await agent.stop()
