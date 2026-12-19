import asyncio
import warnings
from collections import deque
import xml.etree.ElementTree as ET
from unittest.mock import Mock, patch

import pytest
from slixmpp import Presence

from spade.barrier import (
    AgentBarrier,
    COUNT,
    OPEN,
    REFERENCE,
    TREE,
    Barrier,
    BarrierBroken,
    BarrierError,
    BarrierPass,
    BarrierTimeout,
    SharedWait,
)
from spade.barrier_groups import (
    ACK,
    ARRIVE,
    CANCEL,
    JOIN,
    LEAVE,
    NAMESPACE,
    RELEASE,
    UNKNOWN,
    _Hub,
    hub_of,
)
import spade
from spade.behaviour import OneShotBehaviour
from spade.container import Container
from spade.presence import _is_barrier_presence
from spade.web.system import SystemMonitor

from .factories import MockedConnectedAgent

BOSS = "boss@localhost"


class Boss(MockedConnectedAgent):
    pass


class Worker(MockedConnectedAgent):
    pass


def group_presence(sender, name, kind, agents=(), **attrs):
    presence = Presence()
    presence["from"] = f"{sender}/resource"
    element = ET.Element(
        f"{{{NAMESPACE}}}barrier", {"name": name, "type": kind, **attrs}
    )
    for jid in agents:
        ET.SubElement(element, f"{{{NAMESPACE}}}agent", {"jid": jid})
    presence.append(element)
    return presence


class Network:
    """The barrier presences between the agents, as the XMPP server delivers them."""

    def __init__(self):
        self.agents = {}
        self.sent = []  # (from, to, name, type)
        self.lose = set()  # the types of the messages lost
        self.down = set()  # the agents that receive nothing

    def add(self, *agents):
        for agent in agents:
            self.agents[str(agent.jid.bare)] = agent

    def patch(self):
        network = self

        def send(hub, to, name, kind, attrs, agents=None):
            network.sent.append((hub.jid, to, name, kind))
            if kind in network.lose or to in network.down:
                return
            presence = group_presence(hub.jid, name, kind, agents or (), **attrs)
            target = network.agents.get(to)

            def deliver():
                if target is not None and target.is_alive() and target._barrier_hub:
                    target._barrier_hub.on_presence(presence)

            asyncio.get_running_loop().call_later(0.001, deliver)

        return patch.object(_Hub, "send", send)


@pytest.fixture
def network():
    network = Network()
    with network.patch():
        yield network


async def started(network, *agents):
    for agent in agents:
        network.add(agent)
        await agent.start(auto_register=False)
    return agents


async def stop(*agents):
    await asyncio.gather(*[agent.stop() for agent in agents])


def mine(behaviour, barrier):
    """The barrier as the agent of the behaviour sees it."""
    return AgentBarrier(behaviour.agent, barrier)


class Waiter(OneShotBehaviour):
    """Waits at a barrier; the result (or the error) is kept."""

    def __init__(self, barrier, timeout=5, join=False):
        super().__init__()
        self.target = barrier
        self.timeout = timeout
        self.joins = join
        self.result = None
        self.error = None

    async def run(self):
        try:
            if self.joins:
                await mine(self, self.target).join(timeout=self.timeout)
            self.result = await mine(self, self.target).wait(timeout=self.timeout)
        except Exception as error:
            self.error = error


async def waiting(agent, barrier, **kwargs):
    behaviour = Waiter(barrier, **kwargs)
    agent.add_behaviour(behaviour)
    return behaviour


class Joiner(OneShotBehaviour):
    def __init__(self, barrier):
        super().__init__()
        self.target = barrier

    async def run(self):
        await mine(self, self.target).join(timeout=5)


async def joined(agent, barrier):
    behaviour = Joiner(barrier)
    agent.add_behaviour(behaviour)
    return behaviour


async def until(condition, timeout=2):
    """Waits until ``condition()`` holds: an agent asks again after a delay that
    doubles, and the timers of some systems (Windows) are coarse."""
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        assert asyncio.get_running_loop().time() < deadline, "it never happened"
        await asyncio.sleep(0.01)


async def done(*behaviours, timeout=3):
    await asyncio.wait_for(asyncio.gather(*[b.join() for b in behaviours]), timeout)


# The constructor


def test_the_kinds_of_barrier():
    boss = Boss(BOSS, "x")
    tree = Barrier("t", ["a@x", "b@x"])
    assert tree.mode == TREE and tree.coordinator is None
    count = Barrier("c", parties=3, coordinator=boss)
    assert (count.mode, count.parties, count.coordinator) == (COUNT, 3, BOSS)
    group = Barrier("g", coordinator=boss)
    assert group.mode == OPEN and group.parties is None
    reference = Barrier("c", coordinator=f"{BOSS}/resource")
    assert (reference.mode, reference.coordinator) == (REFERENCE, BOSS)
    assert repr(count) == f"Barrier('c', parties=3, coordinator={BOSS!r})"
    assert repr(group) == f"Barrier('g', coordinator={BOSS!r})"
    assert repr(reference) == f"Barrier('c', coordinator={BOSS!r})"
    assert hub_of(boss).hosted.keys() == {"c", "g"}


