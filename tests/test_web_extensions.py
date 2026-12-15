import json
from unittest.mock import AsyncMock, patch

import pytest
from parsel import Selector

from spade.web import WebExtension
from spade.web.api import action, json_body, json_response

from .factories import MockedPresenceAgentFactory


@pytest.fixture(autouse=True)
def no_xmpp_send():
    with patch("spade.container.Container.send", new=AsyncMock()):
        yield


class Counter(WebExtension):
    """An extension with a page, static files and a JSON API."""

    def __init__(self, static_path):
        super().__init__(
            "counter",
            "Counter",
            icon="activity",
            static_path=static_path,
            module="counter.js",
            version="1.2",
        )
        self.value = 0

    def routes(self, router):
        router.add_get("/spade/api/counter", self.get)
        router.add_post("/spade/api/counter", self.add)

    async def get(self, request):
        return json_response({"value": self.value, "agent": str(self.agent.jid)})

    @action
    async def add(self, request):
        data = await json_body(request)
        self.value += data.get("by", 1)
        self.agent.events.publish("counter.added", value=self.value)
        return json_response({"value": self.value})


@pytest.fixture
def static(tmp_path):
    (tmp_path / "counter.js").write_text("export function Page() {}")
    return tmp_path


async def _client(aiohttp_client, *extensions):
    agent = MockedPresenceAgentFactory(jid="me@server")
    for extension in extensions:
        agent.web.add_extension(extension)
    await agent.start(auto_register=False)
    agent.web.setup_routes()
    return agent, await aiohttp_client(agent.web.app)


def test_extension_names_and_modules(tmp_path):
    with pytest.raises(ValueError):
        WebExtension("Bad Name", "Bad")
    with pytest.raises(ValueError):
        WebExtension("nostatic", "No static", module="x.js")

    plain = WebExtension("plain", "Plain")
    assert plain.page is False  # no module, no page
    assert plain.describe() == {
        "name": "plain",
        "title": "Plain",
        "icon": "dot",
        "url": None,
        "module": None,
    }
    extension = WebExtension("my-ext", "Mine", static_path=tmp_path, module="m.js")
    assert extension.describe()["url"] == "/spade/ext/my-ext/"
    assert extension.describe()["module"] == "/spade/ext/my-ext/static/m.js"


async def test_extension_page_menu_and_api(aiohttp_client, static):
    counter = Counter(static)
    agent, client = await _client(aiohttp_client, counter)
    assert counter.agent is agent

    response = await client.get("/spade/ext/counter/")
    assert response.status == 200
    sel = Selector(text=await response.text())
    assert sel.css("h1.content-title::text").get().strip() == "Counter"
    boot = json.loads(sel.css("#spade-boot::text").get())
    assert boot["page"] == "extension"
    assert boot["data"] == {"extension": "counter"}
    assert boot["extensions"] == [
        {
            "name": "counter",
            "title": "Counter",
            "icon": "activity",
            "url": "/spade/ext/counter/",
            "module": "/spade/ext/counter/static/counter.js?v=1.2",
        }
    ]
    # the modules import the interface of SPADE as "spade/..."
    import_map = json.loads(sel.css('script[type="importmap"]::text').get())
    assert import_map == {"imports": {"spade/": "/spade/static/js/"}}
    link = sel.css('nav.sidebar-menu a[href="/spade/ext/counter/"]')
    assert link.css("span::text").get() == "Counter"
    assert "active" in link.attrib["class"]

    response = await client.get("/spade/ext/counter/static/counter.js")
    assert response.status == 200

    assert (await (await client.get("/spade/api/counter")).json())["value"] == 0
    response = await client.post("/spade/api/counter", json={"by": 2})
    assert (await response.json()) == {"value": 2}
    assert agent.events.list(kinds=["counter"])[-1].data == {"value": 2}
    response = await client.post("/spade/api/counter", data="x")
    assert response.status == 415

    # every page knows the extensions
    sel = Selector(text=await (await client.get("/spade/")).text())
    boot = json.loads(sel.css("#spade-boot::text").get())
    assert boot["extensions"][0]["name"] == "counter"

    await agent.stop()


async def test_extension_without_page(aiohttp_client):
    agent, client = await _client(aiohttp_client, WebExtension("hidden", "Hidden"))
    response = await client.get("/spade/ext/hidden/")
    assert response.status == 404
    response = await client.get("/spade/ext/unknown/")
    assert response.status == 404
    sel = Selector(text=await (await client.get("/spade/")).text())
    assert not sel.css('nav.sidebar-menu a[href="/spade/ext/hidden/"]')
    await agent.stop()


async def test_add_extension_errors(aiohttp_client, static):
    agent, client = await _client(aiohttp_client, Counter(static))
    with pytest.raises(RuntimeError):
        agent.web.add_extension(WebExtension("late", "Late"))

    other = MockedPresenceAgentFactory(jid="other@server")
    other.web.add_extension(WebExtension("one", "One"))
    with pytest.raises(ValueError):
        other.web.add_extension(WebExtension("one", "Again"))
    await agent.stop()


async def test_events_each_family(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    for i in range(5):
        agent.events.publish("noisy.tick", i=i)
    agent.events.publish("quiet.tick", i=0)

    data = await (await client.get("/spade/api/events?each=2")).json()
    kinds = [(e["kind"], e["data"].get("i")) for e in data["events"]]
    assert ("quiet.tick", 0) in kinds
    assert [i for kind, i in kinds if kind == "noisy.tick"] == [3, 4]
    await agent.stop()


def test_extensions_are_described_in_custom_pages():
    """The base template needs no extensions (e.g. in the templates of users)."""
    agent = MockedPresenceAgentFactory(jid="me@server")
    template = agent.web.env.get_template("internal_tpl_base.html")
    html = template.render(agent=agent, static="/spade/static")
    assert '"extensions": []' in html


def test_the_repr_of_an_extension():
    assert repr(WebExtension("counter", "Counter")) == "<WebExtension counter>"
