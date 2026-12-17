"""Barriers with a coordinator: by number, and open groups.

An agent coordinates the barrier: it defines it, and it is the only one that knows
who waits there. The other agents refer to it by its name and the JID of the
coordinator; they need not know each other::

    # the coordinator (in its setup(), or in one of its behaviours)
    batch = self.barrier("batch", parties=50)   # by number
    phase = self.barrier("phase")               # an open group

    # any other agent
    batch = self.barrier("batch", coordinator="boss@localhost")
    result = await batch.wait(timeout=30)

**By number**, the coordinator releases the agents each time ``parties`` of them
have arrived, whoever they are, in batches: the next one to arrive starts the next
batch. **An open group** has members, who join it (``join()``) and leave it
(``leave()``) when they like; the coordinator releases them when all its
members have arrived. An agent that joins while some members wait is waited for
too.

The messages are directed presences with a
``<barrier xmlns="urn:spade:barrier:groups" name="..." type="..."/>`` element: an
agent that waits tells the coordinator that it arrived (``arrive``), the coordinator
answers that it counts it (``ack``) and, when the barrier is released, it tells
each one (``release``, with its index and, up to 100 agents, the JIDs of all of
them). An agent tells it again from time to time while it waits (the delay doubles
up to 32 times ``retry``): so a lost message, or a coordinator that starts again,
only delays the release. A coordinator that does not have that barrier (yet)
answers ``unknown``: the agent keeps trying, every second at most, until its
timeout. An agent that stops leaves the barriers it waits at and the groups it
joined.
"""

from __future__ import annotations

import asyncio
import itertools
import logging
import xml.etree.ElementTree as ET
from collections import deque
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from slixmpp import JID

from .barrier import (
    _AGENTS_SENT,
    BARRIER_ABORTED,
    BARRIER_ARRIVED,
    BARRIER_JOINED,
    BARRIER_LEFT,
    BARRIER_RELEASED,
    BARRIER_TIMEOUT,
    BARRIER_WAITING,
    COUNT,
    OPEN,
    Barrier,
    BarrierBroken,
    BarrierError,
    BarrierPass,
    BarrierTimeout,
    SharedWait,
)

if TYPE_CHECKING:  # pragma: no cover
    from .agent import Agent
    from .barrier import _Participant

logger = logging.getLogger("spade.barrier")

#: The XML namespace of the messages of the barriers with a coordinator
NAMESPACE = "urn:spade:barrier:groups"

# agent -> coordinator
ARRIVE = "arrive"  # it waits (wid: which wait; member="1": it joined the group)
CANCEL = "cancel"  # it no longer waits (wid)
JOIN = "join"  # it joins the open group
LEAVE = "leave"  # it leaves the open group
# coordinator -> agent
ACK = "ack"  # it counts the agent (wid)
JOINED = "joined"  # the agent is a member of the open group
RELEASE = "release"  # released (wid, generation, index, <agent jid=""/>...)
UNKNOWN = "unknown"  # the coordinator has no barrier with that name
REFUSED = "refused"  # the barrier does not take that (reason)
BROKEN = "broken"  # the coordinator aborted it (wid)

_TO_COORDINATOR = (ARRIVE, CANCEL, JOIN, LEAVE)

# how many past releases a coordinator remembers (for the web interface)
_HISTORY = 20


def _now() -> datetime:
    return datetime.now(timezone.utc)


def hub_of(agent: "Agent") -> "_Hub":
    """The barriers with a coordinator of an agent: those it coordinates or uses."""
    hub = agent._barrier_hub
    if hub is None:
        hub = agent._barrier_hub = _Hub(agent)
    return hub


