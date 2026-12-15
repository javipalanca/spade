import asyncio
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch

import pytest
from slixmpp import Presence

import spade
from spade.barrier import (
    NAMESPACE,
    READY,
    RELEASE,
    WAITING,
    Barrier,
    BarrierTimeout,
    _Participant,
)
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
    """The barrier presences sent: (from, to, type)."""
    sent = []

    def send(participant, to, kind):
        if not participant.barrier._local:
            sent.append((participant.jid, to, kind))

    with patch.object(_Participant, "send", send):
        yield sent


def barrier_presence(sender, name="market", kind=READY, fanout=None):
    presence = Presence()
    presence["from"] = f"{sender}/resource"
    presence["to"] = "a@localhost"
    attributes = f' type="{kind}"' if kind is not None else ""
    if fanout is not None:
        attributes += f' fanout="{fanout}"'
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
    # a is the root of the tree and b its child: a tells b that it waits for it
    assert sent == [("a@localhost", "b@localhost", WAITING)]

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
    # both share the barrier: they send nothing to each other
    assert sent == [("a@localhost", "b@localhost", WAITING)]

    kinds = [e.kind for e in a.events.list(kinds=["barrier"])]
    assert kinds == ["barrier.waiting", "barrier.arrived", "barrier.released"]
    released = a.events.list(kinds=["barrier.released"])[0]
    assert released.data == {"barrier": "market", "parties": 2}
    arrived = b.events.list(kinds=["barrier.arrived"])[0]
    assert arrived.data == {
        "barrier": "market",
        "jid": "b@localhost",
        "arrived": 2,
        "missing": 0,
    }
    await a.stop()
    await b.stop()


