"""
The events of an agent: what happens inside it (messages, behaviours, presence...),
kept in memory and published to whoever is listening (e.g. the web interface).

Every agent has an ``EventBus`` in ``agent.events``. SPADE publishes its own events
(see ``EventKind``) and an application (or a plugin) can publish its own::

    self.agent.events.publish("myapp.decision", choice="left", score=0.8)

The last events of each family (``message``, ``behaviour``...: ``agent.events.size``,
5000 by default) are kept and can be read with ``agent.events.list()``; the new ones
can be followed with ``agent.events.subscribe()``.
"""

import asyncio
import datetime
import heapq
import itertools
import logging
from collections import Counter, deque
from collections.abc import AsyncIterator, Callable, Iterable
from typing import TYPE_CHECKING, Any, cast

from .message import Message

if TYPE_CHECKING:
    from .behaviour import Behaviour

logger = logging.getLogger("spade.Events")


class EventKind:
    """The kinds of the events published by SPADE (an application may add others)."""

    AGENT_STARTED = "agent.started"
    AGENT_STOPPED = "agent.stopped"
    MESSAGE_SENT = "message.sent"
    MESSAGE_RECEIVED = "message.received"
    # a message that no behaviour of the agent accepted (no template matched)
    MESSAGE_UNMATCHED = "message.unmatched"
    BEHAVIOUR_ADDED = "behaviour.added"
    BEHAVIOUR_STARTED = "behaviour.started"
    BEHAVIOUR_ENDED = "behaviour.ended"
    BEHAVIOUR_REMOVED = "behaviour.removed"
    FSM_STATE = "behaviour.fsm.state"
    FSM_TRANSITION = "behaviour.fsm.transition"
    PRESENCE_CHANGED = "presence.changed"  # the presence of a contact
    PRESENCE_OWN = "presence.own"  # the presence of the agent itself
    SUBSCRIPTION = "presence.subscription"
    ROSTER = "presence.roster"


def _isoformat(value: datetime.datetime) -> str:
    # with the offset of the local time zone: a browser elsewhere shows it right
    return value.astimezone().isoformat(timespec="milliseconds")


def message_to_dict(msg: Message) -> dict[str, Any]:
    """A message as a dict that can be sent as JSON."""
    return {
        "to": str(msg.to) if not msg.empty_to() else None,
        "sender": str(msg.sender) if not msg.empty_sender() else None,
        "body": msg.body,
        "thread": msg.thread,
        "metadata": dict(msg.metadata),
    }


class Event:
    """
    Something that happened in an agent.

    Attributes:
        id (int): its number, increasing (the events of an agent are numbered from 1)
        time (datetime.datetime): when it happened
        kind (str): what happened (e.g. ``message.sent``)
        data (dict): its details
        message (spade.message.Message, optional): the message of a message event
    """

    __slots__ = ("id", "time", "kind", "data", "message")

    def __init__(
        self,
        id: int,
        kind: str,
        data: dict[str, Any],
        message: Message | None = None,
        time: datetime.datetime | None = None,
    ) -> None:
        self.id = id
        self.time = time if time is not None else datetime.datetime.now()
        self.kind = kind
        self.data = data
        # the message is turned into a dict only when it is read (to_dict())
        self.message = message

    def to_dict(self) -> dict[str, Any]:
        """The event as a dict that can be sent as JSON."""
        data = dict(self.data)
        if self.message is not None:
            data["message"] = message_to_dict(self.message)
        return {
            "id": self.id,
            "time": _isoformat(self.time),
            "kind": self.kind,
            "data": data,
        }

    def matches(self, kinds: Iterable[str] | None) -> bool:
        """
        Whether the event is of one of these kinds: ``"message"`` is any event whose
        kind starts with ``message.`` (or is ``message``). None: any kind.
        """
        if not kinds:
            return True
        return any(
            self.kind == kind or self.kind.startswith(kind + ".") for kind in kinds
        )

    def __repr__(self) -> str:
        return f"Event({self.id}, {self.kind!r}, {self.data!r})"


class Subscription:
    """
    The new events of a bus, as they are published (``async for event in ...``).

    It is created with ``EventBus.subscribe()`` and must be closed with ``close()``
    (or used as a context manager). If its reader is too slow (more than ``maxsize``
    events waiting), it is closed and ``overflowed`` is True: the events it lost can
    be read with ``EventBus.list(since=...)``.
    """

    __slots__ = ("bus", "kinds", "queue", "closed", "overflowed")

    _CLOSE = object()

    def __init__(
        self, bus: "EventBus", kinds: Iterable[str] | None, maxsize: int
    ) -> None:
        self.bus = bus
        self.kinds = tuple(kinds) if kinds else None
        self.queue: asyncio.Queue[Any] = asyncio.Queue(maxsize=maxsize)
        self.closed = False
        self.overflowed = False

    def _push(self, event: Event) -> None:
        if self.closed or not event.matches(self.kinds):
            return
        try:
            self.queue.put_nowait(event)
        except asyncio.QueueFull:
            logger.warning("Event subscription too slow: it is closed")
            self.overflowed = True
            self._close()

    def _close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.bus._subscriptions.discard(self)
        # wake up the reader (there is room: one event was just read or none fits)
        try:
            self.queue.put_nowait(self._CLOSE)
        except asyncio.QueueFull:
            self.queue.get_nowait()
            self.queue.put_nowait(self._CLOSE)

    def close(self) -> None:
        """Stops receiving events: the reader gets no more of them."""
        self._close()

    async def get(self, timeout: float | None = None) -> Event | None:
        """
        The next event, waiting for it at most ``timeout`` seconds (None: no limit).

        Returns:
            Event or None: None if the timeout passed or the subscription is closed
        """
        if self.closed and self.queue.empty():
            return None
        try:
            item = await asyncio.wait_for(self.queue.get(), timeout)
        except TimeoutError:
            return None
        if item is self._CLOSE:
            return None
        return cast(Event, item)

    def __aiter__(self) -> AsyncIterator[Event]:
        return self._iterate()

    async def _iterate(self) -> AsyncIterator[Event]:
        while True:
            event = await self.get()
            if event is None:
                return
            yield event

    def __enter__(self) -> "Subscription":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()


