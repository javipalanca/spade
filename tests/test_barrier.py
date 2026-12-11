import asyncio
import xml.etree.ElementTree as ET
from unittest.mock import patch

import pytest
from slixmpp import Presence

import spade
from spade.barrier import NAMESPACE, Barrier, BarrierTimeout, _Participant
from spade.behaviour import OneShotBehaviour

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
