import asyncio
import json
from unittest.mock import AsyncMock, patch

import pytest

import spade
from spade.barrier import Barrier
from spade.container import Container
from spade.message import Message
from spade.web.system import SystemMonitor, SystemWeb, xmpp_clients

from .factories import MockedAgentFactory, MockedPresenceAgentFactory
from .test_barrier import Talker, barrier_presence, sent  # noqa: F401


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


@pytest.mark.usefixtures("sent")
async def test_the_barriers_show_who_waits_for_whom(aiohttp_client):
    Container().reset()
    market = Barrier("market", ["a@server", "b@server", "remote@far"])
    a, b = Talker("a@server", "x"), Talker("b@server", "x")
    system = SystemWeb()
    client = await _client(aiohttp_client, system)
    assert await (await client.get("/api/barriers")).json() == []

    await a.start(barrier=market)
    await b.start(barrier=market)

    [barrier] = await (await client.get("/api/barriers")).json()
    assert barrier["name"] == "market"
    assert (barrier["arrived"], barrier["missing"]) == (2, ["remote@far"])
    assert not barrier["released"] and barrier["released_at"] is None
    parties = {p["jid"]: p for p in barrier["parties"]}
    for jid in ("a@server", "b@server"):
        assert parties[jid]["local"] and parties[jid]["state"] == "waiting"
        assert parties[jid]["waiting_for"] == ["remote@far"]
        assert parties[jid]["arrived_at"] is not None
    remote = parties["remote@far"]
    assert not remote["local"] and remote["state"] == "missing"
    assert remote["waiting_for"] == [] and remote["arrived_at"] is None
    assert (await (await client.get("/api/system")).json())["barriers"] == 1

    # the agent of the other process arrives: everybody begins
    a._barrier_participant.on_presence(barrier_presence("remote@far"))
    [barrier] = await (await client.get("/api/barriers")).json()
    assert barrier["released"] and barrier["released_at"] is not None
    assert {p["jid"]: p["state"] for p in barrier["parties"]} == {
        "a@server": "released",
        "b@server": "released",
        "remote@far": "arrived",
    }
    assert all(p["waiting_for"] == [] for p in barrier["parties"])

    system.monitor.stop()
    await a.stop()
    await b.stop()


@pytest.mark.usefixtures("sent")
async def test_a_barrier_of_many_agents_lists_only_the_first_ones_waited_for():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    jids = ["a@server"] + [f"remote{i:03}@far" for i in range(100)]
    a = Talker("a@server", "x")
    await a.start(barrier=Barrier("big", jids))

    [barrier] = monitor.barriers()
    parties = {p["jid"]: p for p in barrier["parties"]}
    assert parties["a@server"]["waiting_for"] == jids[1:21]
    assert parties["a@server"]["waiting_for_more"] == 80
    assert parties["remote000@far"]["waiting_for"] == []
    assert parties["remote000@far"]["waiting_for_more"] == 0
    assert len(barrier["missing"]) == 100
    monitor.stop()
    await a.stop()


@pytest.mark.usefixtures("sent")
async def test_a_barrier_shows_its_tree_and_which_parts_of_it_arrived():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    # a fanout of 2: a is the root, b and c its children, d and e those of b,
    # f and g those of c
    jids = [f"{name}@server" for name in "abcdefg"]
    barrier = Barrier("tree", jids, fanout=2)
    a, b, d = (Talker(f"{name}@server", "x") for name in "abd")
    for agent in (a, b, d):
        await agent.start(barrier=barrier)

    def tree():
        [info] = monitor.barriers()
        assert info["fanout"] == 2
        parties = {p["jid"].split("@")[0]: p for p in info["parties"]}
        parents = {jid: (p["parent"] or "").split("@")[0] for jid, p in parties.items()}
        assert parents == {
            "a": "", "b": "a", "c": "a", "d": "b", "e": "b", "f": "c", "g": "c"
        }  # fmt: skip
        return {jid for jid, p in parties.items() if p["subtree_ready"]}

    assert tree() == {"d"}  # a leaf; b waits for e, a for c
    # e, of another process, tells b that it arrived: d, e and b are ready
    b._barrier_participant.on_presence(barrier_presence("e@server", "tree"))
    assert tree() == {"b", "d", "e"}
    # c tells a that it and those below it arrived: all of them are ready
    a._barrier_participant.on_presence(barrier_presence("c@server", "tree"))
    assert barrier.released
    assert tree() == set("abcdefg")
    monitor.stop()
    for agent in (a, b, d):
        await agent.stop()


@pytest.mark.usefixtures("sent")
async def test_a_barrier_that_timed_out_is_still_shown():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    a = Talker("a@server", "x")
    await a.start(barrier=Barrier("market", ["a@server", "ghost@far"], timeout=0.05))
    for _ in range(100):
        if not a.is_alive():
            break
        await asyncio.sleep(0.01)
    assert not a.is_alive()  # the timeout stops it

    [barrier] = monitor.barriers()
    assert barrier["timed_out"] and not barrier["released"]
    assert barrier["missing"] == ["ghost@far"]
    states = {p["jid"]: (p["local"], p["state"]) for p in barrier["parties"]}
    assert states == {"a@server": (True, "arrived"), "ghost@far": (False, "missing")}
    monitor.stop()


