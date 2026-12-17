"""Barriers: agents that wait for each other.

An agent gets a barrier with :meth:`Agent.barrier() <spade.agent.Agent.barrier>`
(``self.barrier(...)`` in a behaviour too), whose first argument is always its name.
What follows says how the agents that meet there are known:

* **By their JIDs** (``self.barrier("market", participants=jids)``): the agents form
  a tree, with no coordinator.
* **By their number** (``self.barrier("batch", parties=50)``): this agent coordinates
  it; it counts the agents that arrive, whoever they are, and releases them each
  time ``parties`` have arrived.
* **As an open group** (``self.barrier("phase")``): this agent coordinates it; the
  agents join it and leave it, and it releases its members when all of them have
  arrived.
* **A barrier of another agent** (``self.barrier("batch", coordinator="boss@host")``).

What the agent gets is an :class:`AgentBarrier`: ``await barrier.wait()`` waits at
it, at any moment and as many times as it needs; ``join()`` and ``leave()`` an open
group; ``abort()`` (its coordinator only). See :mod:`spade.barrier_groups` for the
barriers with a coordinator.

Starting agents together: ``await spade.start_agents(agents, barrier=True)`` starts
agents whose behaviours begin when all of them have started, so no agent sends a
message to another one that does not exist yet. With agents in several processes or
machines, each process starts its own with
``start_agents(mine, barrier="market", participants=all_jids)``.

How the tree scales: the agents of the barrier, sorted by JID, form a tree in which each
agent has at most ``fanout`` children (agent ``i`` is the parent of agents
``fanout*i+1 .. fanout*i+fanout``). An agent tells its parent that it is *ready*
when it and all the agents below it have arrived; when the root is ready everybody
is there, and the *release* goes down the tree. Each agent sends a handful of
messages, whatever the size of the barrier: a barrier of N agents needs about 2N
messages (instead of N² if every agent told every other one).

The messages are *directed presences* with a
``<barrier xmlns="urn:spade:barrier" name="..." type="..." fanout="..."/>`` element:
they need no subscription, so the rosters do not change. The agents of the same
process share the state of a barrier and send each other nothing: they see each
other at once. ``start_agents(agents, barrier=True)`` does not send a single message.
"""

from __future__ import annotations

import asyncio
import logging
import warnings
import weakref
import xml.etree.ElementTree as ET
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from slixmpp import JID

if TYPE_CHECKING:  # pragma: no cover
    from .agent import Agent
    from .barrier_groups import _Host

logger = logging.getLogger("spade.barrier")

#: The XML namespace of the element that tells that an agent is at a barrier
NAMESPACE = "urn:spade:barrier"

BARRIER_WAITING = "barrier.waiting"
BARRIER_ARRIVED = "barrier.arrived"
BARRIER_RELEASED = "barrier.released"
BARRIER_TIMEOUT = "barrier.timeout"
BARRIER_JOINED = "barrier.joined"
BARRIER_LEFT = "barrier.left"
BARRIER_ABORTED = "barrier.aborted"

#: The modes of a barrier (``Barrier.mode``)
TREE = "tree"  # the agents are known by their JIDs
COUNT = "count"  # released each time ``parties`` agents arrive (with a coordinator)
OPEN = "open"  # an open group: its members join and leave (with a coordinator)
REFERENCE = "reference"  # a barrier of another agent, its coordinator

#: The messages between the agents of a barrier
READY = "ready"  # child -> parent: it and all the agents below it have arrived
RELEASE = "release"  # parent -> child: everybody is there
WAITING = "waiting"  # parent -> child: the parent is there, waiting for the child

#: The children of each agent of the tree, by default
DEFAULT_FANOUT = 16

# how many JIDs the message of a BarrierTimeout lists
_SHOWN = 10

# the most agents that a release lists (BarrierPass.agents): beyond, it is not sent
_AGENTS_SENT = 100


def _bare(jid: str | JID) -> str:
    return JID(str(jid)).bare