def test_a_behaviour_can_be_the_coordinator():
    boss = Boss(BOSS, "x")
    behaviour = Waiter(None)
    behaviour.set_agent(boss)
    barrier = Barrier("c", parties=2, coordinator=behaviour)
    assert barrier.coordinator == BOSS
    assert barrier._host is hub_of(boss).hosted["c"]


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({}, "participants, or a coordinator"),
        ({"parties": 3}, "needs a coordinator"),
        ({"parties": 3, "coordinator": BOSS}, "Only the coordinator"),
        ({"fanout": 4, "coordinator": BOSS}, "fanout"),
        ({"participants": ["a@x"], "coordinator": BOSS}, "is a tree"),
        ({"participants": ["a@x"], "parties": 2}, "is a tree"),
    ],
)
def test_the_wrong_barriers(kwargs, message):
    with pytest.raises(ValueError, match=message):
        Barrier("b", **kwargs)


@pytest.mark.parametrize("parties", [0, -1, 2.5, True, "3"])
def test_the_parties_are_a_positive_integer(parties):
    with pytest.raises(ValueError, match="positive integer"):
        Barrier("b", parties=parties, coordinator=Boss(BOSS, "x"))


def test_the_coordinator_is_an_agent_or_a_jid():
    with pytest.raises(TypeError, match="coordinator must be"):
        Barrier("b", coordinator=42)


def test_jids_is_deprecated():
    with pytest.warns(DeprecationWarning, match="participants"):
        barrier = Barrier("b", jids=["a@x"])
    assert barrier.jids == {"a@x"}


def test_an_agent_coordinates_a_name_once():
    boss = Boss(BOSS, "x")
    Barrier("b", coordinator=boss)
    with pytest.raises(ValueError, match="already coordinates"):
        Barrier("b", parties=2, coordinator=boss)


def test_only_the_coordinator_aborts():
    with pytest.raises(RuntimeError, match="Only the agent"):
        Barrier("b", coordinator=BOSS).abort()


def test_an_agent_starts_only_with_a_tree():
    with pytest.raises(ValueError, match="wait at it"):
        Barrier("b", coordinator=BOSS)._join(Worker("w@x", "x"))


def test_the_presences_of_the_barriers_are_not_of_contacts():
    assert _is_barrier_presence(group_presence(BOSS, "b", ACK))
    assert not _is_barrier_presence(Presence())


# By number


async def test_a_barrier_by_number_releases_each_batch(network):
    boss = Boss(BOSS, "x")
    batch = Barrier("batch", parties=3, coordinator=boss)
    workers = [Worker(f"w{i}@localhost", "x") for i in range(6)]
    await started(network, boss, *workers)
    reference = Barrier("batch", coordinator=BOSS)
    first = [await waiting(w, reference) for w in workers[:3]]
    await done(*first)
    results = [b.result for b in first]
    assert {r.generation for r in results} == {0}
    assert sorted(r.index for r in results) == [0, 1, 2]
    assert set(results[0].agents) == {f"w{i}@localhost" for i in range(3)}
    assert results[0].barrier == "batch"

    second = [await waiting(w, reference) for w in workers[3:]]
    await done(*second)
    assert {b.result.generation for b in second} == {1}
    host = batch._host
    assert host.generation == 2 and not host.waiting
    assert [h["agents"] for h in host.history] == [3, 3]
    assert host.history[0]["last"] in results[0].agents
    # the coordinator answers each one: an ack and a release
    kinds = [kind for sender, *_, kind in network.sent if sender == BOSS]
    assert kinds.count(ACK) == 6 and kinds.count(RELEASE) == 6
    assert hub_of(workers[0]).last[(BOSS, "batch")] == results[0]
    await stop(boss, *workers)


async def test_the_coordinator_waits_at_its_own_barrier(network):
    boss = Boss(BOSS, "x")
    worker = Worker("w@localhost", "x")
    await started(network, boss, worker)
    batch = Barrier("batch", parties=2, coordinator=boss)
    mine = await waiting(boss, batch)
    other = await waiting(worker, Barrier("batch", coordinator=BOSS))
    await done(mine, other)
    assert {mine.result.index, other.result.index} == {0, 1}
    # the coordinator tells itself nothing by the network
    assert not [s for s in network.sent if s[1] == BOSS and s[0] == BOSS]
    await stop(boss, worker)


async def test_the_agents_are_not_sent_past_a_hundred(network):
    boss = Boss(BOSS, "x")
    Barrier("batch", parties=2, coordinator=boss)
    workers = [Worker(f"w{i}@localhost", "x") for i in range(2)]
    await started(network, boss, *workers)
    with patch("spade.barrier_groups._AGENTS_SENT", 1):
        behaviours = [
            await waiting(w, Barrier("batch", coordinator=BOSS)) for w in workers
        ]
        await done(*behaviours)
    assert [b.result.agents for b in behaviours] == [None, None]
    await stop(boss, *workers)


async def test_two_behaviours_of_an_agent_arrive_once(network):
    boss = Boss(BOSS, "x")
    Barrier("batch", parties=2, coordinator=boss)
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    reference = Barrier("batch", coordinator=BOSS)
    one, two = await waiting(a, reference), await waiting(a, reference)
    await asyncio.sleep(0.05)
    assert not one.is_done()  # a alone is one agent: it waits for another
    three = await waiting(b, reference)
    await done(one, two, three)
    assert one.result == two.result
    await stop(boss, a, b)


