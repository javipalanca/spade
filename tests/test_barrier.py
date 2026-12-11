import asyncio
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch

import pytest
from slixmpp import Presence

import spade
from spade.barrier import NAMESPACE, Barrier, BarrierTimeout, _Participant
from spade.behaviour import OneShotBehaviour
from spade.message import Message

from .factories import MockedConnectedAgent


class Recorder(OneShotBehaviour):
    def __init__(self):
        super().__init__()
        self.ran = asyncio.Event()

    async def run(self):
        self.ran.set()


class Talker(MockedConnectedAgent):
    async def setup(self):
        self.recorder = Recorder()
        self.add_behaviour(self.recorder)


@pytest.fixture
def sent():
    """The barrier presences sent: (from, to, answer)."""
    sent = []

    def send(participant, to, answer=False):
        sent.append((participant.jid, to, answer))

    with patch.object(_Participant, "send", send):
        yield sent


def barrier_presence(sender, name="market", answer=False):
    presence = Presence()
    presence["from"] = f"{sender}/resource"
    presence["to"] = "a@localhost"
    attributes = ' answer="true"' if answer else ""
    presence.append(
        ET.fromstring(f'<barrier xmlns="{NAMESPACE}" name="{name}"{attributes}/>')
    )
    return presence


def test_a_barrier_needs_a_name_and_agents():
    with pytest.raises(ValueError):
        Barrier("", ["a@localhost"])
    with pytest.raises(ValueError):
        Barrier("market", [])
    barrier = Barrier("market", ["a@localhost/r1", "b@localhost"])
    assert barrier.jids == {"a@localhost", "b@localhost"}
    assert barrier.missing == {"a@localhost", "b@localhost"}


