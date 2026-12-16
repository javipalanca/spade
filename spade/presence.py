import asyncio
from collections.abc import Awaitable, Callable
from enum import Enum
from typing import TYPE_CHECKING, Any

from slixmpp import JID
from slixmpp.stanza import Presence

from .events import EventBus, EventKind

if TYPE_CHECKING:
    from .agent import Agent


class ContactNotFound(Exception):
    pass


class PresenceNotFound(Exception):
    pass


class PresenceShow(Enum):
    EXTENDED_AWAY = "xa"
    AWAY = "away"
    CHAT = "chat"
    DND = "dnd"
    NONE = "none"


class PresenceType(Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    ERROR = "error"
    PROBE = "probe"
    SUBSCRIBE = "subscribe"
    SUBSCRIBED = "subscribed"
    UNSUBSCRIBE = "unsubscribe"
    UNSUBSCRIBED = "unsubscribed"


class PresenceInfo:
    __slots__ = ("type", "show", "status", "priority")

    def __init__(
        self,
        presence_type: PresenceType,
        show: PresenceShow,
        status: str | None = "",
        priority: int = 0,
    ) -> None:
        self.type = presence_type
        self.show = show
        self.status = status
        self.priority = priority

    def is_available(self) -> bool:
        return self.type == PresenceType.AVAILABLE

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, PresenceInfo):
            return False
        return (
            self.type == other.type
            and self.show == other.show
            and self.status == other.status
            and self.priority == other.priority
        )

    def __ne__(self, other: object) -> bool:
        return not self.__eq__(other)

    def __str__(self) -> str:
        return f"PresenceInfo(Type: {self.type}, Show: {self.show}, Status: {self.status}, Priority: {self.priority})"

    def __repr__(self) -> str:
        return str(self)


class Contact:
    __slots__ = (
        "jid",
        "name",
        "subscription",
        "ask",
        "groups",
        "resources",
        "current_presence",
        "last_presence",
    )

    def __init__(
        self, jid: JID, name: str, subscription: str, ask: str, groups: list[str]
    ) -> None:
        self.jid = jid
        self.name = name
        self.subscription = subscription
        self.ask = ask
        self.groups = groups
        self.resources: dict[str, PresenceInfo] = {}
        self.current_presence: PresenceInfo | None = None
        self.last_presence: PresenceInfo | None = None

    def update_presence(self, resource: str, presence_info: PresenceInfo) -> None:
        # Update the current presence automatically based on priority
        if presence_info == self.resources.get(resource):
            return
        self.resources[resource] = presence_info
        # an available resource wins over the unavailable ones, whatever priority
        new_presence = max(
            self.resources.values(),
            key=lambda p: (p.is_available(), p.priority),
            default=None,
        )
        if new_presence != self.current_presence:
            self.last_presence = self.current_presence
            self.current_presence = new_presence

    def get_presence(self, resource: str | None = None) -> PresenceInfo:
        if resource:
            if resource in self.resources:
                return self.resources[resource]
            else:
                raise KeyError(
                    f"Resource '{resource}' not found for contact {self.jid}."
                )
        if self.current_presence:
            return self.current_presence
        raise PresenceNotFound(
            f"No presence information available for contact {self.jid}."
        )

    def update_subscription(self, subscription: str, ask: str) -> None:
        self.subscription = subscription
        self.ask = ask

    def is_available(self) -> bool:
        return (
            self.current_presence is not None
            and self.current_presence.type == PresenceType.AVAILABLE
        )

    def is_subscribed(self) -> bool:
        return self.subscription in ["both", "to"] or self.ask == "subscribe"

    def __str__(self) -> str:
        return f"Contact(JID: {self.jid}, Name: {self.name}, Presence: {self.current_presence})"

    def __repr__(self) -> str:
        return str(self)


def _presence_dict(presence: PresenceInfo) -> dict[str, Any]:
    return {
        "type": presence.type.value,
        "show": presence.show.value,
        "status": presence.status,
        "priority": presence.priority,
    }


# a user callback of the presence manager may be a function or a coroutine function
SubscriptionCallback = Callable[[str], Awaitable[None] | None]
PresenceChangeCallback = Callable[
    [str, PresenceInfo, PresenceInfo | None], Awaitable[None] | None
]
PresenceReceivedCallback = Callable[[Presence], Awaitable[None] | None]


def _is_barrier_presence(presence: Presence) -> bool:
    from .barrier import NAMESPACE
    from .barrier_groups import NAMESPACE as GROUPS

    xml = getattr(presence, "xml", None)
    return xml is not None and (
        xml.find(f"{{{NAMESPACE}}}barrier") is not None
        or xml.find(f"{{{GROUPS}}}barrier") is not None
    )