async def test_the_agents_wait_for_a_coordinator_that_starts_later(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(a, Barrier("late", coordinator=BOSS, retry=0.01))
    await asyncio.sleep(0.05)
    assert hub_of(a).waits[(BOSS, "late")].state == "unanswered"
    boss = Boss(BOSS, "x")
    await started(network, boss)
    await until(lambda: hub_of(a).waits[(BOSS, "late")].state == "unknown")
    Barrier("late", parties=1, coordinator=boss)
    await done(behaviour)
    assert behaviour.result.generation == 0
    await stop(a, boss)


@pytest.mark.parametrize(
    "boss_running, hosted, message",
    [
        (False, False, "did not answer"),
        (True, False, "has no barrier 'b'"),
        (True, True, "not released in time"),
    ],
)
async def test_the_timeout_says_why(network, boss_running, hosted, message):
    a = Worker("a@localhost", "x")
    await started(network, a)
    boss = Boss(BOSS, "x")
    if hosted:
        Barrier("b", parties=2, coordinator=boss)
    if boss_running:
        await started(network, boss)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS), timeout=0.2)
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierTimeout)
    assert message in str(behaviour.error)
    assert behaviour.error.missing == []
    await asyncio.sleep(0.01)
    if hosted:  # it no longer counts at the coordinator
        assert boss._barrier_hub.hosted["b"].waiting == {}
        assert (a.jid.bare, BOSS, "b", CANCEL) in [
            (s[0], s[1], s[2], s[3]) for s in network.sent
        ]
    assert (BOSS, "b") not in hub_of(a).waits
    await stop(a, boss)


async def test_a_timeout_only_gives_up_that_wait(network):
    boss = Boss(BOSS, "x")
    Barrier("b", parties=2, coordinator=boss)
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    reference = Barrier("b", coordinator=BOSS)
    short = await waiting(a, reference, timeout=0.1)
    long = await waiting(a, reference, timeout=5)
    await done(short)
    assert isinstance(short.error, BarrierTimeout)
    assert not long.is_done()  # the other behaviour of a still waits
    other = await waiting(b, reference)
    await done(long, other)
    assert long.result.generation == 0
    assert a.is_alive()
    await stop(boss, a, b)


async def test_a_lost_release_is_sent_again(network):
    boss = Boss(BOSS, "x")
    Barrier("b", parties=1, coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    network.lose = {RELEASE}
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS, retry=0.01))
    await asyncio.sleep(0.1)
    assert not behaviour.is_done()
    network.lose = set()
    await done(behaviour)
    assert behaviour.result.generation == 0
    assert boss._barrier_hub.hosted["b"].generation == 1  # released once
    await stop(boss, a)


async def test_the_coordinator_counts_an_agent_once(network):
    boss = Boss(BOSS, "x")
    barrier = Barrier("b", parties=2, coordinator=boss)
    await started(network, boss)
    host = barrier._host
    host.on_message("a@x", ARRIVE, {"wid": "1"})
    host.on_message("a@x", ARRIVE, {"wid": "2"})  # it waits again (e.g. restarted)
    assert host.waiting == {"a@x": "2"}
    host.on_message("a@x", CANCEL, {"wid": "1"})  # of the old wait: ignored
    assert host.waiting == {"a@x": "2"}
    host.on_message("a@x", CANCEL, {"wid": "2"})
    assert host.waiting == {} and host.started_at is None
    await stop(boss)


async def test_abort(network):
    boss = Boss(BOSS, "x")
    barrier = Barrier("b", parties=3, coordinator=boss)
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    reference = Barrier("b", coordinator=BOSS)
    behaviours = [await waiting(a, reference), await waiting(b, reference)]
    await asyncio.sleep(0.05)
    barrier.abort()
    await done(*behaviours)
    assert all(isinstance(x.error, BarrierBroken) for x in behaviours)
    [past] = barrier._host.history
    assert past["aborted"] and past["agents"] == 2
    barrier.abort()  # nobody waits: nothing to tell
    assert len(barrier._host.history) == 1
    # it goes on: the next ones wait for a new batch
    again = [await waiting(w, reference) for w in (a, b, boss)]
    await done(*again)
    assert {x.result.generation for x in again} == {0}
    await stop(boss, a, b)


async def test_an_agent_that_stops_leaves_its_barriers(network):
    boss = Boss(BOSS, "x")
    barrier = Barrier("b", parties=2, coordinator=boss)
    group = Barrier("g", coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS))
    await done(await joined(a, Barrier("g", coordinator=BOSS)))
    await asyncio.sleep(0.05)
    assert barrier._host.waiting and group._host.members == {"a@localhost"}
    await a.stop()
    await asyncio.sleep(0.01)
    assert isinstance(behaviour.error, BarrierError)
    assert "stopped" in str(behaviour.error)
    assert barrier._host.waiting == {}
    assert group._host.members == set()
    await stop(boss)


class Patient(OneShotBehaviour):
    """Waits at a barrier without catching its errors."""

    def __init__(self, barrier):
        super().__init__()
        self.target = barrier

    async def run(self):
        await mine(self, self.target).wait()


