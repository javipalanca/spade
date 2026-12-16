import asyncio
from unittest.mock import AsyncMock, Mock, patch

import pytest

from slixmpp import JID, Presence

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, FSMBehaviour, OneShotBehaviour, State
from spade.events import Event, EventBus, EventKind, message_to_dict
from spade.message import Message
from spade.template import Template

from .factories import MockedAgentFactory, MockedPresenceAgentFactory


def test_publish_and_list():
    bus = EventBus()
    first = bus.publish("app.one", value=1)
    second = bus.publish("app.two", value=2)

    assert (first.id, second.id) == (1, 2)
    assert bus.last_id == 2
    assert bus.list() == [first, second]
    assert bus.list(since=1) == [second]
    assert bus.list(limit=1) == [second]
    assert bus.list(limit=0) == []
    assert bus.list(where=lambda e: e.data["value"] == 1) == [first]


def test_kinds_match_by_prefix():
    bus = EventBus()
    sent = bus.publish("message.sent")
    bus.publish("messages.other")
    behaviour = bus.publish("behaviour.fsm.state")

    assert bus.list(kinds=["message"]) == [sent]
    assert bus.list(kinds=["behaviour.fsm"]) == [behaviour]
    assert bus.list(kinds=["message.sent", "behaviour"]) == [sent, behaviour]


def test_size_drops_the_oldest_but_counts_every_event():
    bus = EventBus(size=2)
    for i in range(5):
        bus.publish("app.tick", i=i)

    assert [e.data["i"] for e in bus.list()] == [3, 4]
    assert bus.counts["app.tick"] == 5
    bus.size = 1
    assert [e.data["i"] for e in bus.list()] == [4]
    bus.reset()
    assert len(bus) == 0 and bus.counts["app.tick"] == 0
    assert bus.publish("app.tick").id == 6  # the ids keep increasing


def test_each_family_keeps_its_last_events():
    bus = EventBus(size=2)
    bus.publish("message.sent", i=0)
    for i in range(1, 6):
        bus.publish("bdi.action", i=i)
    bus.publish("message.received", i=6)

    # many bdi events do not make the bus forget the messages
    assert [e.data["i"] for e in bus.list()] == [0, 4, 5, 6]
    assert [e.data["i"] for e in bus.list(kinds=["message"])] == [0, 6]
    assert [e.data["i"] for e in bus.list(kinds=["bdi", "message.sent"])] == [0, 4, 5]
    assert [e.data["i"] for e in bus.list(since=4, limit=1)] == [6]
    assert bus.list(kinds=["presence"]) == []
    assert len(bus) == 4
    assert [e.data["i"] for e in bus.list(each=1)] == [5, 6]
    assert [e.data["i"] for e in bus.list(each=1, kinds=["message.sent"])] == [0]


def test_event_to_dict_serializes_its_message():
    msg = Message(to="a@x", sender="b@x", body="hi", thread="t", metadata={"k": "v"})
    event = EventBus().publish(EventKind.MESSAGE_SENT, message=msg, behaviour=None)

    data = event.to_dict()

    assert data["kind"] == "message.sent"
    assert data["data"]["message"] == message_to_dict(msg)
    assert data["data"]["message"] == {
        "to": "a@x",
        "sender": "b@x",
        "body": "hi",
        "thread": "t",
        "metadata": {"k": "v"},
    }
    assert data["time"].endswith(event.time.astimezone().strftime("%z")[:3] + ":00")


def test_listeners_errors_do_not_break_publishing():
    bus = EventBus()
    seen = []
    bus.add_listener(lambda e: 1 / 0)
    bus.add_listener(seen.append)

    event = bus.publish("app.x")

    assert seen == [event]


async def test_subscription_receives_new_events_of_its_kinds():
    bus = EventBus()
    bus.publish("message.sent")  # before subscribing: not received

    with bus.subscribe(["presence"]) as subscription:
        bus.publish("message.sent")
        presence = bus.publish("presence.changed")
        assert await subscription.get(timeout=1) == presence
        assert await subscription.get(timeout=0.01) is None  # timeout

    assert subscription.closed
    assert await subscription.get() is None


