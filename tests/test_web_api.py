import asyncio
import json
from unittest.mock import AsyncMock, Mock, patch

import pytest
from slixmpp import JID, Presence

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, FSMBehaviour, OneShotBehaviour, State
from spade.message import Message
from spade.template import Template
from spade.web.introspection import template_summary

from .factories import MockedAgentFactory, MockedPresenceAgentFactory


@pytest.fixture(autouse=True)
def no_xmpp_send():
    """The messages are not sent (the agents are not connected)."""
    with patch("spade.container.Container.send", new=AsyncMock()) as send:
        yield send


class Looping(CyclicBehaviour):
    """Loops forever."""

    async def run(self):
        await asyncio.sleep(0.05)


async def _client(aiohttp_client, agent=None):
    agent = agent or MockedPresenceAgentFactory(jid="me@server")
    if not agent.is_alive():
        await agent.start(auto_register=False)
    agent.web.setup_routes()
    return agent, await aiohttp_client(agent.web.app)


async def test_agent_summary(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    agent.add_behaviour(Looping())
    agent.dispatch(Message(sender="other@server", to="me@server", body="x"))

    response = await client.get("/spade/api/agent")
    data = await response.json()

    assert data["jid"] == "me@server"
    assert data["alive"] is True
    assert data["uptime"] >= 0
    assert data["messages"] == {"sent": 0, "received": 1, "unmatched": 0}
    assert data["behaviours"]["total"] == 1
    assert data["events"]["last_id"] == agent.events.last_id
    await agent.stop()


async def test_events_with_filters(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    first = agent.events.publish("app.one")
    agent.events.publish("app.two")
    agent.events.publish("other.three")

    data = await (
        await client.get(f"/spade/api/events?since={first.id}&kind=app")
    ).json()
    assert [e["kind"] for e in data["events"]] == ["app.two"]
    data = await (await client.get("/spade/api/events?limit=1")).json()
    assert [e["kind"] for e in data["events"]] == ["other.three"]
    assert data["last_id"] == agent.events.last_id

    response = await client.get("/spade/api/events?since=abc")
    assert response.status == 400
    assert (await response.json())["error"] == "since must be a number"
    await agent.stop()


async def test_export_events_as_json_lines(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    agent.events.publish("app.one", value=1)

    response = await client.get("/spade/api/events/export?kind=app")

    assert response.headers["Content-Type"].startswith("application/x-ndjson")
    assert "attachment" in response.headers["Content-Disposition"]
    lines = (await response.text()).splitlines()
    assert [json.loads(line)["data"] for line in lines] == [{"value": 1}]
    await agent.stop()


async def _read_event(response):
    """The next event of a stream of Server-Sent Events (skipping comments)."""
    data = None
    while True:
        line = (await asyncio.wait_for(response.content.readline(), 2)).decode()
        if line.startswith("data: "):
            data = json.loads(line[6:])
        elif line == "\n" and data is not None:
            return data


async def test_stream_of_events(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    old = agent.events.publish("app.old")
    agent.events.publish("app.after")

    response = await client.get(f"/spade/api/events/stream?since={old.id}&kind=app")
    assert response.headers["Content-Type"] == "text/event-stream"

    assert (await _read_event(response))["kind"] == "app.after"  # the missed one
    agent.events.publish("other.ignored")
    agent.events.publish("app.new", value=7)
    event = await _read_event(response)
    assert (event["kind"], event["data"]) == ("app.new", {"value": 7})

    agent.web.dashboard.api.close_streams()
    assert await asyncio.wait_for(response.content.read(), 2) == b""
    await agent.stop()


async def test_stream_resumes_from_last_event_id(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    seen = agent.events.publish("app.seen")
    agent.events.publish("app.missed")

    response = await client.get(
        "/spade/api/events/stream?since=0", headers={"Last-Event-ID": str(seen.id)}
    )

    assert (await _read_event(response))["kind"] == "app.missed"
    agent.web.dashboard.api.close_streams()
    await agent.stop()


async def test_stopping_the_web_server_ends_the_streams():
    from spade.web import unused_port

    import aiohttp

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    port = unused_port("localhost")
    await agent.web.start(port=port)
    async with aiohttp.ClientSession() as session:
        url = f"http://localhost:{port}/spade/api/events/stream"
        async with session.get(url) as response:
            await response.content.readline()
            # stop() would wait for the open request (60 s) if it did not end it
            await asyncio.wait_for(agent.stop(), 3)
    assert not agent.is_alive()


async def test_messages_filters(aiohttp_client, no_xmpp_send):
    agent, client = await _client(aiohttp_client)
    behaviour = Looping()
    agent.add_behaviour(behaviour, Template(metadata={"performative": "inform"}))
    inform = Message(sender="a@server", to="me@server", body="1", thread="t1")
    inform.set_metadata("performative", "inform")
    agent.dispatch(inform)
    agent.dispatch(Message(sender="b@server/res", to="me@server", body="2"))
    await agent.send(Message(to="a@server", body="3", thread="t1"))

    async def bodies(query):
        data = await (await client.get(f"/spade/api/messages?{query}")).json()
        return [e["data"]["message"]["body"] for e in data["events"]]

    assert await bodies("") == ["1", "2", "3"]
    assert await bodies("with=a@server") == ["1", "3"]
    assert await bodies("with=b@server") == ["2"]
    assert await bodies("thread=t1") == ["1", "3"]
    assert await bodies(f"behaviour={behaviour.id}") == ["1"]
    assert await bodies("limit=1") == ["3"]
    await agent.stop()


async def test_send_message(aiohttp_client, no_xmpp_send):
    agent, client = await _client(aiohttp_client)

    response = await client.post(
        "/spade/api/messages",
        json={
            "to": "friend@server",
            "body": "hello",
            "thread": "t",
            "metadata": {"performative": "request", "": "ignored"},
        },
    )

    assert response.status == 200
    msg = no_xmpp_send.call_args.args[0]
    assert (str(msg.to), msg.body, msg.thread) == ("friend@server", "hello", "t")
    assert msg.metadata == {"performative": "request"}
    (event,) = agent.events.list(kinds=["message.sent"])
    assert event.message is msg
    await agent.stop()


async def test_actions_only_accept_json_of_the_same_site(aiohttp_client, no_xmpp_send):
    agent, client = await _client(aiohttp_client)
    url = "/spade/api/messages"
    message = {"to": "friend@server", "body": "x"}

    # a form (which any site can send) is not accepted
    response = await client.post(url, data=message)
    assert response.status == 415
    response = await client.post(
        url, json=message, headers={"Origin": "http://evil.example"}
    )
    assert response.status == 403
    response = await client.post(
        url, data="not json", headers={"Content-Type": "application/json"}
    )
    assert response.status == 400
    response = await client.post(url, json={"to": "no-jid", "body": "x"})
    assert response.status == 400
    no_xmpp_send.assert_not_called()

    host = f"http://{client.server.host}:{client.server.port}"
    response = await client.post(url, json=message, headers={"Origin": host})
    assert response.status == 200
    await agent.stop()


async def test_send_message_needs_the_agent_started(aiohttp_client):
    agent = Agent("jid@server", "password")
    agent.web.setup_routes()
    client = await aiohttp_client(agent.web.app)

    response = await client.post(
        "/spade/api/messages", json={"to": "friend@server", "body": "x"}
    )

    assert response.status == 409
    await agent.stop()


async def test_behaviours(aiohttp_client):
    class Once(OneShotBehaviour):
        """Runs once."""

        async def run(self):
            self.exit_code = "bye"

    agent, client = await _client(aiohttp_client)
    looping = Looping()
    once = Once()
    agent.add_behaviour(looping, Template(metadata={"performative": "inform"}))
    agent.add_behaviour(once)
    await once.join(timeout=2)

    data = await (await client.get("/spade/api/behaviours")).json()
    running, ended = data["behaviours"]
    assert running["id"] == looping.id
    assert running["status"] == "running"
    assert running["kind"] == "CyclicBehaviour"
    assert running["doc"] == "Loops forever."
    assert running["template"] == "performative=inform"
    # an ended behaviour is no longer in the agent, but it is still shown
    assert (ended["id"], ended["status"], ended["exit_code"]) == (
        once.id,
        "done",
        "bye",
    )

    data = await (await client.get(f"/spade/api/behaviours/{once.id}")).json()
    assert data["behaviour"]["class"] == "Once"
    assert [e["kind"] for e in data["events"]] == [
        "behaviour.added",
        "behaviour.started",
        "behaviour.ended",
    ]
    response = await client.get(f"/spade/behaviours/{once.id}/")
    assert response.status == 200
    await agent.stop()


async def test_kill_behaviour(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    looping = Looping()
    agent.add_behaviour(looping)

    response = await client.post(f"/spade/api/behaviours/{looping.id}/kill", json={})
    assert response.status == 200
    assert looping.is_killed()

    response = await client.post("/spade/api/behaviours/999999/kill", json={})
    assert response.status == 404
    assert (await client.get("/spade/api/behaviours/999999")).status == 404
    assert (await client.get("/spade/behaviours/999999/")).status == 404
    await agent.stop()


async def test_fsm_behaviour(aiohttp_client):
    class Wait(State):
        """Waits."""

        async def run(self):
            await asyncio.sleep(10)

    fsm = FSMBehaviour()
    fsm.add_state("A", Wait(), initial=True)
    fsm.add_state("B", Wait())
    fsm.add_transition("A", "B")
    fsm.add_transition("B", "A")
    fsm.add_transition("B", "C")  # a state that does not exist
    agent, client = await _client(aiohttp_client)
    agent.add_behaviour(fsm)

    data = await (await client.get(f"/spade/api/behaviours/{fsm.id}")).json()

    info = data["behaviour"]["fsm"]
    assert info["current"] == "A" and info["initial"] == "A"
    assert info["transitions"] == [["A", "B"], ["B", "A"], ["B", "C"]]
    assert [(s["name"], s["final"], s["doc"]) for s in info["states"]] == [
        ("A", False, "Waits."),
        ("B", False, "Waits."),
    ]
    assert info["unknown"] == ["C"]
    await agent.stop()


async def test_contacts_and_their_actions(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    agent.client.send_presence = Mock()
    request = Presence()
    request["from"] = JID("asker@server")
    request["type"] = "subscribe"
    agent.presence.handle_subscription(request)

    data = await (await client.get("/spade/api/contacts")).json()
    (contact,) = data["contacts"]
    assert (contact["jid"], contact["pending"]) == ("asker@server", True)

    for action, ptype in (
        ("approve", "subscribed"),
        ("reject", "unsubscribed"),
        ("subscribe", "subscribe"),
        ("unsubscribe", "unsubscribe"),
    ):
        url = f"/spade/api/contacts/asker@server/{action}"
        response = await client.post(url, json={})
        assert response.status == 200, action
        agent.client.send_presence.assert_called_with(pto="asker@server", ptype=ptype)

    response = await client.post("/spade/api/contacts/asker@server/block", json={})
    assert response.status == 404
    response = await client.post("/spade/api/contacts/server/subscribe", json={})
    assert response.status == 400
    await agent.stop()


async def test_set_presence(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    agent.client.send_presence = Mock()

    response = await client.post(
        "/spade/api/presence",
        json={"available": True, "show": "dnd", "status": "busy", "priority": 3},
    )
    presence = (await response.json())["presence"]
    assert presence == {
        "type": "available",
        "show": "dnd",
        "status": "busy",
        "priority": 3,
    }

    response = await client.post("/spade/api/presence", json={"show": "sleeping"})
    assert response.status == 400

    response = await client.post("/spade/api/presence", json={"available": False})
    assert (await response.json())["presence"]["type"] == "unavailable"
    await agent.stop()


async def test_static_files_are_served(aiohttp_client):
    agent, client = await _client(aiohttp_client, MockedAgentFactory())

    for path in ("js/app.js", "spade.css", "icons.svg", "vendor/preact-htm.module.js"):
        response = await client.get(f"/spade/static/{path}")
        assert response.status == 200, path
    await agent.stop()


def test_template_summary():
    inform = Template(metadata={"performative": "inform"})
    sender = Template(sender="a@server", thread="t")

    assert template_summary(Template()) == "any message"
    assert template_summary(inform) == "performative=inform"
    assert template_summary(sender) == "sender=a@server AND thread=t"
    assert template_summary(inform | sender) == (
        "performative=inform OR sender=a@server AND thread=t"
    )
    assert template_summary((inform | sender) & ~inform) == (
        "(performative=inform OR sender=a@server AND thread=t) AND NOT performative=inform"
    )


async def test_logs_of_the_agent(aiohttp_client):
    import logging

    from spade import logs

    agent, client = await _client(aiohttp_client)
    agent.events.publish(logs.LOG, level="INFO", levelno=20, logger="x", text="a")
    agent.events.publish(logs.LOG, level="ERROR", levelno=40, logger="x", text="b")

    data = await (await client.get("/spade/api/logs")).json()
    assert [e["data"]["text"] for e in data["events"]] == ["a", "b"]
    assert data["level"] == logging.getLevelName(
        logging.getLogger().getEffectiveLevel()
    )
    data = await (await client.get("/spade/api/logs?level=warning")).json()
    assert [e["data"]["text"] for e in data["events"]] == ["b"]
    assert (await client.get("/spade/api/logs?level=loud")).status == 400

    response = await client.get("/spade/logs/")
    assert response.status == 200
    assert '"page": "logs"' in await response.text()
    await agent.stop()


async def test_the_pages_have_the_address_of_the_traces(aiohttp_client, monkeypatch):
    monkeypatch.setenv("SPADE_TRACE_URL", "http://jaeger/trace/{trace_id}")
    agent, client = await _client(aiohttp_client)
    text = await (await client.get("/spade/")).text()
    assert '"trace_url": "http://jaeger/trace/{trace_id}"' in text
    agent.web.dashboard.trace_url = "http://tempo/{trace_id}"
    text = await (await client.get("/spade/")).text()
    assert '"trace_url": "http://tempo/{trace_id}"' in text
    await agent.stop()


async def test_actions_need_a_json_object(aiohttp_client, no_xmpp_send):
    agent, client = await _client(aiohttp_client)
    url = "/spade/api/messages"

    response = await client.post(url, json=["friend@server", "x"])
    assert response.status == 400
    assert "object" in (await response.json())["error"]
    response = await client.post(
        url, json={"to": "friend@server", "body": "x", "metadata": ["inform"]}
    )
    assert response.status == 400
    assert "metadata" in (await response.json())["error"]
    no_xmpp_send.assert_not_called()
    await agent.stop()


async def test_stop_the_agent_from_the_web(aiohttp_client):
    agent, client = await _client(aiohttp_client)

    response = await client.post("/spade/api/agent/stop", json={})

    assert response.status == 200
    assert await response.json() == {"stopping": True}
    for _ in range(100):
        if not agent.is_alive():
            break
        await asyncio.sleep(0.01)
    assert not agent.is_alive()


async def test_send_message_to_an_invalid_jid(aiohttp_client, no_xmpp_send):
    agent, client = await _client(aiohttp_client)
    response = await client.post("/spade/api/messages", json={"to": "a b@server"})
    assert response.status == 400
    assert "nodeprep" in (await response.json())["error"]
    no_xmpp_send.assert_not_awaited()
    await agent.stop()


def test_the_filters_of_the_messages():
    from types import SimpleNamespace

    from spade.web.api import _message_of_behaviour, _message_with

    no_message = SimpleNamespace(message=None, data={})
    assert not _message_with(no_message, JID("friend@server"))
    sent = SimpleNamespace(message=None, data={"behaviour": {"id": 7}})
    received = SimpleNamespace(message=None, data={"behaviours": [{"id": 7}]})
    for event in (sent, received):
        assert _message_of_behaviour(event, 7)
        assert not _message_of_behaviour(event, 8)


async def test_a_quiet_stream_is_kept_alive(aiohttp_client):
    agent, client = await _client(aiohttp_client)
    with patch("spade.web.api.HEARTBEAT", 0.01):
        response = await client.get("/spade/api/events/stream")
        lines = set()
        while b": ping\n" not in lines:
            lines.add(await asyncio.wait_for(response.content.readline(), 2))
    agent.web.dashboard.api.close_streams()
    await agent.stop()


async def test_a_stream_whose_reader_left_is_closed(aiohttp_client):
    from spade.web.api import AgentAPI

    agent, client = await _client(aiohttp_client)
    api = agent.web.dashboard.api
    with patch.object(
        AgentAPI, "_write_event", AsyncMock(side_effect=ConnectionResetError)
    ):
        response = await client.get("/spade/api/events/stream")
        await asyncio.wait_for(response.content.readline(), 2)  # retry: ...
        assert len(api.streams) == 1
        agent.events.publish("app.lost")
        assert await asyncio.wait_for(response.content.read(), 2) == b"\n"
    assert not api.streams
    await agent.stop()