class _Hub:
    """The barriers of an agent: those it coordinates and those it waits at."""

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.jid = str(JID(str(agent.jid)).bare)
        #: The barriers that it coordinates, by name
        self.hosted: dict[str, _Host] = {}
        #: Its waits at barriers of other agents, by (coordinator, name)
        self.waits: dict[tuple[str, str], _Wait] = {}
        #: The open groups that it joined, by (coordinator, name)
        self.joined: set[tuple[str, str]] = set()
        self._joining: dict[tuple[str, str], _Join] = {}
        #: The barriers with a coordinator that it used, for the web interface
        self.used: dict[tuple[str, str], Barrier] = {}
        #: Its rounds of trees (wait()), to leave them when it stops
        self.rounds: set[_Participant] = set()
        #: The trees it waited at with wait(), by name, for the web interface
        self.trees: dict[str, Barrier] = {}
        #: The last time each barrier of another agent released it
        self.last: dict[tuple[str, str], BarrierPass] = {}
        self.run = 0  # how many times the agent stopped
        self._client: Any = None
        self._ids = itertools.count(1)

    # Connection

    def attach(self) -> None:
        """Listens to the barrier messages of the client of the agent (connected)."""
        client = self.agent.client
        if client is None or client is self._client:
            return
        self.detach()
        client.add_event_handler("presence_available", self.on_presence)
        client.add_event_handler("presence_unavailable", self.on_unavailable)
        self._client = client

    def detach(self) -> None:
        if self._client is not None:
            self._client.del_event_handler("presence_available", self.on_presence)
            self._client.del_event_handler("presence_unavailable", self.on_unavailable)
            self._client = None

    def stop(self) -> None:
        """The agent stops: it leaves its barriers, and forgets who waits at its own."""
        for wait in list(self.waits.values()):
            wait.give_up(BarrierError(wait.barrier.name, f"{self.jid} stopped"))
        for join in list(self._joining.values()):
            join.fail(BarrierError(join.name, f"{self.jid} stopped"))
        for coordinator, name in list(self.joined):
            self.request(coordinator, name, LEAVE)
        self.joined.clear()
        for tree in self.trees.values():
            shared = tree._pending.get(self.jid)
            if shared is not None and not shared.future.done():
                # its behaviours waiting at a round of the tree end now
                shared.fail(BarrierError(tree.name, f"{self.jid} stopped"))
                shared.on_leave()
        for participant in list(self.rounds):
            participant.stop()
        self.rounds.clear()
        for host in self.hosted.values():
            host.reset()
        self.run += 1
        self.detach()

    # Messages

    def request(self, coordinator: str, name: str, kind: str, **attrs: str) -> None:
        """A message to a coordinator (itself: at once, without the network)."""
        if coordinator == self.jid:
            host = self.hosted.get(name)
            if host is None:
                self._later(coordinator, name, UNKNOWN, attrs, [])
            else:
                host.on_message(self.jid, kind, attrs)
        else:
            self.send(coordinator, name, kind, attrs)

    def reply(
        self,
        to: str,
        name: str,
        kind: str,
        attrs: dict[str, str],
        agents: list[str] | None = None,
    ) -> None:
        """A message of a coordinator to an agent (itself: soon, without the network)."""
        if to == self.jid:
            self._later(self.jid, name, kind, attrs, agents or [])
        else:
            self.send(to, name, kind, attrs, agents)

    def _later(
        self,
        sender: str,
        name: str,
        kind: str,
        attrs: dict[str, str],
        agents: list[str],
    ) -> None:
        asyncio.get_running_loop().call_soon(
            self.on_answer, sender, name, kind, attrs, agents
        )

    def send(
        self,
        to: str,
        name: str,
        kind: str,
        attrs: dict[str, str],
        agents: list[str] | None = None,
    ) -> None:
        client = self.agent.client
        if client is None or self._client is None:
            return  # not connected (it will tell it again)
        presence = client.make_presence(pto=to)
        element = ET.Element(
            f"{{{NAMESPACE}}}barrier", {"name": name, "type": kind, **attrs}
        )
        for jid in agents or ():
            ET.SubElement(element, f"{{{NAMESPACE}}}agent", {"jid": jid})
        presence.append(element)
        presence.send()

    def on_presence(self, presence: Any) -> None:
        element = presence.xml.find(f"{{{NAMESPACE}}}barrier")
        if element is None:
            return
        sender = presence["from"].bare
        name = element.get("name") or ""
        kind = element.get("type") or ""
        attrs = {k: v for k, v in element.attrib.items() if k not in ("name", "type")}
        if kind in _TO_COORDINATOR:
            host = self.hosted.get(name)
            if host is None:
                if kind != CANCEL and kind != LEAVE:
                    self.send(sender, name, UNKNOWN, {"wid": attrs.get("wid", "")})
            else:
                host.on_message(sender, kind, attrs)
        else:
            agents = [
                agent.get("jid", "")
                for agent in element.iterfind(f"{{{NAMESPACE}}}agent")
            ]
            self.on_answer(sender, name, kind, attrs, agents)

    def on_answer(
        self,
        coordinator: str,
        name: str,
        kind: str,
        attrs: dict[str, str],
        agents: list[str],
    ) -> None:
        key = (coordinator, name)
        if kind in (JOINED, UNKNOWN, REFUSED) and key in self._joining:
            join = self._joining[key]
            if attrs.get("wid", "") == "":  # an answer to the join, not to a wait
                join.on_answer(kind, attrs)
                return
        wait = self.waits.get(key)
        if wait is not None:
            wait.on_answer(kind, attrs, agents)

    def on_unavailable(self, presence: Any) -> None:
        """An agent disconnected (if the server tells those it sent presences to)."""
        sender = presence["from"].bare
        for host in self.hosted.values():
            host.gone(sender)
        for (coordinator, _), wait in list(self.waits.items()):
            if coordinator == sender:
                wait.wake()  # it tells it again at once, to see when it is back

    # What the behaviours do

    def host(self, barrier: Barrier) -> None:
        """The agent coordinates this barrier (``Barrier(..., coordinator=agent)``)."""
        previous = self.hosted.get(barrier.name)
        if previous is not None and previous.run == self.run:
            raise ValueError(
                f"{self.jid} already coordinates a barrier {barrier.name!r}"
            )
        # one of an earlier run of the agent (e.g. made by its setup()) is replaced
        host = _Host(self, barrier)
        if previous is not None:
            host.members = previous.members  # they still think they are members
        self.hosted[barrier.name] = host
        barrier._host = host
        self.attach()

    def _key(self, barrier: Barrier) -> tuple[str, str]:
        assert barrier.coordinator is not None  # AgentBarrier asks only for these
        key = (barrier.coordinator, barrier.name)
        self.used[key] = barrier
        return key

    async def arrive(self, barrier: Barrier, timeout: float | None) -> BarrierPass:
        self.attach()
        key = self._key(barrier)
        wait = self.waits.get(key)
        if wait is None:  # else another behaviour of the agent waits already
            wait = _Wait(self, barrier, key, str(next(self._ids)))
            self.waits[key] = wait
            wait.start()
        return await wait.shared.wait(barrier.timeout if timeout is None else timeout)

    async def join(self, barrier: Barrier, timeout: float | None) -> None:
        self.attach()
        key = self._key(barrier)
        if key in self.joined:
            return
        join = self._joining.get(key)
        if join is None:
            join = _Join(self, barrier, key)
            self._joining[key] = join
            join.start()
        if timeout is None:
            timeout = barrier.timeout
        try:
            await asyncio.wait_for(asyncio.shield(join.future), timeout)
        except TimeoutError:
            join.fail(join.timeout_error())
            raise join.timeout_error() from None
        self.joined.add(key)

    def leave(self, barrier: Barrier) -> None:
        key = self._key(barrier)
        join = self._joining.get(key)
        if join is not None:
            join.fail(BarrierError(barrier.name, "it left the group while joining it"))
        self.joined.discard(key)
        self.request(key[0], key[1], LEAVE)


