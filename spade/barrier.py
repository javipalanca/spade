"""A barrier to start several agents together.

The behaviours of an agent started with a barrier wait until all the agents of the
barrier have started, and then they all begin at once. So no agent sends a message
to another one that does not exist yet::

    barrier = spade.Barrier("market", ["buyer@host", "seller1@host", "seller2@host"])
    await agent.start(barrier=barrier)

The agents may be in different processes or machines: each one creates its own
``Barrier`` with the same name and JIDs.

How it scales: the agents of the barrier, sorted by JID, form a tree in which each
agent has at most ``fanout`` children (agent ``i`` is the parent of agents
``fanout*i+1 .. fanout*i+fanout``). An agent tells its parent that it is *ready*
when it and all the agents below it have arrived; when the root is ready everybody
is there, and the *release* goes down the tree. Each agent sends a handful of
messages, whatever the size of the barrier: a barrier of N agents needs about 2N
messages (instead of N² if every agent told every other one).

The messages are *directed presences* with a
``<barrier xmlns="urn:spade:barrier" name="..." type="..." fanout="..."/>`` element:
they need no subscription, so the rosters do not change. The agents of the same
process that share a ``Barrier`` send each other nothing: they see each other at
once. ``await spade.start_agents(agents, barrier=True)`` does it for the agents of
a process, without sending a single message.
"""

from __future__ import annotations

import asyncio
import logging
import xml.etree.ElementTree as ET
from collections.abc import Iterable, Iterator
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from slixmpp import JID

if TYPE_CHECKING:  # pragma: no cover
    from .agent import Agent

logger = logging.getLogger("spade.barrier")

#: The XML namespace of the element that tells that an agent is at a barrier
NAMESPACE = "urn:spade:barrier"

BARRIER_WAITING = "barrier.waiting"
BARRIER_ARRIVED = "barrier.arrived"
BARRIER_RELEASED = "barrier.released"
BARRIER_TIMEOUT = "barrier.timeout"

#: The messages between the agents of a barrier
READY = "ready"  # child -> parent: it and all the agents below it have arrived
RELEASE = "release"  # parent -> child: everybody is there
WAITING = "waiting"  # parent -> child: the parent is there, waiting for the child

#: The children of each agent of the tree, by default
DEFAULT_FANOUT = 16

# how many JIDs the message of a BarrierTimeout lists
_SHOWN = 10


def _bare(jid: str | JID) -> str:
    return JID(str(jid)).bare


class BarrierTimeout(TimeoutError):
    """Not every agent of a barrier arrived in time.

    Attributes:
        barrier: The name of the barrier.
        missing: The JIDs of the agents not known to have arrived. With agents in
            several processes, a process knows of the agents below its own in the
            tree only as a group: it may list some that did arrive.
    """

    def __init__(self, barrier: str, missing: Iterable[str]) -> None:
        self.barrier = barrier
        self.missing = sorted(missing)
        shown = ", ".join(self.missing[:_SHOWN])
        if len(self.missing) > _SHOWN:
            shown += f" and {len(self.missing) - _SHOWN} more"
        super().__init__(f"Barrier {barrier!r}: {shown} did not arrive in time")


class Barrier:
    """The agents that begin together: their behaviours wait until all have started.

    Args:
        name: The name of the barrier: the same in every process.
        jids: The JIDs of all the agents of the barrier.
        timeout: Seconds to wait for all of them, from the moment the first agent of
            this process joins; None (the default) waits forever. When it expires,
            the agents of this process that wait are stopped, and ``wait()`` raises
            :class:`BarrierTimeout`.
        retry: Seconds before an agent that is ready tells its parent again, if it
            has not been released (the delay doubles each time, up to 32 times
            ``retry``). Messages are seldom lost: it is a safety net.
        fanout: The most children of an agent in the tree: the same in every process.
    """

    def __init__(
        self,
        name: str,
        jids: Iterable[str | JID],
        timeout: float | None = None,
        retry: float = 1.0,
        fanout: int = DEFAULT_FANOUT,
    ) -> None:
        if not name:
            raise ValueError("A barrier needs a name")
        self.name = name
        self.jids = frozenset(_bare(jid) for jid in jids)
        if not self.jids:
            raise ValueError("A barrier needs the JIDs of its agents")
        if fanout < 2:
            raise ValueError("The fanout of a barrier must be at least 2")
        self.timeout = timeout
        self.retry = retry
        self.fanout = fanout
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

    def __repr__(self) -> str:
        return (
            f"Barrier({self.name!r}, {sorted(self.jids)}, "
            f"arrived={len(self.arrived)}/{len(self.jids)})"
        )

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

        Raises:
            BarrierTimeout: If the timeout expired before all the agents arrived.
        """
        await self._done.wait()
        if self._error is not None:
            raise self._error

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

    def _join(self, agent: "Agent") -> "_Participant":
        jid = _bare(agent.jid)
        if jid not in self.jids:
            raise ValueError(
                f"{jid} is not one of the agents of the barrier {self.name!r}"
            )
        if jid in self._participants:
            raise RuntimeError(f"{jid} has already joined the barrier {self.name!r}")
        participant = _Participant(self, agent)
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

    def __init__(self, barrier: Barrier, agent: "Agent") -> None:
        self.barrier = barrier
        self.agent = agent
        self.jid = _bare(agent.jid)
        self.released = False
        self.task: asyncio.Task[None] | None = None

    def publish(self, kind: str, **data: Any) -> None:
        self.agent.events.publish(kind, barrier=self.barrier.name, **data)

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
        self.agent._release_from_barrier()

    def expire(self, error: BarrierTimeout) -> None:
        self.publish(BARRIER_TIMEOUT, missing=len(error.missing))
        self.agent.submit(self.agent.stop())
