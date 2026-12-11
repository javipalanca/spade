import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

from spade.container import Container
from spade.message import Message
from spade.web.system import SystemMonitor, SystemWeb, xmpp_clients

from .factories import MockedAgentFactory, MockedPresenceAgentFactory


@pytest.fixture(autouse=True)
def no_xmpp_send():
    with patch("spade.container.Container._xmpp_send", create=True, new=AsyncMock()):
        yield


async def _agents():
    a = MockedPresenceAgentFactory(jid="alice@server")
    b = MockedPresenceAgentFactory(jid="bob@server")
    await a.start(auto_register=False)
    await b.start(auto_register=False)
    return a, b


async def _client(aiohttp_client, system):
    system.monitor.start()
    return await aiohttp_client(system.app)


async def test_monitor_follows_the_agents_and_counts_their_messages():
    Container().reset()
    a, b = await _agents()
    monitor = SystemMonitor()
    monitor.start()
    a.events.publish("app.hello", value=1)
    await a.send(Message(to="bob@server", body="hi"))
    # a message from an agent of another process is counted when it is received
    b.dispatch(Message(sender="carol@far", to="bob@server", body="hey"))

    assert set(monitor.agents) == {"alice@server", "bob@server"}
    kinds = [(e.agent, e.event.kind) for e in monitor.events]
    assert ("alice@server", "app.hello") in kinds
    assert ("alice@server", "message.sent") in kinds
    assert monitor.edges[("alice@server", "bob@server")] == 1
    assert monitor.edges[("carol@far", "bob@server")] == 1
    graph = monitor.graph()
    nodes = {n["jid"]: n["local"] for n in graph["nodes"]}
    assert nodes == {"alice@server": True, "bob@server": True, "carol@far": False}

    # a new agent is followed when it registers
    c = MockedAgentFactory(jid="carl@server")
    assert "carl@server" in monitor.agents
    monitor.stop()
    a.events.publish("app.after")
    assert all(e.event.kind != "app.after" for e in monitor.events)
    for agent in (a, b, c):
        await agent.stop()


async def test_monitor_list_filters():
    Container().reset()
    a, b = await _agents()
    monitor = SystemMonitor()
    monitor.start()
    first = a.events.publish("app.one")
    a.events.publish("app.two")
    b.events.publish("other.x")
    ids = [e.id for e in monitor.events]
    assert [e.event.kind for e in monitor.list(kinds=["app"])][-2:] == [
        "app.one",
        "app.two",
    ]
    assert all(e.agent == "bob@server" for e in monitor.list(agent="bob@server"))
    assert len(monitor.list(limit=2)) == 2
    assert monitor.list(since=ids[-1]) == []
    each = monitor.list(each=1)
    assert len({e.event.kind.split(".")[0] for e in each}) == len(each)
    assert first.id >= 1
    monitor.stop()
    await a.stop()
    await b.stop()


async def test_api_of_the_system_view(aiohttp_client):
    Container().reset()
    a, b = await _agents()
    system = SystemWeb(xmpp_server={"host": "server", "client_port": 5222})
    client = await _client(aiohttp_client, system)
    await a.send(
        Message(to="bob@server", body="hi", metadata={"performative": "inform"})
    )

    data = await (await client.get("/api/system")).json()
    assert [x["jid"] for x in data["agents"]] == ["alice@server", "bob@server"]
    alice = data["agents"][0]
    assert alice["alive"] is True and alice["web"] is None
    assert data["server"]["host"] == "server"
    assert isinstance(data["server"]["clients"], list)
    assert data["messages"] == 1

    events = (await (await client.get("/api/events?kind=message")).json())["events"]
    assert events[-1]["agent"] == "alice@server"
    assert events[-1]["data"]["message"]["body"] == "hi"
    assert "local_id" in events[-1]
    events = (await (await client.get("/api/events?agent=bob@server")).json())["events"]
    assert all(e["agent"] == "bob@server" for e in events)

    graph = await (await client.get("/api/graph")).json()
    assert graph["edges"] == [
        {
            "source": "alice@server",
            "dest": "bob@server",
            "count": 1,
            "last": graph["edges"][0]["last"],
        }
    ]

    data = await (await client.get("/api/agents/alice@server")).json()
    assert data["agent"]["jid"] == "alice@server"
    assert data["behaviours"] == [] and isinstance(data["contacts"], list)
    assert (await client.get("/api/agents/nobody@server")).status == 404

    text = await (await client.get("/api/events/export")).text()
    assert all(json.loads(line)["id"] for line in text.splitlines())

    page = await (await client.get("/")).text()
    assert '"page": "system"' in page and "system.js" in page

    response = await client.post("/api/agents/alice@server/stop", json={})
    assert response.status == 200
    for _ in range(100):
        if not a.is_alive():
            break
        await asyncio.sleep(0.01)
    assert not a.is_alive()
    response = await client.post("/api/agents/alice@server/stop", json={})
    assert response.status == 409
    system.monitor.stop()
    await b.stop()


async def test_stream_of_the_system_view(aiohttp_client):
    Container().reset()
    a, b = await _agents()
    system = SystemWeb()
    client = await _client(aiohttp_client, system)
    old = a.events.publish("app.old")
    last = system.monitor.last_id
    response = await client.get(f"/api/events/stream?since={last - 1}&kind=app")
    assert response.status == 200

    async def read_events(count):
        found = []
        while len(found) < count:
            line = (await response.content.readline()).decode()
            if line.startswith("data: "):
                found.append(json.loads(line[6:]))
        return found

    first = await asyncio.wait_for(read_events(1), 5)
    assert first[0]["kind"] == "app.old" and first[0]["local_id"] == old.id
    b.events.publish("other.skip")
    b.events.publish("app.new")
    second = await asyncio.wait_for(read_events(1), 5)
    assert second[0]["kind"] == "app.new" and second[0]["agent"] == "bob@server"
    system.monitor.stop()  # ends the stream
    response.close()
    await a.stop()
    await b.stop()


async def test_the_system_view_with_a_token(aiohttp_client):
    Container().reset()
    system = SystemWeb()
    system.auth.configure("secret", 1234)
    client = await _client(aiohttp_client, system)
    assert (await client.get("/api/system")).status == 401
    response = await client.get("/", headers={"Accept": "text/html"})
    assert response.status == 401 and 'value="/"' in await response.text()
    response = await client.get("/?token=secret", allow_redirects=False)
    assert response.headers["Location"] == "/"
    assert (await client.get("/api/system")).status == 200
    system.monitor.stop()


async def test_start_and_stop_the_server(unused_tcp_port):
    Container().reset()
    system = SystemWeb()
    await system.start(port=unused_tcp_port, trace_url="http://t/{trace_id}")
    assert system.is_started() and system.url == f"http://localhost:{unused_tcp_port}/"
    await system.stop()
    assert not system.is_started()


def test_xmpp_clients_of_pyjabber():
    from pyjabber.network.ConnectionManager import Client, ConnectionManager, Peer
    from pyjabber.stream.JID import JID

    peers = {
        Peer("127.0.0.1", 5000): Client(JID("bob@server/r1"), None, True),
        Peer("127.0.0.1", 5001): Client(None, None, False),
    }
    with patch.object(ConnectionManager, "_peerList", peers):
        clients = xmpp_clients()
    assert clients[0] == {
        "jid": "bob@server/r1",
        "bare": "bob@server",
        "online": True,
        "peer": "127.0.0.1:5000",
    }
    assert clients[1]["jid"] is None and clients[1]["online"] is False
