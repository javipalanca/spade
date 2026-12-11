"""A barrier to start several agents together.

The behaviours of an agent started with a barrier wait until all the agents of the
barrier have started, and then they all begin at once. So no agent sends a message
to another one that does not exist yet::

    barrier = spade.Barrier("market", ["buyer@host", "seller1@host", "seller2@host"])
    await agent.start(barrier=barrier)

The agents may be in different processes or machines: each one creates its own
``Barrier`` with the same name and JIDs. The agents tell each other that they are
at the barrier with presence: an agent sends a *directed presence* with a
``<barrier xmlns="urn:spade:barrier" name="..."/>`` element to the agents of the
barrier that it has not heard yet (it needs no subscription, so the rosters do not
change), and it answers once to each one that tells it. The agents of the same
process that share a ``Barrier`` see each other at once and begin at the same time.

``await spade.start_agents(agents, barrier=True)`` does it for the agents of a
process.
"""

from __future__ import annotations

import asyncio
import logging
import xml.etree.ElementTree as ET
from collections.abc import Iterable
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


def _bare(jid: str | JID) -> str:
    return JID(str(jid)).bare


class BarrierTimeout(TimeoutError):
    """Not every agent of a barrier arrived in time.

    Attributes:
        barrier: The name of the barrier.
        missing: The JIDs of the agents that did not arrive.
    """

    def __init__(self, barrier: str, missing: Iterable[str]) -> None:
        self.barrier = barrier
        self.missing = sorted(missing)
        super().__init__(
            f"Barrier {barrier!r}: {', '.join(self.missing)} did not arrive in time"
        )


class Barrier:
    """The agents that begin together: their behaviours wait until all have started.

    Args:
        name: The name of the barrier: the same in every process.
        jids: The JIDs of all the agents of the barrier.
        timeout: Seconds to wait for all of them; None (the default) waits forever.
            When it expires, the agents of this process that wait are stopped, and
            ``wait()`` raises :class:`BarrierTimeout`.
        retry: Seconds between the presences sent to the agents not heard yet.
    """

    def __init__(
        self,
        name: str,
        jids: Iterable[str | JID],
        timeout: float | None = None,
        retry: float = 1.0,
    ) -> None:
        if not name:
            raise ValueError("A barrier needs a name")
        self.name = name
        self.jids = frozenset(_bare(jid) for jid in jids)
        if not self.jids:
            raise ValueError("A barrier needs the JIDs of its agents")
        self.timeout = timeout
        self.retry = retry
        # the agents known to be at the barrier: those of this process that joined
        # it and those heard through presence
        self.arrived: set[str] = set()
        #: When each agent arrived (or was heard), in UTC
        self.arrived_at: dict[str, datetime] = {}
        self.released = False
        #: When the barrier released its agents, in UTC
        self.released_at: datetime | None = None
        self._error: BarrierTimeout | None = None
        self._participants: dict[str, _Participant] = {}
        self._done = asyncio.Event()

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
        """The JIDs of the agents that have not arrived yet."""
        return set(self.jids - self.arrived)

    async def wait(self) -> None:
        """Waits until the agents of this process that joined the barrier begin.

        Raises:
            BarrierTimeout: If the timeout expired before all the agents arrived.
        """
        await self._done.wait()
        if self._error is not None:
            raise self._error

    # Used by the agents

    def _join(self, agent: "Agent") -> "_Participant":
        jid = _bare(agent.jid)
        if jid not in self.jids:
            raise ValueError(
                f"{jid} is not one of the agents of the barrier {self.name!r}"
            )
        if jid in self._participants:
            raise RuntimeError(f"{jid} has already joined the barrier {self.name!r}")
        self._done.clear()
        participant = _Participant(self, agent)
        self._participants[jid] = participant
        participant.start()
        self._arrive(jid)
        return participant

    def _arrive(self, jid: str) -> None:
        if jid not in self.jids or jid in self.arrived:
            return
        self.arrived.add(jid)
        self.arrived_at[jid] = datetime.now(timezone.utc)
        for participant in self._participants.values():
            participant.publish(BARRIER_ARRIVED, jid=jid, missing=sorted(self.missing))
        if not self.missing:
            self._release()

    def _release(self) -> None:
        self.released = True
        self.released_at = datetime.now(timezone.utc)
        for participant in list(self._participants.values()):
            participant.release()
        self._done.set()

    def _expire(self) -> None:
        if self.released or self._error is not None:
            return
        self._error = BarrierTimeout(self.name, self.missing)
        for participant in list(self._participants.values()):
            participant.expire(self._error)
        self._done.set()

    def _leave(self, jid: str) -> None:
        self._participants.pop(jid, None)
        if not self._participants:
            self._done.set()


class _Participant:
    """An agent of this process at a barrier."""

    def __init__(self, barrier: Barrier, agent: "Agent") -> None:
        self.barrier = barrier
        self.agent = agent
        self.jid = _bare(agent.jid)
        self.heard: set[str] = set()
        self.released = False
        self.task: asyncio.Task[None] | None = None

    def publish(self, kind: str, **data: Any) -> None:
        self.agent.events.publish(kind, barrier=self.barrier.name, **data)

    def start(self) -> None:
        self.agent.client.add_event_handler("presence_available", self.on_presence)
        self.publish(
            BARRIER_WAITING,
            parties=sorted(self.barrier.jids),
            missing=sorted(self.barrier.missing - {self.jid}),
        )
        self.task = self.agent.submit(self.announce())

    def stop(self) -> None:
        """The agent stops: it leaves the barrier."""
        if self.task is not None and not self.task.done():
            self.task.cancel()
        client = self.agent.client
        if client is not None:
            client.del_event_handler("presence_available", self.on_presence)
        self.barrier._leave(self.jid)

    def send(self, to: str, answer: bool = False) -> None:
        client = self.agent.client
        if client is None or not self.agent.is_alive():
            return
        presence = client.make_presence(pto=to)
        attributes = {"name": self.barrier.name}
        if answer:
            attributes["answer"] = "true"
        presence.append(ET.Element(f"{{{NAMESPACE}}}barrier", attributes))
        presence.send()

    async def announce(self) -> None:
        """Tells the agents not heard yet that this one is at the barrier."""
        loop = asyncio.get_running_loop()
        deadline = (
            loop.time() + self.barrier.timeout
            if self.barrier.timeout is not None
            else None
        )
        while not self.barrier.released:
            for jid in sorted(self.barrier.jids - self.heard - {self.jid}):
                self.send(jid)
            delay = self.barrier.retry
            if deadline is not None:
                left = deadline - loop.time()
                if left <= 0:
                    self.barrier._expire()
                    return
                delay = min(delay, left)
            await asyncio.sleep(delay)

    def on_presence(self, presence: Any) -> None:
        element = presence.xml.find(f"{{{NAMESPACE}}}barrier")
        if element is None or element.get("name") != self.barrier.name:
            return
        jid = presence["from"].bare
        if jid not in self.barrier.jids or jid == self.jid:
            return
        first = jid not in self.heard
        self.heard.add(jid)
        if first and element.get("answer") != "true":
            self.send(jid, answer=True)  # so that it hears this agent too
        self.barrier._arrive(jid)

    def release(self) -> None:
        if self.released:
            return
        self.released = True
        self.publish(BARRIER_RELEASED, parties=sorted(self.barrier.jids))
        self.agent._release_from_barrier()

    def expire(self, error: BarrierTimeout) -> None:
        self.publish(BARRIER_TIMEOUT, missing=error.missing)
        logger.error("%s: %s", self.jid, error)
        self.agent.submit(self.agent.stop())