async def test_a_behaviour_waiting_when_its_agent_stops_ends_quietly(network, caplog):
    boss = Boss(BOSS, "x")
    Barrier("b", parties=2, coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    behaviour = Patient(Barrier("b", coordinator=BOSS))
    a.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    with caplog.at_level("ERROR"):
        await a.stop()
    assert not [r for r in caplog.records if r.levelname == "ERROR"]
    assert behaviour.is_killed() and behaviour.exit_code == 0
    await stop(boss)


async def test_a_barrier_error_of_a_live_agent_is_an_error(network, caplog):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = Patient(Barrier("t", ["a@localhost", "b@localhost"]))
    with patch.object(AgentBarrier, "wait", side_effect=BarrierError("t", "refused")):
        with caplog.at_level("ERROR"):
            a.add_behaviour(behaviour)
            await done(behaviour)
    assert isinstance(behaviour.exit_code, BarrierError)
    assert any("Exception running behaviour" in r.message for r in caplog.records)
    await stop(a)


async def test_a_join_fails_when_the_agent_stops(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(a, Barrier("g", coordinator=BOSS), join=True)
    await asyncio.sleep(0.02)
    await a.stop()
    await done(behaviour)
    assert "stopped" in str(behaviour.error)


async def test_a_coordinator_that_stops_forgets_who_waits(network):
    boss = Boss(BOSS, "x")
    barrier = Barrier("b", parties=2, coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS, retry=0.01))
    await asyncio.sleep(0.05)
    await boss.stop()
    assert barrier._host.waiting == {}
    # its setup() makes the barrier again: it replaces the one of before
    Barrier("b", parties=1, coordinator=boss)
    await boss.start(auto_register=False)
    await done(behaviour)
    assert behaviour.result.generation == 0
    await stop(boss, a)


async def test_an_agent_that_disconnects_no_longer_waits(network):
    boss = Boss(BOSS, "x")
    barrier = Barrier("b", parties=3, coordinator=boss)
    group = Barrier("g", coordinator=boss)
    await started(network, boss)
    hub = boss._barrier_hub
    barrier._host.on_message("a@x", ARRIVE, {"wid": "1"})
    group._host.on_message("c@x", JOIN, {})
    hub.on_unavailable(group_presence("a@x", "", ""))
    hub.on_unavailable(group_presence("c@x", "", ""))
    hub.on_unavailable(group_presence("z@x", "", ""))  # it knows nothing of it
    assert barrier._host.waiting == {} and group._host.members == set()
    await stop(boss)


async def test_a_waiting_agent_asks_again_when_its_coordinator_disconnects(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS, retry=10))
    await asyncio.sleep(0.02)
    before = len(network.sent)
    hub_of(a).on_unavailable(group_presence(BOSS, "", ""))
    hub_of(a).on_unavailable(group_presence("other@x", "", ""))
    await asyncio.sleep(0.02)
    assert len(network.sent) == before + 1  # at once, not in 10 s
    await a.stop()
    await done(behaviour)


async def test_the_presences_that_are_not_of_barriers_are_ignored(network):
    boss = Boss(BOSS, "x")
    await started(network, boss)
    hub = boss._barrier_hub = hub_of(boss)
    hub.on_presence(Presence())
    # a coordinator does not answer a cancel or a leave of a barrier it does not have
    hub.on_presence(group_presence("a@localhost", "none", CANCEL, wid="1"))
    hub.on_presence(group_presence("a@localhost", "none", LEAVE))
    assert network.sent == []
    hub.on_presence(group_presence("a@localhost", "none", ARRIVE, wid="1"))
    assert network.sent == [(BOSS, "a@localhost", "none", UNKNOWN)]
    # answers to no wait of this agent
    hub.on_presence(group_presence("x@localhost", "none", RELEASE, wid="1"))
    await stop(boss)


async def test_an_answer_to_an_older_wait_is_ignored(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS))
    await asyncio.sleep(0.01)
    hub_of(a).on_presence(group_presence(BOSS, "b", RELEASE, wid="old"))
    await asyncio.sleep(0.01)
    assert not behaviour.is_done()
    hub_of(a).on_presence(
        group_presence(BOSS, "b", "refused", wid=hub_of(a).waits[(BOSS, "b")].wid)
    )
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierError)
    assert "refused" in str(behaviour.error)
    await stop(a)


async def test_a_hub_without_a_client():
    a = Worker("a@localhost", "x")
    hub = hub_of(a)
    hub.attach()  # not started: nothing to listen to
    hub.send(BOSS, "b", ARRIVE, {})  # not connected: it will tell it again
    hub.detach()
    assert hub._client is None


async def test_a_join_of_a_tree_is_an_error(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(a, Barrier("t", ["a@localhost"]), join=True)
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierError)
    assert "open group" in str(behaviour.error)
    await stop(a)


# Open groups


async def test_an_open_group_waits_for_its_members(network):
    boss = Boss(BOSS, "x")
    group = Barrier("g", coordinator=boss)
    a, b, c = (Worker(f"{n}@localhost", "x") for n in "abc")
    await started(network, boss, a, b, c)
    reference = Barrier("g", coordinator=BOSS)
    await done(await joined(a, reference))
    first = await waiting(c, reference, join=True)  # c joins and waits
    await asyncio.sleep(0.05)
    assert not first.is_done()  # it waits for a
    # b joins while a and c wait: they wait for it too
    await done(await joined(b, reference))
    second = await waiting(a, reference)
    await asyncio.sleep(0.05)
    assert not first.is_done()
    third = await waiting(b, reference)
    await done(first, second, third)
    assert first.result.generation == 0
    assert group._host.members == {"a@localhost", "b@localhost", "c@localhost"}
    assert group._host.history[0]["joined"] == [
        "a@localhost",
        "c@localhost",
        "b@localhost",
    ]
    await c.stop()  # it leaves the group
    await asyncio.sleep(0.01)
    c = Worker("c2@localhost", "x")
    await started(network, c)

    # c2 joins; it leaves while a and b wait: then they are released
    await done(await joined(c, reference))
    again = [await waiting(w, reference) for w in (a, b)]

    class Leave(OneShotBehaviour):
        async def run(self):
            await mine(self, reference).join()  # already a member: nothing to do
            await asyncio.sleep(0.1)
            await mine(self, reference).leave()

    c.add_behaviour(Leave())
    await asyncio.sleep(0.05)
    assert not again[0].is_done()
    await done(*again)
    assert group._host.history[-1]["joined"] == ["c2@localhost"]
    assert group._host.history[-1]["left"] == ["c@localhost", "c2@localhost"]
    await stop(boss, a, b, c)