@pytest.mark.usefixtures("sent")
async def test_the_barrier_of_start_agents():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    a, b = Talker("a@server", "x"), Talker("b@server", "x")

    await spade.start_agents([a, b], barrier=True)

    [barrier] = monitor.barriers()
    assert barrier["released"]
    assert [p["state"] for p in barrier["parties"]] == ["released", "released"]
    monitor.stop()
    await a.stop()
    await b.stop()


async def test_a_stream_too_slow_is_closed(caplog):
    Container().reset()
    a, b = await _agents()
    monitor = SystemMonitor()
    monitor.start()
    monitor.start()  # starting twice changes nothing
    slow = monitor.subscribe(maxsize=2)
    fast = monitor.subscribe()

    for i in range(5):
        a.events.publish("app.tick", i=i)

    # the slow one gets what fitted and then the end (None), and no more events
    items = [slow.get_nowait() for _ in range(slow.qsize())]
    assert items[-1] is None and len(items) == 2
    a.events.publish("app.after")
    assert slow.empty()
    assert "too slow" in caplog.text
    # the other one goes on
    seen = [fast.get_nowait().event for _ in range(fast.qsize())]
    ticks = [e.data["i"] for e in seen if e.kind == "app.tick"]
    assert ticks == [0, 1, 2, 3, 4]
    assert seen[-1].kind == "app.after"

    monitor.stop()
    monitor.stop()  # stopping twice changes nothing
    assert fast.get_nowait() is None  # stopping the monitor ends the streams
    await a.stop()
    await b.stop()


async def test_the_address_of_the_web_interface_of_an_agent(unused_tcp_port):
    Container().reset()
    a, b = await _agents()
    monitor = SystemMonitor()
    monitor.start()
    assert monitor.agent_info(a)["web"] is None

    a.web.start(hostname="0.0.0.0", port=unused_tcp_port)
    for _ in range(100):
        if a.web.is_started():
            break
        await asyncio.sleep(0.01)

    assert monitor.agent_info(a)["web"] == f"http://localhost:{unused_tcp_port}/spade/"
    monitor.stop()
    await a.stop()
    await b.stop()


@pytest.mark.usefixtures("sent")
async def test_an_agent_that_is_connecting_to_its_barrier():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    connected = asyncio.Event()
    a, b = Talker("a@server", "x"), Talker("b@server", "x")

    async def connect(*args, **kwargs):
        await connected.wait()

    a._async_connect = AsyncMock(side_effect=connect)
    market = Barrier("market", ["a@server", "b@server"])

    await b.start(barrier=market)
    starting = asyncio.create_task(a.start(barrier=market))
    await asyncio.sleep(0.05)

    states = {p["jid"]: p["state"] for p in monitor.barriers()[0]["parties"]}
    assert states == {"a@server": "starting", "b@server": "waiting"}

    connected.set()
    await starting
    states = {p["jid"]: p["state"] for p in monitor.barriers()[0]["parties"]}
    assert states == {"a@server": "released", "b@server": "released"}
    monitor.stop()
    await a.stop()
    await b.stop()


async def test_a_system_view_open_to_the_network_without_token(unused_tcp_port, caplog):
    Container().reset()
    system = SystemWeb()
    await system.start(hostname="0.0.0.0", port=unused_tcp_port)
    assert system.url == f"http://localhost:{unused_tcp_port}/"
    assert "without a token" in caplog.text
    await system.stop()

    caplog.clear()
    system = SystemWeb()
    await system.start(port=unused_tcp_port, token=True)
    # the generated token is shown with the address, to open the view
    assert f"?token={system.auth.token}" in caplog.text
    await system.stop()


def test_only_the_messages_sent_and_received_are_counted():
    from types import SimpleNamespace

    from spade.web.system import _bare

    assert _bare(None) is None and _bare("") is None
    monitor = SystemMonitor()
    msg = Message(to="b@server", sender="a@server")
    monitor._count("a@server", SimpleNamespace(kind="app.custom", message=msg))
    assert not monitor.edges


def test_the_address_of_a_system_view_not_started():
    assert SystemWeb().url is None


async def test_a_quiet_stream_of_the_system_view_is_kept_alive(aiohttp_client):
    Container().reset()
    system = SystemWeb()
    client = await _client(aiohttp_client, system)
    with patch("spade.web.system.HEARTBEAT", 0.01):
        response = await client.get("/api/events/stream")
        lines = set()
        while b": ping\n" not in lines:
            lines.add(await asyncio.wait_for(response.content.readline(), 2))
    system.monitor.stop()
    response.close()


async def test_a_stream_of_the_system_view_whose_reader_left(aiohttp_client):
    Container().reset()
    a, b = await _agents()
    system = SystemWeb()
    client = await _client(aiohttp_client, system)
    with patch.object(SystemWeb, "_write", AsyncMock(side_effect=ConnectionResetError)):
        response = await client.get("/api/events/stream")
        await asyncio.wait_for(response.content.readline(), 2)  # retry: ...
        a.events.publish("app.lost")
        await asyncio.wait_for(response.content.read(), 2)  # it ends
    assert not system.monitor._queues
    system.monitor.stop()
    await a.stop()
    await b.stop()