async def test_subscription_as_async_iterator_ends_when_closed():
    bus = EventBus()
    subscription = bus.subscribe()
    events = [bus.publish("app.a"), bus.publish("app.b")]
    bus.close_subscriptions()

    received = [e async for e in subscription]

    assert received == events


async def test_slow_subscription_is_closed():
    bus = EventBus()
    subscription = bus.subscribe(maxsize=2)
    for _ in range(5):
        bus.publish("app.x")

    assert subscription.overflowed and subscription.closed
    assert subscription not in bus._subscriptions


def test_event_matches():
    event = Event(1, "behaviour.fsm.transition", {})
    assert event.matches(None)
    assert event.matches(["behaviour"])
    assert not event.matches(["behaviour.fsm.state", "message"])


# The events that SPADE publishes


@pytest.fixture(autouse=True)
def no_xmpp_send():
    """The messages are not sent (the agents are not connected)."""
    with patch("spade.container.Container.send", new=AsyncMock()) as send:
        yield send


async def test_messages_sent_received_and_unmatched():
    class Receiver(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(0.1)

    agent = MockedAgentFactory(jid="me@server")
    behaviour = Receiver()
    agent.add_behaviour(behaviour, Template(metadata={"performative": "inform"}))
    await agent.start(auto_register=False)

    inform = Message(sender="other@server", to="me@server", body="hello")
    inform.set_metadata("performative", "inform")
    agent.dispatch(inform)
    agent.dispatch(Message(sender="other@server", to="me@server", body="nobody"))
    await agent.send(Message(to="other@server", body="from the agent"))

    received, unmatched, sent = agent.events.list(kinds=["message"])
    assert received.kind == EventKind.MESSAGE_RECEIVED
    assert received.message is inform
    assert received.data["behaviours"] == [
        {"id": behaviour.id, "name": str(behaviour), "class": "Receiver"}
    ]
    assert unmatched.kind == EventKind.MESSAGE_UNMATCHED
    assert sent.kind == EventKind.MESSAGE_SENT
    assert sent.data["behaviour"] is None
    assert sent.message.sender == JID("me@server")
    assert agent.events.counts[EventKind.MESSAGE_RECEIVED] == 1
    await agent.stop()


async def test_behaviour_lifecycle_events():
    class Once(OneShotBehaviour):
        async def run(self):
            msg = Message(to="other@server", body="from the behaviour")
            await self.send(msg)
            self.exit_code = 42

    agent = MockedAgentFactory()
    behaviour = Once()
    agent.add_behaviour(behaviour)
    await agent.start(auto_register=False)
    await behaviour.join(timeout=2)

    kinds = [e.kind for e in agent.events.list(kinds=["behaviour", "message"])]
    assert kinds == [
        EventKind.BEHAVIOUR_ADDED,
        EventKind.BEHAVIOUR_STARTED,
        EventKind.MESSAGE_SENT,
        EventKind.BEHAVIOUR_ENDED,
    ]
    ended = agent.events.list(kinds=[EventKind.BEHAVIOUR_ENDED])[0]
    assert ended.data == {
        "behaviour": {"id": behaviour.id, "name": str(behaviour), "class": "Once"},
        "killed": False,
        "exit_code": 42,
    }
    sent = agent.events.list(kinds=[EventKind.MESSAGE_SENT])[0]
    assert sent.data["behaviour"]["id"] == behaviour.id
    assert behaviour.started_at is not None and behaviour.ended_at is not None
    await agent.stop()


def test_behaviours_have_unique_ids():
    class B(CyclicBehaviour):
        async def run(self):
            pass

    first, second = B(), B()
    assert str(first) == str(second)
    assert first.id != second.id


async def test_fsm_state_and_transition_events():
    class Sender(State):
        async def run(self):
            await self.send(Message(to="other@server", body="from a state"))
            self.set_next_state("END")

    class End(State):
        async def run(self):
            pass

    fsm = FSMBehaviour()
    fsm.add_state("START", Sender(), initial=True)
    fsm.add_state("END", End())
    fsm.add_transition("START", "END")
    agent = MockedAgentFactory()
    agent.add_behaviour(fsm)
    await agent.start(auto_register=False)
    await fsm.join(timeout=2)

    states = agent.events.list(kinds=[EventKind.FSM_STATE])
    assert [e.data["state"] for e in states] == ["START", "END"]
    (transition,) = agent.events.list(kinds=[EventKind.FSM_TRANSITION])
    assert (transition.data["source"], transition.data["dest"]) == ("START", "END")
    assert transition.data["behaviour"]["id"] == fsm.id
    # the messages of a state are of its FSM
    (sent,) = agent.events.list(kinds=[EventKind.MESSAGE_SENT])
    assert sent.data["behaviour"]["id"] == fsm.id
    assert sent.data["behaviour"]["state"] == "START"
    assert fsm.initial_state == "START"
    await agent.stop()


async def test_agent_started_and_stopped_events():
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    assert agent.started_at is not None
    await agent.stop()

    kinds = [e.kind for e in agent.events.list(kinds=["agent"])]
    assert kinds == [EventKind.AGENT_STARTED, EventKind.AGENT_STOPPED]


async def test_presence_events_and_pending_subscriptions():
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    agent.client.send_presence = Mock()

    presence = Presence()
    presence["from"] = JID("friend@server/home")
    presence["show"] = "away"
    presence["status"] = "out"
    agent.presence.handle_presence(presence)
    agent.presence.handle_presence(presence)  # the same again: no event

    (changed,) = agent.events.list(kinds=[EventKind.PRESENCE_CHANGED])
    assert changed.data == {
        "jid": "friend@server",
        "resource": "home",
        "type": "available",
        "show": "away",
        "status": "out",
        "priority": 0,
    }

    request = Presence()
    request["from"] = JID("asker@server")
    request["type"] = "subscribe"
    agent.presence.handle_subscription(request)
    assert agent.presence.pending_subscriptions == {"asker@server"}

    agent.presence.reject_subscription("asker@server")
    assert agent.presence.pending_subscriptions == set()
    agent.client.send_presence.assert_called_with(
        pto="asker@server", ptype="unsubscribed"
    )
    subscription = [
        (e.data["type"], e.data["direction"])
        for e in agent.events.list(kinds=[EventKind.SUBSCRIPTION])
    ]
    assert subscription == [("subscribe", "in"), ("unsubscribed", "out")]

    agent.presence.handle_subscription(request)
    agent.presence.approve_subscription("asker@server")
    assert agent.presence.pending_subscriptions == set()

    agent.presence.set_presence(status="busy")
    own = agent.events.list(kinds=[EventKind.PRESENCE_OWN])[-1]
    assert own.data["status"] == "busy"
    await agent.stop()


async def test_a_subscription_already_shared_is_not_pending():
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    agent.client.send_presence = Mock()
    request = Presence()
    request["from"] = JID("asker@server")
    request["type"] = "subscribe"
    agent.presence.handle_subscription(request)

    # the server approved it (e.g. slixmpp authorizes it automatically)
    item = Mock()
    item.get_jid.return_value = JID("asker@server")
    item.get = lambda key, default=None: {"subscription": "from"}.get(key, default)
    item.get_groups.return_value = []
    agent.presence.handle_roster_update({"roster": [item]})

    assert agent.presence.pending_subscriptions == set()
    agent.presence.handle_subscription(request)
    assert agent.presence.pending_subscriptions == set()
    await agent.stop()


async def test_application_events():
    agent = Agent("jid@server", "password")
    event = agent.events.publish("negotiation.decision", seller="s@x", price=3.5)
    assert agent.events.list(kinds=["negotiation"]) == [event]
    assert event.to_dict()["data"] == {"seller": "s@x", "price": 3.5}
    await agent.stop()


def test_the_repr_of_an_event():
    bus = EventBus()
    event = bus.publish("app.hello", who="me")
    assert repr(event) == f"Event({event.id}, 'app.hello', {{'who': 'me'}})"


async def test_a_closed_subscription_gives_no_more_events():
    bus = EventBus()
    subscription = bus.subscribe()
    subscription.close()
    assert await subscription.get(timeout=1) is None
    assert await subscription.get() is None  # also when the queue is empty