class PresenceManager:
    __slots__ = (
        "contacts",
        "agent",
        "current_presence",
        "approve_all",
        "pending_subscriptions",
        "on_subscribe",
        "on_subscribed",
        "on_unsubscribe",
        "on_unsubscribed",
        "on_presence_received",
        "on_available",
        "on_unavailable",
    )

    on_subscribe: SubscriptionCallback
    on_subscribed: SubscriptionCallback
    on_unsubscribe: SubscriptionCallback
    on_unsubscribed: SubscriptionCallback
    on_presence_received: PresenceReceivedCallback
    on_available: PresenceChangeCallback
    on_unavailable: PresenceChangeCallback

    def __init__(self, agent: "Agent", approve_all: bool = False) -> None:
        self.contacts: dict[str, Contact] = {}
        self.agent = agent
        self.current_presence: PresenceInfo | None = None
        self.approve_all = approve_all
        # the JIDs that asked to subscribe to our presence and are not yet answered
        self.pending_subscriptions: set[str] = set()

        callbacks = (
            "on_subscribe",
            "on_subscribed",
            "on_unsubscribe",
            "on_unsubscribed",
            "on_presence_received",
            "on_available",
            "on_unavailable",
        )
        for name in callbacks:
            if getattr(type(self), name) is getattr(PresenceManager, name):
                setattr(self, name, getattr(self, f"_default_{name}"))

        # Adding event handlers to handle incoming presence and subscription events
        self.agent.client.add_event_handler("presence_available", self.handle_presence)
        self.agent.client.add_event_handler(
            "presence_unavailable", self.handle_presence
        )
        self.agent.client.add_event_handler("changed_status", self.handle_presence)
        self.agent.client.add_event_handler(
            "presence_subscribe", self.handle_subscription
        )
        self.agent.client.add_event_handler(
            "presence_subscribed", self.handle_subscription
        )
        self.agent.client.add_event_handler(
            "presence_unsubscribe", self.handle_subscription
        )
        self.agent.client.add_event_handler(
            "presence_unsubscribed", self.handle_subscription
        )
        self.agent.client.add_event_handler("roster_update", self.handle_roster_update)

    def _publish(self, kind: str, **data: Any) -> None:
        """Publishes an event of the presence in the events of the agent."""
        events = getattr(self.agent, "events", None)
        if isinstance(events, EventBus):
            events.publish(kind, **data)

    def _call(self, callback: Callable[..., Any], *args: Any) -> None:
        """Runs a user callback: a coroutine function is run as a task of the agent."""
        result = callback(*args)
        if asyncio.iscoroutine(result):
            self.agent.submit(result)

    def is_available(self) -> bool:
        return (
            self.current_presence is not None and self.current_presence.is_available()
        )

    def get_presence(self) -> PresenceInfo | None:
        return self.current_presence

    def get_show(self) -> PresenceShow:
        return (
            self.current_presence.show if self.current_presence else PresenceShow.NONE
        )

    def get_status(self) -> str | None:
        return self.current_presence.status if self.current_presence else None

    def get_priority(self) -> int:
        return self.current_presence.priority if self.current_presence else 0

    def handle_presence(self, presence: Presence) -> None:
        jid = presence["from"]
        peer_jid = str(jid)
        bare_jid = jid.bare
        if bare_jid == self.agent.jid.bare:
            return
        if bare_jid not in self.contacts and _is_barrier_presence(presence):
            return  # an agent at a barrier (see spade.barrier), not a contact
        resource = presence["from"].resource
        presence_type = presence["type"]
        # Normalise the value of `type` if it is a show
        if presence_type in [show.value for show in PresenceShow]:
            presence_type = PresenceType.AVAILABLE
        presence_type = PresenceType(presence_type)

        show = PresenceShow(presence.get("show", "none"))
        status = presence.get("status")
        priority = int(presence.get("priority", 0))

        name = presence.name if presence.name else peer_jid
        presence_info = PresenceInfo(presence_type, show, status, priority)
        previous = (
            self.contacts[bare_jid].resources.get(resource)
            if bare_jid in self.contacts
            else None
        )
        if bare_jid not in self.contacts:
            # Create a new contact if it doesn't exist
            self.contacts[bare_jid] = Contact(
                jid=JID(peer_jid), name=name, subscription="none", ask="", groups=[]
            )
        # Update the presence of the contact
        self.contacts[bare_jid].update_presence(resource, presence_info)
        if presence_info != previous:
            self._publish(
                EventKind.PRESENCE_CHANGED,
                jid=bare_jid,
                resource=resource,
                **_presence_dict(presence_info),
            )
        # Call user-defined handler
        if presence_type == PresenceType.AVAILABLE:
            self._call(
                self.on_available,
                peer_jid,
                presence_info,
                self.contacts[bare_jid].last_presence,
            )
        elif presence_type == PresenceType.UNAVAILABLE:
            self._call(
                self.on_unavailable,
                peer_jid,
                presence_info,
                self.contacts[bare_jid].last_presence,
            )

        self._call(self.on_presence_received, presence)

    def handle_subscription(self, presence: Presence) -> None:
        peer_jid = presence["from"].bare
        subscription_type = presence["type"]

        if peer_jid not in self.contacts:
            # Create a new contact if it doesn't exist
            self.contacts[peer_jid] = Contact(
                jid=JID(peer_jid),
                name=peer_jid,
                subscription="none",
                ask="",
                groups=[],
            )

        self._publish(
            EventKind.SUBSCRIPTION, jid=peer_jid, type=subscription_type, direction="in"
        )
        # Call user-defined handler or automatically approve if approve_all is True
        already_shared = self.contacts[peer_jid].subscription in ("from", "both")
        if subscription_type == "subscribe" and not (
            self.approve_all or already_shared
        ):
            self.pending_subscriptions.add(peer_jid)
        elif subscription_type == "unsubscribe":
            self.pending_subscriptions.discard(peer_jid)
        if subscription_type == "subscribe" and self.approve_all:
            self.approve_subscription(peer_jid)
            self._call(self.on_subscribe, peer_jid)
        elif subscription_type == "subscribe":
            self._call(self.on_subscribe, peer_jid)
        elif subscription_type == "subscribed":
            self.subscribed(peer_jid)
            self._call(self.on_subscribed, peer_jid)
        elif subscription_type == "unsubscribe":
            self._call(self.on_unsubscribe, peer_jid)
        elif subscription_type == "unsubscribed":
            self.unsubscribed(peer_jid)
            self._call(self.on_unsubscribed, peer_jid)

    def handle_roster_update(self, event: Any) -> None:
        """Executed when the roster is received or updated."""

        roster = event["roster"]
        for item in roster:
            bare_jid = item.get_jid().bare
            name = item.get("name", bare_jid)
            subscription = item.get("subscription", "none")
            ask = item.get("ask", "none")
            groups = item.get_groups()

            # Storing contact information in the internal structure
            if bare_jid not in self.contacts:
                self.contacts[bare_jid] = Contact(
                    jid=JID(bare_jid),
                    name=name,
                    subscription=subscription,
                    ask=ask,
                    groups=groups,
                )
            else:
                self.contacts[bare_jid].name = name
                self.contacts[bare_jid].subscription = subscription
                self.contacts[bare_jid].ask = ask
                self.contacts[bare_jid].groups = groups
            if subscription in ("from", "both"):  # it already sees our presence
                self.pending_subscriptions.discard(bare_jid)
        self._publish(EventKind.ROSTER, contacts=len(self.contacts))

    def get_contact_presence(
        self, jid: str | JID, resource: str | None = None
    ) -> PresenceInfo:
        if isinstance(jid, JID):
            jid = jid.bare
        else:
            jid = JID(jid).bare
        if jid in self.contacts:
            return self.contacts[jid].get_presence(resource)
        else:
            raise ContactNotFound(f"Contact with JID '{jid}' not found.")

    def get_contact(self, jid: str | JID) -> Contact:
        if isinstance(jid, JID):
            jid = jid.bare
        else:
            jid = JID(jid).bare
        if jid in self.contacts:
            return self.contacts[jid]
        else:
            raise ContactNotFound(f"Contact with JID '{jid}' not found.")

    def get_contacts(self) -> dict[str, Contact]:
        return {jid: c for jid, c in self.contacts.items() if c.is_subscribed()}

    def set_presence(
        self,
        presence_type: PresenceType = PresenceType.AVAILABLE,
        show: PresenceShow = PresenceShow.CHAT,
        status: str | None = "",
        priority: int = 0,
    ) -> None:
        # This method could be used to set the presence for the local user
        self.current_presence = PresenceInfo(presence_type, show, status, priority)
        self._publish(EventKind.PRESENCE_OWN, **_presence_dict(self.current_presence))
        # Send the presence stanza to the server
        self.agent.client.send_presence(
            ptype=presence_type.value,  # type: ignore[arg-type]  # "available" too
            pshow=show.value,
            pstatus=status,
            ppriority=priority,
        )

    def set_available(self) -> None:
        # Method to set presence to available
        self.set_presence(PresenceType.AVAILABLE)

    def set_unavailable(self) -> None:
        # Method to set presence to unavailable
        self.set_presence(PresenceType.UNAVAILABLE, PresenceShow.NONE, None, 0)

    def subscribe(self, jid: str) -> None:
        # Logic to send a subscription request to a contact
        if jid not in self.contacts:
            self.contacts[jid] = Contact(
                jid=JID(jid), name=jid, subscription="to", ask="subscribe", groups=[]
            )
        else:
            if self.contacts[jid].subscription == "from":
                self.contacts[jid].update_subscription("from", "subscribe")
            else:
                self.contacts[jid].update_subscription("to", "subscribe")
        # Send the subscription stanza to the server
        self.agent.client.send_presence(pto=jid, ptype="subscribe")
        self._publish(
            EventKind.SUBSCRIPTION, jid=jid, type="subscribe", direction="out"
        )

    def subscribed(self, jid: str) -> None:
        # Logic to update contact subscription with subscribe
        if jid not in self.contacts:
            self.contacts[jid] = Contact(
                jid=JID(jid), name=jid, subscription="to", ask="", groups=[]
            )
        else:
            if (
                self.contacts[jid].subscription == "none"
                and self.contacts[jid].ask == "subscribe"
            ):
                self.contacts[jid].update_subscription("to", "")
            elif (
                self.contacts[jid].subscription == "from"
                and self.contacts[jid].ask == "subscribe"
            ):
                self.contacts[jid].update_subscription("both", "")

    def unsubscribe(self, jid: str) -> None:
        # Logic to send an unsubscription request to a contact
        if jid in self.contacts:
            if self.contacts[jid].subscription == "both":
                self.contacts[jid].update_subscription("from", "")
            elif self.contacts[jid].subscription == "to":
                self.contacts[jid].update_subscription("none", "")
        # Send the unsubscription stanza to the server
        self.agent.client.send_presence(pto=jid, ptype="unsubscribe")
        self._publish(
            EventKind.SUBSCRIPTION, jid=jid, type="unsubscribe", direction="out"
        )

    def unsubscribed(self, jid: str) -> None:
        """
        The contact cancelled (or denied) our subscription to its presence: we no
        longer receive its presence (RFC 6121, 3.2). Its subscription to our presence
        does not change.
        """
        if jid not in self.contacts:
            self.contacts[jid] = Contact(
                jid=JID(jid), name=jid, subscription="none", ask="", groups=[]
            )
        else:
            contact = self.contacts[jid]
            if contact.subscription == "both":
                contact.update_subscription("from", "")
            elif contact.subscription == "to":
                contact.update_subscription("none", "")
            else:  # "none" or "from": a pending subscription request was denied
                contact.update_subscription(contact.subscription, "")

    def approve_subscription(self, jid: str) -> None:
        # Logic to approve a subscription request
        if jid in self.contacts:
            if self.contacts[jid].subscription == "to":
                self.contacts[jid].update_subscription("both", "")
            else:
                self.contacts[jid].update_subscription("from", "")
        self.pending_subscriptions.discard(jid)
        # Send the subscribed stanza to the server
        self.agent.client.send_presence(pto=jid, ptype="subscribed")
        self._publish(
            EventKind.SUBSCRIPTION, jid=jid, type="subscribed", direction="out"
        )

    def reject_subscription(self, jid: str) -> None:
        """
        Rejects a request to subscribe to our presence (or cancels a subscription
        already approved): the contact no longer receives our presence.
        """
        self.pending_subscriptions.discard(jid)
        if jid in self.contacts:
            contact = self.contacts[jid]
            if contact.subscription == "both":
                contact.update_subscription("to", contact.ask)
            elif contact.subscription == "from":
                contact.update_subscription("none", contact.ask)
        self.agent.client.send_presence(pto=jid, ptype="unsubscribed")
        self._publish(
            EventKind.SUBSCRIPTION, jid=jid, type="unsubscribed", direction="out"
        )

    # User-overridable methods
    def _default_on_subscribe(self, peer_jid: str) -> None:
        pass

    def _default_on_subscribed(self, peer_jid: str) -> None:
        pass

    def _default_on_unsubscribe(self, peer_jid: str) -> None:
        pass

    def _default_on_unsubscribed(self, peer_jid: str) -> None:
        pass

    def _default_on_presence_received(self, presence: Presence) -> None:
        pass

    def _default_on_available(
        self,
        peer_jid: str,
        presence_info: PresenceInfo,
        last_presence: PresenceInfo | None,
    ) -> None:
        pass

    def _default_on_unavailable(
        self,
        peer_jid: str,
        presence_info: PresenceInfo,
        last_presence: PresenceInfo | None,
    ) -> None:
        pass