class BarrierTimeout(TimeoutError):
    """Not every agent of a barrier arrived in time.

    Attributes:
        barrier: The name of the barrier.
        missing: The JIDs of the agents not known to have arrived. With agents in
            several processes, a process knows of the agents below its own in the
            tree only as a group: it may list some that did arrive. Empty for a
            barrier with a coordinator: the agents that wait do not know who is
            missing.
    """

    def __init__(
        self, barrier: str, missing: Iterable[str], message: str | None = None
    ) -> None:
        self.barrier = barrier
        self.missing = sorted(missing)
        if message is None:
            shown = ", ".join(self.missing[:_SHOWN])
            if len(self.missing) > _SHOWN:
                shown += f" and {len(self.missing) - _SHOWN} more"
            message = f"{shown} did not arrive in time"
        super().__init__(f"Barrier {barrier!r}: {message}")


class BarrierError(Exception):
    """A barrier refused an agent (e.g. it waits at an open group it did not join)."""

    def __init__(self, barrier: str, message: str) -> None:
        self.barrier = barrier
        super().__init__(f"Barrier {barrier!r}: {message}")


class BarrierBroken(BarrierError):
    """Its coordinator aborted the barrier while the agent waited (``abort()``)."""


@dataclass(frozen=True)
class BarrierPass:
    """What ``AgentBarrier.wait()`` returns: the agents released together.

    Attributes:
        barrier: The name of the barrier.
        generation: Which release it was: 0 the first time, 1 the next one...
        index: The order in which the agent arrived, from 0 (a barrier of a tree
            does not know it: None). The agent with index 0 may be the leader.
        agents: The JIDs of the agents released together, in the order they
            arrived (None if they are more than 100: they are not sent to every
            one of them).
    """

    barrier: str
    generation: int
    index: int | None
    agents: tuple[str, ...] | None


class SharedWait:
    """The wait of an agent at a barrier, shared by its behaviours that wait.

    The agent arrives once; each behaviour waits with its own timeout. When the
    last one gives up (timeout or cancelled), the agent leaves (``on_leave``).
    """

    def __init__(
        self, on_leave: Callable[[], None], timeout_error: Callable[[], Exception]
    ) -> None:
        self.future: asyncio.Future[BarrierPass] = (
            asyncio.get_running_loop().create_future()
        )
        self.waiters = 0
        self.on_leave = on_leave
        self.timeout_error = timeout_error

    def resolve(self, result: BarrierPass) -> None:
        if not self.future.done():
            self.future.set_result(result)

    def fail(self, error: Exception) -> None:
        if not self.future.done():
            self.future.set_exception(error)
            self.future.exception()  # its waiters raise it: not "never retrieved"

    async def wait(self, timeout: float | None) -> BarrierPass:
        self.waiters += 1
        try:
            return await asyncio.wait_for(asyncio.shield(self.future), timeout)
        except TimeoutError:
            if self.future.done():  # released just then
                return self.future.result()
            error = self.timeout_error()
            self._give_up()
            raise error from None
        except asyncio.CancelledError:
            self._give_up()
            raise
        finally:
            self.waiters -= 1

    def _give_up(self) -> None:
        if self.waiters == 1 and not self.future.done():  # the last one leaves
            self.future.cancel()
            self.on_leave()


def _agent_of(owner: Any) -> "Agent":
    """The agent of an agent or of a behaviour (the owner of a barrier)."""
    from .agent import Agent

    if isinstance(owner, Agent):
        return owner
    agent = getattr(owner, "agent", None)
    if isinstance(agent, Agent):
        return agent
    raise TypeError(
        "coordinator must be a JID (a barrier of another agent) or the agent that "
        f"coordinates it (or one of its behaviours), not {owner!r}"
    )