class _Retrying:
    """Tells a coordinator something until it answers (every second at most)."""

    def __init__(self, hub: _Hub, barrier: Barrier, key: tuple[str, str]) -> None:
        self.hub = hub
        self.barrier = barrier
        self.key = key
        self.name = barrier.name
        self.task: asyncio.Task[None] | None = None
        self._wake = asyncio.Event()
        self.answered = False  # the coordinator answered (it has the barrier)
        self.unknown = False  # the coordinator answered that it does not have it

    def start(self) -> None:
        self.task = asyncio.get_running_loop().create_task(self._run())

    def stop(self) -> None:
        if self.task is not None and not self.task.done():
            self.task.cancel()

    def wake(self) -> None:
        self.answered = False
        self._wake.set()

    def done(self) -> bool:  # pragma: no cover - each subclass says when it is done
        raise NotImplementedError

    def tell(self) -> None:  # pragma: no cover
        raise NotImplementedError

    async def _run(self) -> None:
        retry = self.barrier.retry
        delay = retry
        while not self.done():
            self.tell()
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), delay)
            except TimeoutError:
                pass
            # it asks often until the coordinator counts it, seldom then
            delay = min(delay * 2, retry * 32 if self.answered else max(retry, 1.0))

    def timeout_error(self) -> BarrierTimeout:
        coordinator, name = self.key
        if self.unknown and not self.answered:
            message = f"{coordinator} has no barrier {name!r}"
        elif not self.answered:
            message = f"{coordinator} did not answer"
        else:
            message = "it was not released in time"
        return BarrierTimeout(name, [], message)


