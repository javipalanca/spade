# coding=utf-8
import datetime
import itertools
from collections import deque
from typing import Deque, List, Optional, Tuple

from slixmpp import JID

from .message import Message


def _agent_in_msg(agent, msg):
    to = msg.to.bare if msg.to else None
    sender = msg.sender.bare if msg.sender else None
    return to == agent or sender == agent


class TraceStore(object):
    """Stores and allows queries about events."""

    __slots__ = ("store",)

    def __init__(self, size: int):
        # newest event first; the oldest ones are dropped beyond ``size``
        self.store: Deque[Tuple[datetime.datetime, Message, Optional[str]]] = deque(
            maxlen=size
        )

    @property
    def size(self) -> int:
        """Maximum number of events stored (the oldest ones are dropped)."""
        return self.store.maxlen

    @size.setter
    def size(self, value: int) -> None:
        self.store = deque(itertools.islice(self.store, value), maxlen=value)

    def reset(self) -> None:
        """Resets the trace store"""
        self.store.clear()

    def append(self, event: Message, category: Optional[str] = None) -> None:
        """
        Adds a new event to the trace store.
        The event may hava a category

        Args:
          event (spade.message.Message): the event to be stored
          category (str, optional): a category to classify the event (Default value = None)

        """
        self.store.appendleft((datetime.datetime.now(), event, category))

    def len(self) -> int:
        """
        Length of the store

        Returns:
          int: the size of the trace store

        """
        return len(self.store)

    def all(
        self, limit: Optional[int] = None
    ) -> List[Tuple[datetime.datetime, Message, Optional[str]]]:
        """
        Returns all the events, until a limit if defined

        Args:
          limit (int, optional): the max length of the events to return (Default value = None)

        Returns:
          list: a list of events

        """
        return list(itertools.islice(self.store, limit))[::-1]

    def received(
        self, limit: Optional[int] = None
    ) -> List[Tuple[datetime.datetime, Message, Optional[str]]]:
        """
        Returns all the events that have been received (excluding sent events), until a limit if defined

        Args:
          limit (int, optional): the max length of the events to return (Default value = None)

        Returns:
          list: a list of received events

        """
        return list(
            itertools.islice(
                (itertools.filterfalse(lambda x: x[1].sent, self.store)), limit
            )
        )[::-1]

    def filter(
        self,
        limit: Optional[int] = None,
        to: Optional[str] = None,
        category: Optional[str] = None,
    ) -> List[Tuple[datetime.datetime, Message, Optional[str]]]:
        """
        Returns the events that match the filters

        Args:
          limit (int, optional): the max length of the events to return (Default value = None)
          to (str, optional): only events that have been sent or received by 'to' (Default value = None)
          category (str, optional): only events belonging to the category (Default value = None)

        Returns:
          list: a list of filtered events

        """
        if category and not to:
            msg_slice = itertools.islice(
                (x for x in self.store if x[2] == category), limit
            )
        elif to and not category:
            to = JID(to)
            msg_slice = itertools.islice(
                (x for x in self.store if _agent_in_msg(to, x[1])), limit
            )
        elif to and category:
            to = JID(to)
            msg_slice = itertools.islice(
                (x for x in self.store if _agent_in_msg(to, x[1]) and x[2] == category),
                limit,
            )
        else:
            msg_slice = self.all(limit=limit)
            return msg_slice

        return list(msg_slice)[::-1]