async def test_an_agent_of_another_process_arrives_by_presence(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    participant = a._barrier_participant

    participant.on_presence(barrier_presence("other@localhost"))  # not of the barrier
    participant.on_presence(barrier_presence("b@localhost", name="other"))
    participant.on_presence(barrier_presence("b@localhost", kind="unknown"))
    participant.on_presence(barrier_presence("b@localhost", kind=None))  # old SPADE
    assert barrier.missing == {"b@localhost"}

    sent.clear()
    participant.on_presence(barrier_presence("b@localhost"))  # b is ready
    # a, the root, releases its child b
    assert sent == [("a@localhost", "b@localhost", RELEASE)]
    await asyncio.wait_for(a.recorder.ran.wait(), 1)
    assert barrier.released and barrier.missing == set()

    # b did not hear it: it tells a again, and a releases it again
    sent.clear()
    participant.on_presence(barrier_presence("b@localhost"))
    assert sent == [("a@localhost", "b@localhost", RELEASE)]
    await a.stop()


async def test_a_child_released_by_its_parent(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost", "c@localhost"], fanout=2)
    b = Talker("b@localhost", "x")
    await b.start(barrier=barrier)
    # b is a leaf: it is ready at once and tells its parent a
    assert sent == [("b@localhost", "a@localhost", READY)]
    assert barrier.missing == {"a@localhost", "c@localhost"}

    # a arrives after: it asks its children, and b tells it again
    sent.clear()
    b._barrier_participant.on_presence(barrier_presence("a@localhost", kind=WAITING))
    assert sent == [("b@localhost", "a@localhost", READY)]
    # c is not the parent of b: b does not answer it
    sent.clear()
    b._barrier_participant.on_presence(barrier_presence("c@localhost", kind=WAITING))
    b._barrier_participant.on_presence(barrier_presence("c@localhost", kind=READY))
    assert sent == [] and not barrier.released

    b._barrier_participant.on_presence(barrier_presence("a@localhost", kind=RELEASE))
    await asyncio.wait_for(b.recorder.ran.wait(), 1)
    assert barrier.released and barrier.missing == set()
    assert sent == []  # b has no children
    await b.stop()


async def test_a_ready_agent_tells_its_parent_again(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"], retry=0.02)
    b = Talker("b@localhost", "x")
    await b.start(barrier=barrier)
    await asyncio.sleep(0.2)
    # it backs off: 0.02, 0.04, 0.08... after 0.2 s, it told a 3 or 4 times
    told = [s for s in sent if s == ("b@localhost", "a@localhost", READY)]
    assert 3 <= len(told) <= 5

    b._barrier_participant.on_presence(barrier_presence("a@localhost", kind=RELEASE))
    await asyncio.sleep(0.1)
    sent.clear()
    await asyncio.sleep(0.2)
    assert sent == []  # released: it stops telling
    await b.stop()


async def test_a_barrier_with_another_fanout_is_ignored(sent, caplog):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    participant = a._barrier_participant
    participant.on_presence(barrier_presence("b@localhost", fanout=4))
    participant.on_presence(barrier_presence("b@localhost", fanout=4))
    assert not barrier.released
    assert caplog.text.count("fanout") == 1  # it warns once
    participant.on_presence(barrier_presence("b@localhost", fanout=16))
    assert barrier.released
    await a.stop()


def test_the_tree_of_a_barrier():
    jids = [f"a{i:02}@localhost" for i in range(10)]
    barrier = Barrier("market", reversed(jids), fanout=3)
    assert barrier.parent("a00@localhost") is None
    assert barrier.children("a00@localhost") == jids[1:4]
    assert barrier.children("a01@localhost") == jids[4:7]
    assert barrier.children("a02@localhost") == jids[7:10]
    assert barrier.children("a03@localhost") == []
    assert [barrier.parent(jid) for jid in jids[1:]] == [jids[0]] * 3 + [
        jids[1]
    ] * 3 + [jids[2]] * 3
    assert list(barrier._below("a01@localhost")) == [jids[1], *jids[4:7]]
    assert list(barrier._below("a00@localhost")) == jids
    with pytest.raises(ValueError):
        Barrier("market", jids, fanout=1)


class Network:
    """Agents in several processes: each process has its own Barrier objects."""

    def __init__(self, lose=0):
        self.agents = {}  # jid -> agent
        self.sent = 0
        self.lose = lose  # the first messages are lost

    def patch(self):
        def send(participant, to, kind):
            self.send(participant, to, kind)

        return patch.object(_Participant, "send", send)

    def send(self, participant, to, kind):
        if participant.barrier._local:
            return
        self.sent += 1
        if self.sent <= self.lose:
            return
        presence = barrier_presence(
            participant.jid,
            name=participant.barrier.name,
            kind=kind,
            fanout=participant.barrier.fanout,
        )
        target = self.agents.get(to)

        def deliver():
            # as XMPP: lost if the agent is not at its barrier yet
            other = getattr(target, "_barrier_participant", None)
            if other is not None:
                other.on_presence(presence)

        asyncio.get_running_loop().call_later(0.001, deliver)


@pytest.mark.parametrize("processes", [1, 3, 1000])
async def test_a_thousand_agents_in_several_processes(processes):
    n = 1000
    jids = [f"agent{i}@localhost" for i in range(n)]
    network = Network()
    barriers = [Barrier("big", jids, timeout=30) for _ in range(processes)]
    agents = [Talker(jid, "x") for jid in jids]
    network.agents = {jid: agent for jid, agent in zip(jids, agents)}

    with network.patch():
        # they start in a random order, each in its process
        order = list(range(n))
        __import__("random").Random(3).shuffle(order)
        for i in order:
            await agents[i].start(barrier=barriers[i % processes])
        await asyncio.wait_for(
            asyncio.gather(*[barrier.wait() for barrier in barriers]), 10
        )

    assert all(barrier.released for barrier in barriers)
    # each agent tells its parent and releases its children, about 2N messages
    # (an agent that tells a parent not started yet tells it again)
    assert network.sent <= 4 * n
    if processes == 1:
        # they need no messages, but to the parents and children not started yet
        assert network.sent <= 2 * n
    for agent in agents:
        await asyncio.wait_for(agent.recorder.ran.wait(), 1)
    await asyncio.gather(*[agent.stop() for agent in agents])


async def test_the_lost_messages_are_sent_again():
    jids = [f"agent{i}@localhost" for i in range(50)]
    network = Network(lose=20)
    barriers = [Barrier("big", jids, retry=0.01, fanout=3) for _ in range(5)]
    agents = [Talker(jid, "x") for jid in jids]
    network.agents = dict(zip(jids, agents))
    with network.patch():
        for i, agent in enumerate(agents):
            await agent.start(barrier=barriers[i % 5])
        await asyncio.wait_for(asyncio.gather(*[b.wait() for b in barriers]), 5)
    await asyncio.gather(*[agent.stop() for agent in agents])


async def test_start_agents_sends_nothing(sent):
    agents = [Talker(f"t{i}@localhost", "x") for i in range(300)]
    await spade.start_agents(agents, barrier=True)
    assert sent == []
    await asyncio.gather(*[agent.stop() for agent in agents])


async def test_the_timeout_stops_the_agents(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"], timeout=0.2, retry=0.05)
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)

    with pytest.raises(BarrierTimeout) as error:
        await asyncio.wait_for(barrier.wait(), 2)

    assert error.value.missing == ["b@localhost"]
    assert "b@localhost" in str(error.value)
    assert barrier.timed_out
    for _ in range(50):
        if not a.is_alive():
            break
        await asyncio.sleep(0.02)
    assert not a.is_alive()
    assert not a.recorder.ran.is_set()
    [timeout] = a.events.list(kinds=["barrier.timeout"])
    assert timeout.data == {"barrier": "market", "missing": 1}


def test_the_message_of_a_timeout_with_many_agents():
    error = BarrierTimeout("big", [f"a{i:02}@localhost" for i in range(25)])
    assert len(error.missing) == 25
    assert str(error) == (
        "Barrier 'big': "
        + ", ".join(f"a{i:02}@localhost" for i in range(10))
        + " and 15 more did not arrive in time"
    )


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
        participant.send("b@localhost", READY)  # not started yet: nothing is sent
        assert made == []
        with patch.object(a, "is_alive", return_value=True):
            participant.send("b@localhost", READY)
            participant.send("b@localhost", RELEASE)
            barrier._local = True  # the barrier of start_agents sends nothing
            participant.send("b@localhost", RELEASE)

    assert send.call_count == 2
    elements = [p.xml.find(f"{{{NAMESPACE}}}barrier") for p in made]
    assert [str(p["to"]) for p in made] == ["b@localhost", "b@localhost"]
    assert [e.get("name") for e in elements] == ["market", "market"]
    assert [e.get("type") for e in elements] == [READY, RELEASE]
    assert [e.get("fanout") for e in elements] == ["16", "16"]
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


async def _stopped(agent):
    for _ in range(100):
        if not agent.is_alive():
            return True
        await asyncio.sleep(0.01)
    return False


async def test_an_agent_that_starts_again_after_the_release_begins_at_once(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost"])
    a, b = Talker("a@localhost", "x"), Talker("b@localhost", "x")
    await a.start(barrier=barrier)
    await b.start(barrier=barrier)
    await asyncio.wait_for(barrier.wait(), 1)
    await a.stop()

    again = Talker("a@localhost", "x")
    await again.start(barrier=barrier)
    await asyncio.wait_for(barrier.wait(), 1)
    await asyncio.wait_for(again.recorder.ran.wait(), 1)
    assert not again.waiting_at_barrier
    await again.stop()
    await b.stop()


async def test_an_agent_that_joins_after_the_timeout_stops_at_once(sent):
    barrier = Barrier("market", ["a@localhost", "b@localhost", "c@far"], timeout=0.05)
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    assert await _stopped(a)
    assert barrier.timed_out

    # b comes too late: it does not wait forever for an agent that will not come
    b = Talker("b@localhost", "x")
    await b.start(barrier=barrier)
    with pytest.raises(BarrierTimeout):
        await asyncio.wait_for(barrier.wait(), 1)
    assert await _stopped(b)
    assert not b.recorder.ran.is_set()
    [timeout] = b.events.list(kinds=["barrier.timeout"])
    assert timeout.data == {"barrier": "market", "missing": 2}  # b and c, then


async def test_an_agent_that_starts_again_tells_its_parent_again(sent):
    # the parent of b is of another process: it may have lost the first message
    barrier = Barrier("market", ["a@far", "b@localhost"])
    b = Talker("b@localhost", "x")
    await b.start(barrier=barrier)
    await b.stop()
    again = Talker("b@localhost", "x")
    await again.start(barrier=barrier)
    assert sent == [("b@localhost", "a@far", READY)] * 2
    await again.stop()


async def test_the_timeout_is_cancelled_when_every_agent_leaves(sent):
    barrier = Barrier("market", ["a@localhost", "b@far"], timeout=10)
    a = Talker("a@localhost", "x")
    await a.start(barrier=barrier)
    assert barrier._timer is not None
    await a.stop()
    assert barrier._timer is None and not barrier.timed_out