async def test_a_member_of_a_group_waits_again_and_again(network):
    boss = Boss(BOSS, "x")
    Barrier("g", coordinator=boss)
    agents = [Worker(f"w{i}@localhost", "x") for i in range(3)]
    await started(network, boss, *agents)
    reference = Barrier("g", coordinator=BOSS)
    generations = []

    class Loop(OneShotBehaviour):
        async def run(self):
            group = mine(self, reference)
            await group.join()
            for _ in range(4):
                generations.append((await group.wait()).generation)

    behaviours = [Loop() for _ in agents]
    for agent, behaviour in zip(agents, behaviours):
        agent.add_behaviour(behaviour)
    await done(*behaviours)
    assert sorted(generations) == [0] * 3 + [1] * 3 + [2] * 3 + [3] * 3
    await stop(boss, *agents)


async def test_an_agent_must_join_a_group_to_wait_at_it(network):
    boss = Boss(BOSS, "x")
    Barrier("g", coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    behaviour = await waiting(a, Barrier("g", coordinator=BOSS))
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierError)
    assert "not a member" in str(behaviour.error)
    await stop(boss, a)


async def test_a_barrier_by_number_has_no_members(network):
    boss = Boss(BOSS, "x")
    Barrier("b", parties=2, coordinator=boss)
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    behaviour = await waiting(a, Barrier("b", coordinator=BOSS), join=True)
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierError)
    assert "not an open group" in str(behaviour.error)
    await stop(boss, a)