class EventBus:
    """
    The events of an agent: the last ``size`` events of each family (the first part of
    their kind, e.g. ``message`` or ``bdi``) are kept, so that a family with many events
    does not make the agent forget the others. They are sent to the subscriptions as
    they are published.
    """

    __slots__ = (
        "_store",
        "_size",
        "_ids",
        "_subscriptions",
        "_listeners",
        "counts",
        "last_id",
    )

    def __init__(self, size: int = 5000) -> None:
        self._size = size
        self._store: dict[str, deque[Event]] = {}
        self._ids = itertools.count(1)
        self._subscriptions: set[Subscription] = set()
        self._listeners: list[Callable[[Event], None]] = []
        # how many events of each kind were published (even the ones already dropped)
        self.counts: Counter[str] = Counter()
        self.last_id = 0

    @property
    def size(self) -> int:
        """The maximum number of events kept of each family (the oldest are dropped)."""
        return self._size

    @size.setter
    def size(self, value: int) -> None:
        self._size = value
        self._store = {
            family: deque(events, maxlen=value)
            for family, events in self._store.items()
        }

    def __len__(self) -> int:
        return sum(len(events) for events in self._store.values())

    def publish(self, kind: str, message: Message | None = None, **data: Any) -> Event:
        """
        Publishes an event: it is kept and sent to every subscription and listener.

        Args:
            kind (str): what happened, e.g. ``"myapp.decision"``: a dotted name,
                whose first part groups the events (``myapp``)
            message (spade.message.Message, optional): the message of the event
            **data: its details (values that can be sent as JSON are best: the others
                are sent as strings)

        Returns:
            Event: the published event
        """
        self.last_id = next(self._ids)
        event = Event(self.last_id, kind, data, message=message)
        family = kind.split(".", 1)[0]
        store = self._store.get(family)
        if store is None:
            store = self._store[family] = deque(maxlen=self._size)
        store.append(event)
        self.counts[kind] += 1
        for subscription in tuple(self._subscriptions):
            subscription._push(event)
        for listener in self._listeners:
            try:
                listener(event)
            except Exception:  # a listener must not break the agent
                logger.exception("Error in event listener %s", listener)
        return event

    def list(
        self,
        since: int | None = None,
        kinds: Iterable[str] | None = None,
        limit: int | None = None,
        where: Callable[[Event], bool] | None = None,
        each: int | None = None,
    ) -> list[Event]:
        """
        The events kept, oldest first.

        Args:
            since (int, optional): only the events after the one with this id
            kinds (list of str, optional): only the events of these kinds (``"message"``
                is any ``message.*`` event)
            limit (int, optional): only the last ``limit`` events
            where (callable, optional): only the events for which it returns True
            each (int, optional): only the last ``each`` events of each family
        """
        stores: Iterable[deque[Event]] = self._store.values()
        if kinds:
            kinds = tuple(kinds)
            families = {kind.split(".", 1)[0] for kind in kinds}
            stores = [self._store[f] for f in families if f in self._store]

        def select(events: Iterable[Event]) -> Iterable[Event]:
            if since:
                events = (e for e in events if e.id > since)
            if kinds:
                events = (e for e in events if e.matches(kinds))
            if where is not None:
                events = filter(where, events)
            return events

        events: Iterable[Event]
        if each is not None:
            parts = [
                list(select(store))[-each:] if each > 0 else [] for store in stores
            ]
            events = heapq.merge(*parts, key=lambda e: e.id)
        else:
            stores = list(stores)
            if len(stores) == 1:
                events = select(stores[0])
            else:
                events = select(heapq.merge(*stores, key=lambda e: e.id))
        result = list(events)
        if limit is not None:
            result = result[-limit:] if limit > 0 else []
        return result

    def subscribe(
        self, kinds: Iterable[str] | None = None, maxsize: int = 1000
    ) -> Subscription:
        """
        Follows the new events (of these kinds, or of every kind)::

            with agent.events.subscribe(["message"]) as subscription:
                async for event in subscription:
                    ...

        It must be used in the event loop of the agent.
        """
        subscription = Subscription(self, kinds, maxsize)
        self._subscriptions.add(subscription)
        return subscription

    def add_listener(self, listener: Callable[[Event], None]) -> None:
        """Runs ``listener(event)`` (a function, not a coroutine) for each new event."""
        self._listeners.append(listener)

    def remove_listener(self, listener: Callable[[Event], None]) -> None:
        self._listeners.remove(listener)

    def close_subscriptions(self) -> None:
        """Closes every subscription (e.g. when the agent stops)."""
        for subscription in tuple(self._subscriptions):
            subscription.close()

    def reset(self) -> None:
        """Forgets the events kept (and the counts); the ids keep increasing."""
        self._store.clear()
        self.counts.clear()

    # Helpers to publish the events of SPADE

    def behaviour_event(self, kind: str, behaviour: "Behaviour", **data: Any) -> Event:
        return self.publish(kind, behaviour=behaviour_ref(behaviour), **data)


def behaviour_ref(behaviour: "Behaviour") -> dict[str, Any]:
    """How an event names a behaviour: its id, its name and its class."""
    return {
        "id": behaviour.id,
        "name": str(behaviour),
        "class": type(behaviour).__name__,
    }