class Barrier:
    """The state of a barrier in this process.

    The agents get barriers with :meth:`Agent.barrier() <spade.agent.Agent.barrier>`,
    which shares this state among the agents of the process that ask for the same
    one. ``Barrier(name, participants)`` with ``agent.start(barrier=...)`` and
    ``wait()`` is how SPADE 4.3 started agents together: it still works, but
    ``spade.start_agents(agents, barrier=name, participants=jids)`` replaces it.

    Args:
        name: The name of the barrier: the same in every process.
        participants: The JIDs of all the agents of the barrier (a tree).
        timeout: Seconds to wait. For ``start(barrier=...)``, from the moment the
            first agent of this process joins; when it expires, the agents of this
            process that wait are stopped, and ``wait()`` raises
            :class:`BarrierTimeout`. For ``AgentBarrier.wait()``, its default
            ``timeout``. None (the default) waits forever.
        retry: Seconds before an agent tells it again that it waits, if it has not
            been released (the delay doubles each time, up to 32 times ``retry``).
        fanout: The most children of an agent in the tree: the same in every process.
        parties: How many agents a barrier by number releases at once.
        coordinator: The agent that coordinates the barrier, if it is this one (or
            one of its behaviours); else its JID.
    """

    def __init__(
        self,
        name: str,
        participants: Iterable[str | JID] | None = None,
        timeout: float | None = None,
        retry: float = 1.0,
        fanout: int | None = None,
        *,
        parties: int | None = None,
        coordinator: Any = None,
        jids: Iterable[str | JID] | None = None,
    ) -> None:
        if not name:
            raise ValueError("A barrier needs a name")
        if jids is not None:
            warnings.warn(
                "Barrier(jids=...) is deprecated: use Barrier(name, participants)",
                DeprecationWarning,
                stacklevel=2,
            )
            participants = jids if participants is None else participants
        self.name = name
        self.timeout = timeout
        self.retry = retry
        #: The JID of the agent that coordinates it (None: a tree has none)
        self.coordinator: str | None = None
        #: How many agents it releases at once (a barrier by number)
        self.parties: int | None = None
        self._host: _Host | None = None  # its state, in the agent that coordinates it
        if participants is not None:
            if coordinator is not None or parties is not None:
                raise ValueError(
                    "A barrier with participants is a tree: it has no coordinator "
                    "and no parties"
                )
            self.mode = TREE
        else:
            if fanout is not None:
                raise ValueError(
                    "Only a barrier with participants (a tree) has a fanout"
                )
            if coordinator is None:
                raise ValueError(
                    "A barrier needs its participants, or a coordinator"
                    if parties is None
                    else "A barrier by number (parties) needs a coordinator"
                )
            if isinstance(coordinator, (str, JID)):
                if parties is not None:
                    raise ValueError(
                        "Only the coordinator sets the parties of a barrier: refer "
                        "to it with Barrier(name, coordinator=jid)"
                    )
                self.mode = REFERENCE
                self.coordinator = _bare(coordinator)
            else:
                agent = _agent_of(coordinator)
                if parties is not None and (
                    isinstance(parties, bool)
                    or not isinstance(parties, int)
                    or parties < 1
                ):
                    raise ValueError("parties must be a positive integer")
                self.mode = COUNT if parties is not None else OPEN
                self.parties = parties
                self.coordinator = _bare(agent.jid)
                from .barrier_groups import hub_of

                hub_of(agent).host(self)
            participants = ()
        fanout = DEFAULT_FANOUT if fanout is None else fanout
        self.jids = frozenset(_bare(jid) for jid in participants)
        if self.mode == TREE and not self.jids:
            raise ValueError("A barrier needs the JIDs of its agents")
        if fanout < 2:
            raise ValueError("The fanout of a barrier must be at least 2")
        self.fanout = fanout
        # the rounds of AgentBarrier.wait() (a tree): a barrier each, named "<name>#<round>"
        self._rounds: dict[int, Barrier] = {}
        self._round_of: dict[str, int] = {}  # the last round of each agent
        self._round = 0  # this one is the round of a tree (0: the start)
        self._display = name  # its name in the events (that of its tree)
        # the agents known to be at the barrier: those of this process that joined
        # it and those below an agent that told one of them it is ready
        self.arrived: set[str] = set()
        #: When each agent arrived (or was heard), in UTC
        self.arrived_at: dict[str, datetime] = {}
        self.released = False
        #: When the barrier released its agents, in UTC
        self.released_at: datetime | None = None
        self._error: BarrierTimeout | None = None
        self._participants: dict[str, _Participant] = {}
        self._done = asyncio.Event()
        # the tree: the agents sorted by JID
        self._order = sorted(self.jids)
        self._index = {jid: i for i, jid in enumerate(self._order)}
        # the agents that, with all the agents below them, have arrived
        self._ready: set[str] = set()
        self._timer: asyncio.TimerHandle | None = None
        # all the agents are of this process (start_agents): nothing is sent
        self._local = False
        self._warned = False
        # the wait() of each agent of this process, while it waits (a tree)
        self._pending: dict[str, SharedWait] = {}

    def __repr__(self) -> str:
        if self.mode == REFERENCE:
            return f"Barrier({self.name!r}, coordinator={self.coordinator!r})"
        if self.mode != TREE:
            parties = f", parties={self.parties}" if self.parties else ""
            return f"Barrier({self.name!r}{parties}, coordinator={self.coordinator!r})"
        return (
            f"Barrier({self.name!r}, {sorted(self.jids)}, "
            f"arrived={len(self.arrived)}/{len(self.jids)})"
        )

    @property
    def round(self) -> int:
        """The last round of ``wait()`` of a tree (0: none yet)."""
        return max(self._rounds, default=0)

    def abort(self) -> None:
        """The agents that wait now get :class:`BarrierBroken` (the coordinator only).

        The barrier goes on: the agents that arrive later wait for the next release.
        """
        if self._host is None:
            raise RuntimeError(
                f"Only the agent that coordinates the barrier {self.name!r} can "
                "abort it"
            )
        self._host.abort()

    @property
    def timed_out(self) -> bool:
        """Whether the timeout expired before all the agents arrived."""
        return self._error is not None

    @property
    def missing(self) -> set[str]:
        """The JIDs of the agents not known to have arrived yet."""
        return set(self.jids - self.arrived)

    async def wait(self) -> None:
        """Waits until the agents of this process that joined the barrier begin.

        .. deprecated::
            Start the agents with ``spade.start_agents(agents, barrier=name,
            participants=jids)``: it returns when they have begun.

        Raises:
            BarrierTimeout: If the timeout expired before all the agents arrived.
        """
        warnings.warn(
            "Barrier.wait() is deprecated: spade.start_agents(agents, barrier=name, "
            "participants=jids) returns when the agents have begun",
            DeprecationWarning,
            stacklevel=2,
        )
        await self._started()

    async def _started(self) -> None:
        """Waits until the agents of this process that joined the barrier begin."""
        await self._done.wait()
        if self._error is not None:
            raise self._error

    async def _arrive(self, agent: "Agent", timeout: float | None) -> BarrierPass:
        """An agent waits at the barrier (``AgentBarrier.wait()``) until released."""
        if self.mode == TREE:
            return await self._wait_round(agent, timeout)
        from .barrier_groups import hub_of

        return await hub_of(agent).arrive(self, timeout)

    async def _wait_round(self, agent: "Agent", timeout: float | None) -> BarrierPass:
        """The next round of a tree: a barrier of the same agents, ``<name>#<n>``."""
        jid = _bare(agent.jid)
        if jid not in self.jids:
            raise ValueError(
                f"{jid} is not one of the agents of the barrier {self.name!r}"
            )
        shared = self._pending.get(jid)
        if shared is None:  # else another behaviour of the agent waits already
            shared = self._next_round(agent, jid)
        if timeout is None:
            timeout = self.timeout
        return await shared.wait(timeout)

    def _next_round(self, agent: "Agent", jid: str) -> "SharedWait":
        number = self._round_of.get(jid, 0) + 1
        self._round_of[jid] = number
        sub = self._rounds.get(number)
        if sub is None:
            sub = Barrier(f"{self.name}#{number}", self.jids, fanout=self.fanout)
            sub.retry = self.retry
            sub._round, sub._display, sub._local = number, self.name, self._local
            self._rounds[number] = sub
            # the agents of two rounds ago are all released: the late messages of
            # the last two rounds are still answered, not those of older ones
            for old in [n for n in self._rounds if n <= number - 3]:
                for participant in list(self._rounds.pop(old)._participants.values()):
                    participant.stop()
        agents = tuple(self._order) if len(self._order) <= _AGENTS_SENT else None
        result = BarrierPass(self.name, number - 1, None, agents)
        joined: list[_Participant] = []

        def left() -> None:
            # it gave up: waiting again, it waits for this same round again
            self._pending.pop(jid, None)
            self._round_of[jid] = number - 1
            for participant in joined:
                participant.stop()

        shared = SharedWait(left, lambda: BarrierTimeout(self.name, sub.missing))
        self._pending[jid] = shared

        def released() -> None:
            self._pending.pop(jid, None)
            shared.resolve(result)

        participant = sub._join(agent, on_release=released, on_expire=lambda e: None)
        joined.append(participant)
        from .barrier_groups import hub_of

        hub = hub_of(agent)
        hub.rounds.add(participant)
        hub.trees[self.name] = self
        return shared

    # The tree

    def parent(self, jid: str) -> str | None:
        """The parent of an agent in the tree (None for the root)."""
        i = self._index[jid]
        return self._order[(i - 1) // self.fanout] if i else None

    def children(self, jid: str) -> list[str]:
        """The children of an agent in the tree."""
        first = self._index[jid] * self.fanout + 1
        return self._order[first : first + self.fanout]

    def _below(self, jid: str) -> Iterator[str]:
        """An agent and all the agents below it."""
        n = len(self._order)
        low = high = self._index[jid]
        while low < n:
            yield from self._order[low : min(high, n - 1) + 1]
            low, high = low * self.fanout + 1, high * self.fanout + self.fanout

    # Used by the agents

    def _join(
        self,
        agent: "Agent",
        on_release: Callable[[], None] | None = None,
        on_expire: Callable[[BarrierTimeout], None] | None = None,
    ) -> "_Participant":
        if self.mode != TREE:
            raise ValueError(
                f"An agent starts together with others at a barrier of participants "
                f"(a tree), not at {self!r}: wait at it with agent.barrier(...).wait()"
            )
        jid = _bare(agent.jid)
        if jid not in self.jids:
            raise ValueError(
                f"{jid} is not one of the agents of the barrier {self.name!r}"
            )
        if jid in self._participants:
            raise RuntimeError(f"{jid} has already joined the barrier {self.name!r}")
        participant = _Participant(self, agent, on_release, on_expire)
        self._participants[jid] = participant
        participant.start()
        if self.released:  # it joins again after the release
            participant.release()
            return participant
        if self._error is not None:  # it joins after the timeout: too late
            participant.expire(self._error)
            return participant
        self._done.clear()
        if self.timeout is not None and self._timer is None:
            self._timer = asyncio.get_running_loop().call_later(
                self.timeout, self._expire
            )
        # an agent that joins again tells its parent again (it may not know it)
        self._ready.discard(jid)
        self._mark_arrived([jid])
        participant.publish(
            BARRIER_ARRIVED,
            jid=jid,
            arrived=len(self.arrived),
            missing=len(self.jids) - len(self.arrived),
        )
        # the children of other processes that are not ready: the parent is here
        for child in self.children(jid):
            if child not in self._ready and child not in self._participants:
                participant.send(child, WAITING)
        self._check(jid)
        return participant

    def _mark_arrived(self, jids: Iterable[str]) -> None:
        now = datetime.now(timezone.utc)
        for jid in jids:
            if jid not in self.arrived:
                self.arrived.add(jid)
                self.arrived_at[jid] = now

    def _check(self, jid: str) -> None:
        """Whether a local agent is ready now; then its parent may be ready too."""
        while all(child in self._ready for child in self.children(jid)):
            self._ready.add(jid)
            parent = self.parent(jid)
            if parent is None:  # the root: everybody is there
                self._release()
                return
            if parent not in self._participants:
                self._participants[jid].tell_parent()
                return
            jid = parent  # the parent is of this process

    def _heard_ready(self, child: str, participant: "_Participant") -> None:
        """An agent of another process says that it and those below it arrived."""
        if child in self._ready:
            return
        self._ready.add(child)
        below = [jid for jid in self._below(child) if jid not in self.arrived]
        self._mark_arrived(below)
        participant.publish(
            BARRIER_ARRIVED,
            jid=child,
            agents=len(below),
            arrived=len(self.arrived),
            missing=len(self.jids) - len(self.arrived),
        )
        self._check(participant.jid)

    def _release(self) -> None:
        if self.released:
            return
        self.released = True
        self.released_at = datetime.now(timezone.utc)
        self._mark_arrived(self.jids)  # everybody is there
        if self._timer is not None:
            self._timer.cancel()
            self._timer = None
        for participant in list(self._participants.values()):
            participant.release()
        self._done.set()

    def _expire(self) -> None:
        self._timer = None  # the release cancels it: it is not released
        self._error = BarrierTimeout(self.name, self.missing)
        logger.error("%s", self._error)
        for participant in list(self._participants.values()):
            participant.expire(self._error)
        self._done.set()

    def _leave(self, jid: str) -> None:
        self._participants.pop(jid, None)
        if not self._participants:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._done.set()

    def _accepts(self, element: ET.Element) -> bool:
        if element.get("name") != self.name:
            return False
        fanout = element.get("fanout")
        if fanout is not None and fanout != str(self.fanout):
            if not self._warned:
                self._warned = True
                logger.warning(
                    "Barrier %r: an agent uses a fanout of %s and this one %s: "
                    "the barrier needs the same in every process",
                    self.name,
                    fanout,
                    self.fanout,
                )
            return False
        return True


class _Participant:
    """An agent of this process at a barrier."""

    def __init__(
        self,
        barrier: Barrier,
        agent: "Agent",
        on_release: Callable[[], None] | None = None,
        on_expire: Callable[[BarrierTimeout], None] | None = None,
    ) -> None:
        self.barrier = barrier
        self.agent = agent
        self.jid = _bare(agent.jid)
        self.released = False
        self.task: asyncio.Task[None] | None = None
        # what happens when it is released or the timeout expires: by default,
        # those of start(barrier=...): its behaviours begin, or it stops
        self.on_release = on_release or agent._release_from_barrier
        self.on_expire = on_expire or (lambda error: agent.submit(agent.stop()))

    def publish(self, kind: str, **data: Any) -> None:
        barrier = self.barrier
        if barrier._round:
            data["round"] = barrier._round
        self.agent.events.publish(kind, barrier=barrier._display, **data)

    def start(self) -> None:
        self.agent.client.add_event_handler("presence_available", self.on_presence)
        barrier = self.barrier
        self.publish(
            BARRIER_WAITING,
            parties=len(barrier.jids),
            missing=len(barrier.jids - barrier.arrived - {self.jid}),
        )

    def stop(self) -> None:
        """The agent stops: it leaves the barrier."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
        client = self.agent.client
        if client is not None:
            client.del_event_handler("presence_available", self.on_presence)
        self.barrier._leave(self.jid)

    def send(self, to: str, kind: str) -> None:
        if self.barrier._local:
            return
        client = self.agent.client
        if client is None or not self.agent.is_alive():
            return
        presence = client.make_presence(pto=to)
        presence.append(
            ET.Element(
                f"{{{NAMESPACE}}}barrier",
                {
                    "name": self.barrier.name,
                    "type": kind,
                    "fanout": str(self.barrier.fanout),
                },
            )
        )
        presence.send()

    def tell_parent(self) -> None:
        """It is ready and its parent is of another process: it tells it."""
        parent = self.barrier.parent(self.jid)
        if parent is None:  # pragma: no cover - the root is never told
            return
        self.send(parent, READY)
        if self.task is None and not self.barrier._local:
            self.task = self.agent.submit(self.keep_telling(parent))

    async def keep_telling(self, parent: str) -> None:
        """Tells the parent again, in case the message was lost, until released."""
        delay = self.barrier.retry
        while True:
            await asyncio.sleep(delay)
            barrier = self.barrier
            if self.released or barrier.released or parent in barrier._participants:
                return  # released, or its parent joined in this process
            self.send(parent, READY)
            delay = min(delay * 2, self.barrier.retry * 32)

    def on_presence(self, presence: Any) -> None:
        element = presence.xml.find(f"{{{NAMESPACE}}}barrier")
        barrier = self.barrier
        if element is None or not barrier._accepts(element):
            return
        sender = presence["from"].bare
        if sender not in barrier.jids or sender in barrier._participants:
            return  # not of the barrier, or of this process: it knows already
        kind = element.get("type")
        if kind == READY:
            if barrier.parent(sender) != self.jid:
                return  # it is not a child of this one
            if barrier.released:
                self.send(sender, RELEASE)  # it did not hear the release
            else:
                barrier._heard_ready(sender, self)
        elif kind == WAITING:
            if barrier.parent(self.jid) == sender and self.jid in barrier._ready:
                self.send(sender, READY)  # its parent arrived after it was ready
        elif kind == RELEASE:
            barrier._release()
        else:
            logger.debug(
                "Barrier %r: unknown message %r from %s", barrier.name, kind, sender
            )

    def release(self) -> None:
        self.released = True
        barrier = self.barrier
        self.publish(BARRIER_RELEASED, parties=len(barrier.jids))
        # the release goes down the tree, to the children of other processes
        for child in barrier.children(self.jid):
            if child not in barrier._participants:
                self.send(child, RELEASE)
        self.on_release()

    def expire(self, error: BarrierTimeout) -> None:
        self.publish(BARRIER_TIMEOUT, missing=len(error.missing))
        self.on_expire(error)


# The barriers of participants of this process, by name: the agents of the process
# that ask for the same one share its state (and send each other nothing)
_trees: "weakref.WeakValueDictionary[str, Barrier]" = weakref.WeakValueDictionary()


def _tree(
    name: str,
    participants: Iterable[str | JID],
    timeout: float | None,
    retry: float,
    fanout: int | None,
) -> Barrier:
    """The barrier of participants of this process with that name (made if new)."""
    jids = frozenset(_bare(jid) for jid in participants)
    fanout = DEFAULT_FANOUT if fanout is None else fanout
    tree = _trees.get(name)
    if tree is not None:
        if tree.jids != jids or tree.fanout != fanout:
            raise ValueError(
                f"There is already a barrier {name!r} with other participants (or "
                "another fanout) in this process"
            )
        return tree
    tree = Barrier(name, jids, timeout=timeout, retry=retry, fanout=fanout)
    _trees[name] = tree
    return tree


def _barrier_of(
    agent: "Agent",
    name: str,
    participants: Iterable[str | JID] | None,
    parties: int | None,
    coordinator: str | JID | None,
    timeout: float | None,
    retry: float,
    fanout: int | None,
) -> Barrier:
    """The state of the barrier that ``agent.barrier(...)`` asks for."""
    if not name:
        raise ValueError("A barrier needs a name")
    if participants is not None:
        if coordinator is not None or parties is not None:
            raise ValueError(
                "A barrier with participants has no coordinator and no parties: "
                "its agents wait for each other"
            )
        return _tree(name, participants, timeout, retry, fanout)
    if fanout is not None:
        raise ValueError("Only a barrier with participants has a fanout")
    if coordinator is not None:
        if not isinstance(coordinator, (str, JID)):
            raise TypeError(
                f"coordinator is the JID of the agent that coordinates the barrier, "
                f"not {coordinator!r}"
            )
        if parties is not None:
            raise ValueError(
                "Only the coordinator says the parties of a barrier: a barrier of "
                "another agent is agent.barrier(name, coordinator=jid)"
            )
        return Barrier(name, coordinator=coordinator, timeout=timeout, retry=retry)
    # this agent coordinates it: the same barrier, if it already has it
    from .barrier_groups import hub_of

    hub = hub_of(agent)
    host = hub.hosted.get(name)
    if host is not None and host.run == hub.run:
        hosted = host.barrier
        if hosted.parties != parties:
            raise ValueError(
                f"{hub.jid} already coordinates a barrier {name!r} "
                f"({hosted.mode}{f', parties={hosted.parties}' if hosted.parties else ''})"
            )
        return hosted
    return Barrier(
        name, parties=parties, coordinator=agent, timeout=timeout, retry=retry
    )


class AgentBarrier:
    """A barrier as an agent sees it: what :meth:`Agent.barrier` returns.

    ``await barrier.wait()`` waits until the barrier releases its agents, at any
    moment and as many times as needed; ``join()`` and ``leave()`` an open group;
    ``abort()``, in the agent that coordinates it.
    """

    def __init__(self, agent: "Agent", barrier: Barrier) -> None:
        self.agent = agent
        self._barrier = barrier

    @property
    def name(self) -> str:
        return self._barrier.name

    @property
    def mode(self) -> str:
        """``tree`` (participants), ``count`` (parties) or ``open`` (a group) if
        this agent coordinates it, or ``reference`` (a barrier of another agent)."""
        return self._barrier.mode

    @property
    def coordinator(self) -> str | None:
        """The JID of the agent that coordinates it (None: a tree has none)."""
        return self._barrier.coordinator

    @property
    def parties(self) -> int | None:
        return self._barrier.parties

    @property
    def participants(self) -> frozenset[str]:
        """The JIDs of the agents of a barrier of participants (else empty)."""
        return self._barrier.jids

    def __repr__(self) -> str:
        return f"<{self._barrier!r} of {self.agent.jid.bare}>"

    async def wait(self, timeout: float | None = None) -> BarrierPass:
        """Waits until the barrier releases its agents.

        The agents of a barrier of participants wait for each other (each wait is a
        new round); a barrier by number releases each ``parties`` agents; an open
        group releases its members (see :meth:`join`). The behaviours of the agent
        that wait at the same barrier at the same time count as one arrival.

        Args:
          timeout (float | None): seconds to wait at most (default: the ``timeout``
            of the barrier, or forever). It only gives up this wait: the agent goes
            on running.

        Returns:
          BarrierPass: which release it was (``generation``), the place of the
          agent in it (``index``) and the agents released (up to 100 of them).

        Raises:
          BarrierTimeout: if it was not released in time
          BarrierBroken: if the coordinator aborted the barrier
          BarrierError: if the barrier does not take this agent
        """
        return await self._barrier._arrive(self.agent, timeout)

    def _group(self) -> None:
        if self.mode in (TREE, COUNT):
            raise BarrierError(
                self.name, "only the agents of an open group join it and leave it"
            )

    async def join(self, timeout: float | None = None) -> None:
        """The agent joins the open group: its releases wait for it from now on.

        If some members wait now, they wait for this agent too. It returns when the
        coordinator has it as a member.

        Raises:
          BarrierTimeout: if the coordinator did not answer in time
          BarrierError: if it is not an open group
        """
        self._group()
        from .barrier_groups import hub_of

        await hub_of(self.agent).join(self._barrier, timeout)

    async def leave(self) -> None:
        """The agent leaves the open group: its releases no longer wait for it."""
        self._group()
        from .barrier_groups import hub_of

        hub_of(self.agent).leave(self._barrier)

    def abort(self) -> None:
        """The agents that wait now get :class:`BarrierBroken` (the coordinator only).

        The barrier goes on: the agents that arrive later wait for the next release.
        """
        self._barrier.abort()