async def test_a_join_that_gets_no_answer(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    behaviour = await waiting(
        a, Barrier("g", coordinator=BOSS, retry=0.01), join=True, timeout=0.1
    )
    await done(behaviour)
    assert isinstance(behaviour.error, BarrierTimeout)
    assert "did not answer" in str(behaviour.error)
    assert not hub_of(a)._joining
    await stop(a)


async def test_a_join_of_a_group_not_there_yet(network):
    boss = Boss(BOSS, "x")
    a = Worker("a@localhost", "x")
    await started(network, boss, a)
    reference = Barrier("g", coordinator=BOSS, retry=0.01)
    behaviour = await waiting(a, reference, join=True)
    await until(lambda: getattr(hub_of(a)._joining.get((BOSS, "g")), "unknown", False))
    Barrier("g", coordinator=boss)
    await until(lambda: (BOSS, "g") in hub_of(a).joined)
    # alone in the group: it passes at once
    await done(behaviour)
    assert behaviour.result.generation == 0
    await stop(boss, a)


async def test_leave_while_joining(network):
    a = Worker("a@localhost", "x")
    await started(network, a)
    reference = Barrier("g", coordinator=BOSS, retry=0.01)
    behaviour = await waiting(a, reference, join=True)
    await asyncio.sleep(0.02)

    class Leave(OneShotBehaviour):
        async def run(self):
            await mine(self, reference).leave()

    leave = Leave()
    a.add_behaviour(leave)
    await done(behaviour, leave)
    assert "left the group" in str(behaviour.error)
    await stop(a)


async def test_the_members_wait_for_a_coordinator_that_starts_again(network):
    boss = Boss(BOSS, "x")
    group = Barrier("g", coordinator=boss)
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    reference = Barrier("g", coordinator=BOSS, retry=0.01)
    joins = [await waiting(w, reference, join=True) for w in (a, b)]
    await done(*joins)
    await boss.stop()
    # a new coordinator, which does not know its members: they tell it
    boss2 = Boss(BOSS, "x")
    Barrier("g", coordinator=boss2)
    await started(network, boss2)
    # it knows a member when it waits: a passes alone, then b waits for a
    first = await waiting(a, reference)
    await done(first)
    assert boss2._barrier_hub.hosted["g"].members == {"a@localhost"}
    waits = [await waiting(w, reference) for w in (b, a)]
    await done(*waits)
    assert boss2._barrier_hub.hosted["g"].members == {"a@localhost", "b@localhost"}
    assert [w.result.generation for w in waits] == [1, 1]
    assert group._host.members == {"a@localhost", "b@localhost"}
    await stop(boss2, a, b)


# The rounds of a tree


async def test_the_agents_of_a_tree_wait_at_it_again_and_again():
    jids = [f"t{i}@localhost" for i in range(5)]
    tree = Barrier("tree", jids, fanout=2)
    tree._local = True  # all in this process: nothing is sent
    agents = [Worker(jid, "x") for jid in jids]
    for agent in agents:
        await agent.start(auto_register=False)
    seen = []

    class Loop(OneShotBehaviour):
        async def run(self):
            for _ in range(5):
                seen.append(await mine(self, tree).wait())

    behaviours = [Loop() for _ in agents]
    for agent, behaviour in zip(agents, behaviours):
        agent.add_behaviour(behaviour)
    await done(*behaviours)
    assert sorted(p.generation for p in seen) == sorted(list(range(5)) * 5)
    assert seen[0].agents == tuple(jids) and seen[0].index is None
    assert tree.round == 5
    assert sorted(tree._rounds) == [3, 4, 5]  # the old rounds are forgotten
    assert hub_of(agents[0]).trees == {"tree": tree}
    await stop(*agents)


async def test_a_tree_waits_for_all_its_agents():
    jids = ["a@localhost", "b@localhost"]
    tree = Barrier("tree", jids, timeout=0.1)
    tree._local = True
    a, b = Worker(jids[0], "x"), Worker(jids[1], "x")
    await a.start(auto_register=False)
    await b.start(auto_register=False)
    late = await waiting(a, tree, timeout=None)  # the timeout of the barrier
    await done(late)
    assert isinstance(late.error, BarrierTimeout)
    assert late.error.missing == ["b@localhost"]
    assert a.is_alive()
    # it waits for the same round again: b arrives this time
    again, other = await waiting(a, tree), await waiting(b, tree)
    await done(again, other)
    assert again.result.generation == other.result.generation == 0
    await stop(a, b)


async def test_an_agent_not_in_a_tree_does_not_wait_at_it():
    a = Worker("a@localhost", "x")
    await a.start(auto_register=False)
    behaviour = await waiting(a, Barrier("tree", ["b@localhost"]))
    await done(behaviour)
    assert isinstance(behaviour.error, ValueError)
    await stop(a)


async def test_the_rounds_of_a_tree_leave_when_the_agent_stops():
    tree = Barrier("tree", ["a@localhost", "b@localhost"])
    tree._local = True
    a = Worker("a@localhost", "x")
    await a.start(auto_register=False)
    behaviour = await waiting(a, tree)
    await asyncio.sleep(0.01)
    assert tree._rounds[1]._participants
    await asyncio.wait_for(a.stop(), 1)  # the wait ends at once: nothing cancelled
    assert not tree._rounds[1]._participants
    assert behaviour.is_done()
    assert isinstance(behaviour.error, BarrierError)
    assert "stopped" in str(behaviour.error)
    assert "a@localhost" not in tree._pending
    assert tree._round_of["a@localhost"] == 0  # back: it never got past round 1


# SharedWait


async def test_a_shared_wait_given_up_by_all_its_waiters():
    left = Mock()
    shared = SharedWait(left, lambda: BarrierTimeout("b", [], "late"))
    one = asyncio.ensure_future(shared.wait(5))
    two = asyncio.ensure_future(shared.wait(0.01))
    with pytest.raises(BarrierTimeout):
        await two
    left.assert_not_called()  # another one still waits
    one.cancel()
    with pytest.raises(asyncio.CancelledError):
        await one
    left.assert_called_once()


async def test_a_shared_wait_released_while_it_times_out():
    shared = SharedWait(Mock(), lambda: BarrierTimeout("b", [], "late"))
    result = BarrierPass("b", 0, 0, None)

    async def resolved_then_timeout(awaitable, timeout):
        awaitable.cancel()
        shared.resolve(result)
        raise TimeoutError

    with patch("spade.barrier.asyncio.wait_for", resolved_then_timeout):
        assert await shared.wait(1) == result
    shared.resolve(result)  # twice: nothing happens
    shared.fail(BarrierError("b", "x"))


def test_barrier_pass_is_a_value():
    assert BarrierPass("b", 1, 2, ("a",)) == BarrierPass("b", 1, 2, ("a",))


async def test_an_agent_waits_at_a_barrier_of_its_own_that_it_does_not_have(network):
    boss = Boss(BOSS, "x")
    await started(network, boss)
    behaviour = await waiting(boss, Barrier("none", coordinator=BOSS), timeout=0.1)
    await done(behaviour)
    assert "has no barrier 'none'" in str(behaviour.error)
    assert network.sent == []
    await stop(boss)


async def test_a_member_that_leaves_while_it_waits(network):
    boss = Boss(BOSS, "x")
    group = Barrier("g", coordinator=boss)
    await started(network, boss)
    host = group._host
    for jid in ("a@x", "b@x"):
        host.on_message(jid, JOIN, {})
    host.on_message("a@x", ARRIVE, {"wid": "1"})
    host.on_message("a@x", LEAVE, {})
    assert host.waiting == {} and host.members == {"b@x"}
    host.on_message("a@x", LEAVE, {})  # not a member: nothing changes
    assert host.history == deque()
    await stop(boss)


async def test_the_presences_of_a_hub():
    agent = Worker("a@localhost", "x")
    hub = hub_of(agent)
    client = Mock()
    agent.client = client
    hub.attach()
    client.add_event_handler.assert_any_call("presence_available", hub.on_presence)
    hub.send(BOSS, "b", RELEASE, {"wid": "1"}, ["x@y", "z@y"])
    presence = client.make_presence.return_value
    client.make_presence.assert_called_once_with(pto=BOSS)
    [element] = presence.append.call_args.args
    assert element.tag == f"{{{NAMESPACE}}}barrier"
    assert element.attrib == {"name": "b", "type": RELEASE, "wid": "1"}
    assert [a.get("jid") for a in element] == ["x@y", "z@y"]
    presence.send.assert_called_once()
    hub.attach()  # the same client: nothing changes
    assert client.add_event_handler.call_count == 2
    hub.detach()
    client.del_event_handler.assert_any_call("presence_available", hub.on_presence)


# The web interface


async def test_the_web_interface_shows_the_barriers_with_a_coordinator(network):
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    boss = Boss(BOSS, "x")
    Barrier("batch", parties=3, coordinator=boss, timeout=30)
    group = Barrier("g", coordinator=boss)
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    reference = Barrier("batch", coordinator=BOSS)
    await done(await joined(a, Barrier("g", coordinator=BOSS)))
    await done(await joined(b, Barrier("g", coordinator=BOSS)))
    waits = [await waiting(w, Barrier("g", coordinator=BOSS)) for w in (a, b)]
    await done(*waits)
    first = await waiting(a, reference)
    await asyncio.sleep(0.05)
    group._host.on_message("c@far", JOIN, {})
    group._host.on_message("a@localhost", ARRIVE, {"wid": "9"})

    infos = {(i["mode"], i["name"]): i for i in monitor.barriers()}
    count = infos[(COUNT, "batch")]
    assert count["parties"] == 3 and count["arrived"] == 1 and count["needed"] == 3
    assert count["waiting"][0]["jid"] == "a@localhost"
    assert count["waiting"][0]["local"] and count["generation"] == 0
    assert count["timeout"] == 30 and count["history"] == []
    assert count["started_at"] is not None
    with patch("spade.web.system._WAITING_SHOWN", 0):
        assert monitor.barriers()[0]["waiting_more"] == 1
    opened = infos[(OPEN, "g")]
    assert opened["coordinator"] == BOSS and opened["generation"] == 1
    members = {m["jid"]: m for m in opened["members"]}
    assert members["a@localhost"]["arrived"] and not members["c@far"]["arrived"]
    assert not members["c@far"]["local"]
    assert opened["joined"] == ["c@far"]
    [past] = opened["history"]
    assert past["agents"] == 2 and past["seconds"] >= 0
    assert past["members"] == ["a@localhost", "b@localhost"]
    # the coordinator is of this process: no reference is shown
    assert (REFERENCE, "batch") not in infos

    # an agent of another process waits at a barrier of this one
    del monitor.agents[BOSS]
    infos = {(i["mode"], i["name"]): i for i in monitor.barriers()}
    ref = infos[(REFERENCE, "batch")]
    assert ref["coordinator"] == BOSS
    parties = {p["jid"]: p for p in ref["parties"]}
    assert parties["a@localhost"]["state"] == "counted"
    assert parties["a@localhost"]["since"] is not None
    assert parties["a@localhost"]["last"] is None
    group_ref = infos[(REFERENCE, "g")]
    assert {p["jid"]: p["state"] for p in group_ref["parties"]} == {
        "a@localhost": "idle",
        "b@localhost": "idle",
    }
    assert group_ref["parties"][0]["member"]
    assert group_ref["parties"][0]["last"]["generation"] == 0
    monitor.stop()
    first.kill()
    await stop(boss, a, b)


async def test_the_web_interface_shows_the_last_round_of_a_tree():
    Container().reset()
    monitor = SystemMonitor()
    monitor.start()
    jids = ["a@localhost", "b@localhost"]
    tree = Barrier("tree", jids, timeout=9)
    tree._local = True
    a, b = Worker(jids[0], "x"), Worker(jids[1], "x")
    await a.start(auto_register=False)
    await b.start(auto_register=False)
    await done(await waiting(a, tree), await waiting(b, tree))
    late = await waiting(a, tree)
    await asyncio.sleep(0.01)
    [info] = monitor.barriers()
    assert info["mode"] == TREE and info["name"] == "tree"
    assert info["round"] == 2 and info["timeout"] == 9
    parties = {p["jid"]: p["state"] for p in info["parties"]}
    assert parties == {"a@localhost": "waiting", "b@localhost": "missing"}
    monitor.stop()
    late.kill()
    await stop(a, b)


# The barriers of an agent: agent.barrier() and self.barrier() in a behaviour


def test_an_agent_gets_its_barriers():
    boss = Boss(BOSS, "x")
    batch = boss.barrier("batch", parties=3, timeout=7)
    assert isinstance(batch, AgentBarrier)
    assert (batch.name, batch.mode, batch.parties) == ("batch", COUNT, 3)
    assert batch.coordinator == BOSS and batch.participants == frozenset()
    assert batch._barrier.timeout == 7
    assert (
        repr(batch) == f"<Barrier('batch', parties=3, coordinator={BOSS!r}) of {BOSS}>"
    )
    group = boss.barrier("phase")
    assert group.mode == OPEN and group.parties is None
    other = boss.barrier("x", coordinator="jefe@localhost/r")
    assert (other.mode, other.coordinator) == (REFERENCE, "jefe@localhost")
    tree = boss.barrier("market-gets", participants=[BOSS, "a@x"], fanout=4)
    assert tree.mode == TREE and tree.participants == {BOSS, "a@x"}
    assert tree._barrier.fanout == 4
    # asking again gives the same barrier
    assert boss.barrier("batch", parties=3)._barrier is batch._barrier
    assert boss.barrier("phase")._barrier is group._barrier
    with pytest.raises(ValueError, match="already coordinates"):
        boss.barrier("batch", parties=4)
    with pytest.raises(ValueError, match="already coordinates"):
        boss.barrier("phase", parties=2)


def test_a_behaviour_gets_the_barriers_of_its_agent():
    boss = Boss(BOSS, "x")
    behaviour = Waiter(None)
    behaviour.set_agent(boss)
    batch = behaviour.barrier("batch", parties=2)
    assert batch.agent is boss and batch.coordinator == BOSS
    assert boss.barrier("batch", parties=2)._barrier is batch._barrier


@pytest.mark.parametrize(
    "args, kwargs, error, message",
    [
        (("",), {}, ValueError, "needs a name"),
        (("b", ["a@x"]), {"coordinator": BOSS}, ValueError, "no coordinator"),
        (("b", ["a@x"]), {"parties": 2}, ValueError, "no coordinator"),
        (("b",), {"fanout": 4}, ValueError, "fanout"),
        (
            ("b",),
            {"parties": 2, "coordinator": BOSS},
            ValueError,
            "Only the coordinator",
        ),
        (("b",), {"coordinator": 42}, TypeError, "coordinator is the JID"),
        (("b",), {"parties": 0}, ValueError, "positive integer"),
    ],
)
def test_the_wrong_barriers_of_an_agent(args, kwargs, error, message):
    with pytest.raises(error, match=message):
        Boss(BOSS, "x").barrier(*args, **kwargs)


def test_the_agents_of_a_process_share_a_tree():
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    jids = ["a@localhost", "b@localhost"]
    one = a.barrier("shared-tree", participants=jids)
    two = b.barrier("shared-tree", participants=reversed(jids))
    assert one._barrier is two._barrier
    with pytest.raises(ValueError, match="other participants"):
        a.barrier("shared-tree", participants=["a@localhost"])
    with pytest.raises(ValueError, match="other participants"):
        a.barrier("shared-tree", participants=jids, fanout=3)


async def test_only_the_agents_of_a_group_join_it():
    boss = Boss(BOSS, "x")
    for barrier in (
        boss.barrier("batch", parties=2),
        boss.barrier("t-join", participants=[BOSS]),
    ):
        with pytest.raises(BarrierError, match="open group"):
            await barrier.join()
        with pytest.raises(BarrierError, match="open group"):
            await barrier.leave()


async def test_the_agents_wait_at_the_barriers_of_an_agent(network):
    boss = Boss(BOSS, "x")
    a, b = Worker("a@localhost", "x"), Worker("b@localhost", "x")
    await started(network, boss, a, b)
    results = []

    class Work(OneShotBehaviour):
        async def run(self):
            group = self.barrier("phase", coordinator=BOSS)
            await group.join()
            batch = self.barrier("batch", coordinator=BOSS)
            results.append(await batch.wait(timeout=2))
            results.append(await group.wait(timeout=2))
            await group.leave()

    batch = boss.barrier("batch", parties=2)
    group = boss.barrier("phase")
    behaviours = [Work(), Work()]
    a.add_behaviour(behaviours[0])
    b.add_behaviour(behaviours[1])
    await done(*behaviours)
    assert sorted((r.barrier, r.generation) for r in results) == [
        ("batch", 0),
        ("batch", 0),
        ("phase", 0),
        ("phase", 0),
    ]
    await asyncio.sleep(0.01)
    assert group._barrier._host.members == set()
    batch.abort()  # nobody waits: nothing happens
    await stop(boss, a, b)


async def test_the_agents_of_a_tree_wait_with_their_barrier():
    jids = ["ta@localhost", "tb@localhost"]
    agents = [Worker(jid, "x") for jid in jids]
    await spade.start_agents(agents, barrier="tree-rounds")
    seen = []

    class Loop(OneShotBehaviour):
        async def run(self):
            # the barrier of start_agents: they wait at it again
            market = self.barrier("tree-rounds", participants=jids)
            for _ in range(3):
                seen.append((await market.wait()).generation)

    behaviours = [Loop() for _ in agents]
    for agent, behaviour in zip(agents, behaviours):
        agent.add_behaviour(behaviour)
    await done(*behaviours)
    assert sorted(seen) == [0, 0, 1, 1, 2, 2]
    await stop(*agents)


async def test_start_agents_with_a_named_barrier_of_several_processes(network):
    jids = ["sa@localhost", "sb@localhost"]
    here = Worker(jids[0], "x")
    starting = asyncio.ensure_future(
        spade.start_agents([here], barrier="two-processes", participants=jids)
    )
    await asyncio.sleep(0.05)
    assert not starting.done()  # it waits for sb, of another process
    barrier = here._barrier
    assert barrier.name == "two-processes" and not barrier._local
    barrier._release()  # sb arrived (the tree tells it)
    await asyncio.wait_for(starting, 1)
    await here.stop()


async def test_start_agents_with_a_named_barrier_times_out():
    agent = Worker("st@localhost", "x")
    with pytest.raises(BarrierTimeout):
        await spade.start_agents(
            [agent],
            barrier="never",
            participants=["st@localhost", "nobody@localhost"],
            timeout=0.05,
        )


async def test_an_agent_starts_at_a_barrier_without_waiting():
    jids = ["s1@localhost", "s2@localhost"]
    one, two = Worker(jids[0], "x"), Worker(jids[1], "x")
    market = one.barrier("start-here", participants=jids)
    market._barrier._local = True
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # no DeprecationWarning
        await one.start(barrier=market, auto_register=False)
    assert one.is_alive() and one.waiting_at_barrier  # it returned at once
    await two.start(barrier=two.barrier("start-here", participants=jids))
    assert not one.waiting_at_barrier and not two.waiting_at_barrier
    await stop(one, two)


async def test_an_agent_starts_only_at_a_barrier_of_participants():
    agent = Worker("s3@localhost", "x")
    for barrier in (agent.barrier("count", parties=2), agent.barrier("group")):
        with pytest.raises(ValueError, match="barrier of participants"):
            await agent.start(barrier=barrier)
    assert not agent.is_alive()


async def test_the_barriers_of_spade_4_3_still_work():
    agent = Worker("old@localhost", "x")
    barrier = Barrier("old", ["old@localhost"])
    barrier._local = True
    await agent.start(barrier=barrier, auto_register=False)
    with pytest.warns(DeprecationWarning, match="start_agents"):
        await asyncio.wait_for(barrier.wait(), 1)
    await agent.stop()