class _Wait(_Retrying):
    """An agent waits at a barrier of another agent (or of its own)."""

    def __init__(
        self, hub: _Hub, barrier: Barrier, key: tuple[str, str], wid: str
    ) -> None:
        super().__init__(hub, barrier, key)
        self.wid = wid
        self.since = _now()
        self.shared = SharedWait(self.leave, self.timeout_error)
        self.shared.future.add_done_callback(self._ended)
        hub.agent.events.publish(
            BARRIER_WAITING, barrier=barrier.name, coordinator=key[0]
        )

    def done(self) -> bool:
        return self.shared.future.done()

    def tell(self) -> None:
        attrs = {"wid": self.wid}
        if self.key in self.hub.joined:
            attrs["member"] = "1"
        self.hub.request(self.key[0], self.key[1], ARRIVE, **attrs)

    @property
    def state(self) -> str:
        """For the web interface: counted by the coordinator, or not yet."""
        if self.answered:
            return "counted"
        return "unknown" if self.unknown else "unanswered"

    def on_answer(self, kind: str, attrs: dict[str, str], agents: list[str]) -> None:
        if attrs.get("wid") != self.wid:
            return  # an answer to an earlier wait
        if kind == ACK:
            self.answered, self.unknown = True, False
        elif kind == UNKNOWN:
            self.answered, self.unknown = False, True
        elif kind == RELEASE:
            result = BarrierPass(
                self.name,
                int(attrs.get("generation", "0")),
                int(attrs.get("index", "0")),
                tuple(agents) if agents else None,
            )
            self.hub.last[self.key] = result
            self.hub.agent.events.publish(
                BARRIER_RELEASED,
                barrier=self.name,
                generation=result.generation,
                index=result.index,
            )
            self.shared.resolve(result)
        elif kind == BROKEN:
            self.shared.fail(BarrierBroken(self.name, "its coordinator aborted it"))
        elif kind == REFUSED:
            self.shared.fail(BarrierError(self.name, attrs.get("reason", "refused")))

    def leave(self) -> None:
        """Its last waiter gave up (timeout, or cancelled): it no longer waits."""
        self.hub.agent.events.publish(BARRIER_TIMEOUT, barrier=self.name, missing=0)
        self.hub.request(self.key[0], self.key[1], CANCEL, wid=self.wid)

    def give_up(self, error: Exception) -> None:
        if not self.done():
            self.hub.request(self.key[0], self.key[1], CANCEL, wid=self.wid)
        self.shared.fail(error)

    def _ended(self, future: asyncio.Future[BarrierPass]) -> None:
        self.stop()
        if self.hub.waits.get(self.key) is self:
            del self.hub.waits[self.key]