async def test_the_behaviours_wait_for_everybody(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    b = Talker("b@localhost", "x")

    await a.start(barrier=barrier)
    await asyncio.sleep(0.05)
    assert a.waiting_at_barrier
    assert not a.recorder.is_running and not a.recorder.ran.is_set()
    assert barrier.missing == {"b@localhost"}
    assert ("a@localhost", "b@localhost", False) in sent  # it tells b

    # a behaviour added while it waits also waits
    later = Recorder()
    a.add_behaviour(later)
    assert not later.is_running

    await b.start(barrier=barrier)
    await asyncio.wait_for(barrier.wait(), 1)
    await asyncio.wait_for(a.recorder.ran.wait(), 1)
    await asyncio.wait_for(b.recorder.ran.wait(), 1)
    await asyncio.wait_for(later.ran.wait(), 1)
    assert not a.waiting_at_barrier and barrier.released

    kinds = [e.kind for e in a.events.list(kinds=["barrier"])]
    assert kinds == [
        "barrier.waiting",
        "barrier.arrived",
        "barrier.arrived",
        "barrier.released",
    ]
    released = a.events.list(kinds=["barrier.released"])[0]
    assert released.data["barrier"] == "market"
    await a.stop()
    await b.stop()


async def test_an_agent_of_another_process_arrives_by_presence(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    participant = a._barrier_participant

    participant.on_presence(barrier_presence("other@localhost"))  # not of the barrier
    participant.on_presence(barrier_presence("b@localhost", name="other"))
    assert barrier.missing == {"b@localhost"}

    participant.on_presence(barrier_presence("b@localhost"))
    # a answers, so that b hears it too
    assert ("a@localhost", "b@localhost", True) in sent
    await asyncio.wait_for(a.recorder.ran.wait(), 1)

    # it answers only once, and never to an answer
    sent.clear()
    participant.on_presence(barrier_presence("b@localhost"))
    participant.on_presence(barrier_presence("b@localhost", answer=True))
    assert sent == []
    await a.stop()


async def test_an_answer_is_not_answered(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    sent.clear()
    a._barrier_participant.on_presence(barrier_presence("b@localhost", answer=True))
    assert not [s for s in sent if s[2]]
    assert barrier.released
    await a.stop()


async def test_the_timeout_stops_the_agents(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"], timeout=0.2, retry=0.05)
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)

    with pytest.raises(BarrierTimeout) as error:
        await asyncio.wait_for(barrier.wait(), 2)

    assert error.value.missing == ["b@localhost"]
    assert "b@localhost" in str(error.value)
    for _ in range(50):
        if not a.is_alive():
            break
        await asyncio.sleep(0.02)
    assert not a.is_alive()
    assert not a.recorder.ran.is_set()
    assert [e.kind for e in a.events.list(kinds=["barrier.timeout"])] == [
        "barrier.timeout"
    ]
    # it kept telling b
    assert len([s for s in sent if s[1] == "b@localhost"]) >= 2


async def test_an_agent_not_in_the_barrier(sent):
    barrier = Barrier("market", ["b@localhost"])
    a = Talker("a@localhost", "x")
    with pytest.raises(ValueError):
        await a.start(barrier=barrier)
    assert not a.is_alive()


async def test_start_agents_with_a_barrier(sent):
    agents = [Talker(f"t{i}@localhost", "x") for i in range(3)]
    await spade.start_agents(agents, barrier=True)
    for agent in agents:
        assert agent.recorder.is_running or agent.recorder.ran.is_set()
        await asyncio.wait_for(agent.recorder.ran.wait(), 1)
        await agent.stop()


async def test_start_agents_stops_the_others_if_one_fails(sent):
    good = Talker("good@localhost", "x")
    bad = Talker("bad@localhost", "x")
    bad._async_connect.side_effect = RuntimeError("no server")
    with pytest.raises(RuntimeError):
        await spade.start_agents([good, bad], barrier=True)
    assert not good.is_alive()
    assert not good.recorder.ran.is_set()


async def test_without_barrier_nothing_changes():
    agent = Talker("solo@localhost", "x")
    await spade.start_agents([agent])
    await asyncio.wait_for(agent.recorder.ran.wait(), 1)
    assert not agent.waiting_at_barrier
    await agent.stop()


async def test_an_agent_at_a_barrier_is_not_a_contact(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    a.presence.handle_presence(barrier_presence("b@localhost"))
    assert "b@localhost" not in a.presence.get_contacts()
    await a.stop()


async def test_the_presence_that_tells_it_is_at_the_barrier():
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    made = []

    def make_presence(pto):
        presence = Presence(sto=pto)
        made.append(presence)
        return presence

    a.client = Mock(make_presence=make_presence)
    participant = _Participant(barrier, a)

    with patch.object(Presence, "send") as send:
        participant.send("b@localhost")  # not started yet: nothing is sent
        assert made == []
        with patch.object(a, "is_alive", return_value=True):
            participant.send("b@localhost")
            participant.send("b@localhost", answer=True)

    assert send.call_count == 2
    elements = [p.xml.find(f"{{{NAMESPACE}}}barrier") for p in made]
    assert [str(p["to"]) for p in made] == ["b@localhost", "b@localhost"]
    assert [e.get("name") for e in elements] == ["market", "market"]
    assert [e.get("answer") for e in elements] == [None, "true"]
    assert made[0]["type"] == "available"  # a directed presence, not a subscription


async def test_an_agent_already_started_cannot_wait_at_a_barrier():
    a = Talker("a@localhost", "x")
    await a.start()
    with pytest.raises(RuntimeError):
        await a.start(barrier=Barrier("market", ["a@localhost"]))
    await a.stop()


async def test_two_agents_with_the_same_jid_at_a_barrier(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    first, second = Talker("a@localhost", "x"), Talker("a@localhost", "x")
    await first.start(barrier=barrier)

    with pytest.raises(RuntimeError):
        await second.start(barrier=barrier)

    assert not second.is_alive()
    assert first.waiting_at_barrier
    await first.stop()


async def test_the_timeout_does_not_stop_the_agents_once_released(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"], timeout=0.1, retry=0.02)
    a, b = Talker("a@localhost", "x"), Talker("b@localhost", "x")
    await a.start(barrier=barrier)
    await b.start(barrier=barrier)
    await asyncio.wait_for(barrier.wait(), 1)
    await asyncio.sleep(0.2)  # longer than the timeout

    assert a.is_alive() and b.is_alive()
    assert not barrier.timed_out
    assert (
        repr(barrier)
        == "Barrier('market', ['a@localhost', 'b@localhost'], arrived=2/2)"
    )
    await a.stop()
    await b.stop()


async def test_the_messages_that_arrive_while_waiting_are_not_lost(sent):
    class Listener(MockedConnectedAgent):
        async def setup(self):
            self.inbox = Inbox()
            self.add_behaviour(self.inbox)

    class Inbox(OneShotBehaviour):
        async def run(self):
            self.msg = await self.receive(timeout=1)

    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Listener("a@localhost", "x")
    await a.start(barrier=barrier)
    # b, in another process, is released first and talks to a at once
    a.dispatch(Message(sender="b@localhost", to="a@localhost", body="hello"))
    a._barrier_participant.on_presence(barrier_presence("b@localhost"))

    await asyncio.wait_for(a.inbox.join(), 2)
    assert a.inbox.msg is not None and a.inbox.msg.body == "hello"
    await a.stop()