class _Join(_Retrying):
    """An agent joins an open group: it tells the coordinator until it answers."""

    def __init__(self, hub: _Hub, barrier: Barrier, key: tuple[str, str]) -> None:
        super().__init__(hub, barrier, key)
        self.future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
        self.future.add_done_callback(self._ended)

    def done(self) -> bool:
        return self.future.done()

    def tell(self) -> None:
        self.hub.request(self.key[0], self.key[1], JOIN)

    def on_answer(self, kind: str, attrs: dict[str, str]) -> None:
        if kind == JOINED:
            self.future.set_result(None)
        elif kind == UNKNOWN:
            self.unknown = True
        else:  # REFUSED
            self.fail(BarrierError(self.name, attrs.get("reason", "refused")))

    def fail(self, error: Exception) -> None:
        if not self.future.done():
            self.future.set_exception(error)
            self.future.exception()

    def _ended(self, future: asyncio.Future[None]) -> None:
        self.stop()
        if self.hub._joining.get(self.key) is self:
            del self.hub._joining[self.key]


class _Host:
    """A barrier that the agent coordinates: who waits, who are its members."""

    def __init__(self, hub: _Hub, barrier: Barrier) -> None:
        self.hub = hub
        self.barrier = barrier
        self.run = hub.run
        #: How many times it released its agents
        self.generation = 0
        #: The agents that wait, in the order they arrived: their wait id
        self.waiting: dict[str, str] = {}
        self.arrived_at: dict[str, datetime] = {}
        #: The members of an open group
        self.members: set[str] = set()
        # what each agent got at its last release: (its wait id, the release)
        self._released: dict[str, tuple[str, BarrierPass]] = {}
        #: The last releases: when, how long it took, who arrived last...
        self.history: deque[dict[str, Any]] = deque(maxlen=_HISTORY)
        self.started_at: datetime | None = None  # when the first one arrived
        self._joined: list[str] = []  # since the last release
        self._left: list[str] = []

    @property
    def name(self) -> str:
        return self.barrier.name

    def publish(self, kind: str, **data: Any) -> None:
        self.hub.agent.events.publish(kind, barrier=self.name, **data)

    def answer(
        self,
        jid: str,
        kind: str,
        wid: str = "",
        agents: list[str] | None = None,
        **attrs: str,
    ) -> None:
        if wid:
            attrs["wid"] = wid
        self.hub.reply(jid, self.name, kind, attrs, agents)

    def on_message(self, sender: str, kind: str, attrs: dict[str, str]) -> None:
        wid = attrs.get("wid", "")
        if kind == ARRIVE:
            self.arrive(sender, wid, attrs.get("member") == "1")
        elif kind == CANCEL:
            self.cancel(sender, wid)
        elif kind == JOIN:
            self.join(sender)
        else:  # LEAVE
            self.leave(sender)

    @property
    def needed(self) -> int:
        """How many agents it waits for now."""
        if self.barrier.mode == COUNT:
            return self.barrier.parties or 0
        return len(self.members)

    def arrive(self, jid: str, wid: str, member: bool = False) -> None:
        last = self._released.get(jid)
        if last is not None and last[0] == wid:  # it did not hear its release
            self._answer_release(jid, wid, last[1])
            return
        if self.barrier.mode == OPEN and jid not in self.members:
            if not member:
                self.answer(
                    jid,
                    REFUSED,
                    wid,
                    reason=f"{jid} is not a member of the group: it joins it first",
                )
                return
            self.members.add(jid)  # it joined before the coordinator started again
        if jid in self.waiting:
            self.waiting[jid] = wid
            self.answer(jid, ACK, wid)
            return
        now = _now()
        if self.started_at is None:
            self.started_at = now
        self.waiting[jid] = wid
        self.arrived_at[jid] = now
        self.answer(jid, ACK, wid)
        self.publish(
            BARRIER_ARRIVED, jid=jid, arrived=self.counted, missing=self.missing
        )
        self.check()

    @property
    def counted(self) -> int:
        """How many of those it waits for have arrived."""
        if self.barrier.mode == COUNT:
            return len(self.waiting)
        return sum(1 for jid in self.waiting if jid in self.members)

    @property
    def missing(self) -> int:
        return max(0, self.needed - self.counted)

    def check(self) -> None:
        if self.barrier.mode == COUNT:
            parties = self.barrier.parties or 0
            if len(self.waiting) >= parties:
                self.release(list(self.waiting)[:parties])
        elif self.members and all(jid in self.waiting for jid in self.members):
            self.release([jid for jid in self.waiting if jid in self.members])

    def release(self, order: list[str]) -> None:
        generation = self.generation
        self.generation += 1
        agents = order if len(order) <= _AGENTS_SENT else None
        released_at = _now()
        for index, jid in enumerate(order):
            wid = self.waiting.pop(jid)
            self.arrived_at.pop(jid, None)
            result = BarrierPass(
                self.name, generation, index, tuple(agents) if agents else None
            )
            self._released[jid] = (wid, result)
            self._answer_release(jid, wid, result)
        self.history.append(
            {
                "generation": generation,
                "started_at": self.started_at,
                "released_at": released_at,
                "agents": len(order),
                "last": order[-1] if order else None,
                "order": list(order) if len(order) <= _AGENTS_SENT else [],
                "joined": self._joined,
                "left": self._left,
                "members": sorted(self.members) if self.barrier.mode == OPEN else [],
                "aborted": False,
            }
        )
        self._joined, self._left = [], []
        self.publish(BARRIER_RELEASED, generation=generation, agents=len(order))
        self.started_at = min(self.arrived_at.values(), default=None)

    def _answer_release(self, jid: str, wid: str, result: BarrierPass) -> None:
        self.answer(
            jid,
            RELEASE,
            wid,
            list(result.agents or ()),
            generation=str(result.generation),
            index=str(result.index),
        )

    def cancel(self, jid: str, wid: str) -> None:
        if self.waiting.get(jid) == wid:
            del self.waiting[jid]
            self.arrived_at.pop(jid, None)
            if not self.waiting:
                self.started_at = None

    def join(self, jid: str) -> None:
        if self.barrier.mode != OPEN:
            self.answer(
                jid, REFUSED, reason="it is a barrier by number, not an open group"
            )
            return
        if jid not in self.members:
            self.members.add(jid)  # those that wait now wait for it too
            self._joined.append(jid)
            self.publish(BARRIER_JOINED, jid=jid, members=len(self.members))
        self.answer(jid, JOINED)

    def leave(self, jid: str) -> None:
        member = jid in self.members
        self.members.discard(jid)
        if jid in self.waiting:
            del self.waiting[jid]
            self.arrived_at.pop(jid, None)
        if member:
            self._left.append(jid)
            self.publish(BARRIER_LEFT, jid=jid, members=len(self.members))
            self.check()  # it may have been the last one that the others waited for

    def gone(self, jid: str) -> None:
        """The agent disconnected: it no longer waits (nor is a member)."""
        if jid in self.members:
            self.leave(jid)
        elif jid in self.waiting:
            self.cancel(jid, self.waiting[jid])

    def abort(self) -> None:
        waiting = list(self.waiting.items())
        for jid, wid in waiting:
            self.answer(jid, BROKEN, wid)
        self.waiting.clear()
        self.arrived_at.clear()
        if waiting:
            self.history.append(
                {
                    "generation": None,
                    "started_at": self.started_at,
                    "released_at": _now(),
                    "agents": len(waiting),
                    "last": waiting[-1][0],
                    "order": [jid for jid, _ in waiting],
                    "joined": self._joined,
                    "left": self._left,
                    "members": sorted(self.members),
                    "aborted": True,
                }
            )
        self.started_at = None
        self.publish(BARRIER_ABORTED, agents=len(waiting))

    def reset(self) -> None:
        """The agent stopped: those that wait will tell it again when it is back."""
        self.waiting.clear()
        self.arrived_at.clear()
        self.started_at = None
