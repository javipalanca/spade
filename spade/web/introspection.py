"""What the web interface shows of an agent: its state as dicts that can be sent as JSON."""

import datetime
from collections import OrderedDict
from typing import TYPE_CHECKING, Any

from ..behaviour import (
    Behaviour,
    CyclicBehaviour,
    FSMBehaviour,
    OneShotBehaviour,
    PeriodicBehaviour,
    TimeoutBehaviour,
    _describe,
)
from ..events import Event, EventKind
from ..presence import Contact, PresenceInfo
from ..template import (
    ANDTemplate,
    BaseTemplate,
    NOTTemplate,
    ORTemplate,
    Template,
    XORTemplate,
)

if TYPE_CHECKING:
    from ..agent import Agent

# the kinds of behaviour, most specific first
_KINDS: tuple[type[Behaviour], ...] = (
    FSMBehaviour,
    TimeoutBehaviour,
    PeriodicBehaviour,
    OneShotBehaviour,
    CyclicBehaviour,
)


def _time(value: datetime.datetime | None) -> str | None:
    return value.astimezone().isoformat(timespec="milliseconds") if value else None


def _doc(obj: Any) -> str | None:
    """The first paragraph of the docstring of the class of an object (if it has one)."""
    cls = type(obj)
    doc = cls.__dict__.get("__doc__")
    if not doc:
        return None
    return doc.strip().split("\n\n")[0].strip() or None


def template_summary(template: BaseTemplate) -> str:
    """
    A template as people read it: only what it checks, e.g.
    ``performative=request AND sender=bob@localhost``.
    """
    operators = {ANDTemplate: "AND", ORTemplate: "OR", XORTemplate: "XOR"}
    for cls, operator in operators.items():
        if isinstance(template, cls):
            parts: tuple[BaseTemplate, BaseTemplate] = (
                template.expr1,  # type: ignore[attr-defined]
                template.expr2,  # type: ignore[attr-defined]
            )
            return f" {operator} ".join(
                f"({template_summary(p)})"
                if isinstance(p, tuple(operators)) and not isinstance(p, cls)
                else template_summary(p)
                for p in parts
            )
    if isinstance(template, NOTTemplate):
        inner = template_summary(template.expr)
        return f"NOT ({inner})" if " " in inner else f"NOT {inner}"
    if isinstance(template, Template):
        checks = []
        if not template.empty_to():
            checks.append(f"to={template.to}")
        if not template.empty_sender():
            checks.append(f"sender={template.sender}")
        if template.thread:
            checks.append(f"thread={template.thread}")
        if template.body:
            checks.append(f"body={template.body!r}")
        checks.extend(f"{key}={value}" for key, value in template.metadata.items())
        return " AND ".join(checks) if checks else "any message"
    return str(template)


def behaviour_kind(behaviour: Behaviour) -> str:
    for kind in _KINDS:
        if isinstance(behaviour, kind):
            return kind.__name__
    return "Behaviour"


def behaviour_status(behaviour: Behaviour) -> str:
    """running, killed, done or waiting (added, but its agent is not started)."""
    if behaviour.is_killed():
        return "killed"
    ended = behaviour.ended_at is not None and not behaviour.is_running
    if ended or (behaviour._is_done is not None and behaviour.is_done()):
        return "done"
    if behaviour.is_running and behaviour.agent is not None:
        if behaviour.agent.is_alive():
            return "running"
    return "waiting"


def behaviour_info(behaviour: Behaviour) -> dict[str, Any]:
    """Everything the web interface shows of a behaviour."""
    status = behaviour_status(behaviour)
    info: dict[str, Any] = {
        "id": behaviour.id,
        "name": str(behaviour),
        "class": type(behaviour).__name__,
        "module": type(behaviour).__module__,
        "doc": _doc(behaviour),
        "kind": behaviour_kind(behaviour),
        "status": status,
        "mailbox": behaviour.mailbox_size() if behaviour.queue is not None else 0,
        "template": (
            template_summary(behaviour.template) if behaviour.template else None
        ),
        "template_raw": str(behaviour.template) if behaviour.template else None,
        "started_at": _time(behaviour.started_at),
        "ended_at": _time(behaviour.ended_at),
        "exit_code": (
            _describe(behaviour._exit_code) if status in ("killed", "done") else None
        ),
    }
    if isinstance(behaviour, PeriodicBehaviour):
        info["period"] = behaviour.period.total_seconds()
        info["next_activation"] = _time(behaviour._next_activation)
    if isinstance(behaviour, TimeoutBehaviour):
        info["timeout"] = _time(behaviour._timeout)
    if isinstance(behaviour, FSMBehaviour):
        info["fsm"] = fsm_info(behaviour)
    return info


def fsm_info(fsm: FSMBehaviour) -> dict[str, Any]:
    states = list(fsm.get_states())
    transitions = [
        [source, dest] for source, dests in fsm._transitions.items() for dest in dests
    ]
    with_exit = {source for source, _ in transitions}
    return {
        "current": fsm.current_state,
        "initial": fsm.initial_state,
        "states": [
            {
                "name": name,
                "class": type(state).__name__,
                "doc": _doc(state),
                "final": name not in with_exit,
            }
            for name, state in fsm.get_states().items()
        ],
        "transitions": transitions,
        "unknown": sorted(
            {s for t in transitions for s in t if s not in fsm.get_states()}
        ),
        "count": len(states),
    }


def barrier_info(agent: Any) -> dict[str, Any] | None:
    """The barrier of the agent (see ``start(barrier=...)``), or None."""
    barrier = getattr(agent, "_barrier", None)
    if barrier is None:
        return None
    return {
        "name": barrier.name,
        "parties": sorted(barrier.jids),
        "missing": sorted(barrier.missing),
        "waiting": bool(agent.waiting_at_barrier),
    }


def presence_info(presence: PresenceInfo | None) -> dict[str, Any]:
    if presence is None:
        return {"type": "unavailable", "show": "none", "status": None, "priority": 0}
    return {
        "type": presence.type.value,
        "show": presence.show.value,
        "status": presence.status,
        "priority": presence.priority,
    }


def contact_info(contact: Contact, pending: bool = False) -> dict[str, Any]:
    return {
        "jid": str(contact.jid.bare) if contact.jid else None,
        "name": contact.name,
        "subscription": contact.subscription,
        "ask": contact.ask if contact.ask not in ("", "none", None) else None,
        "groups": list(contact.groups or []),
        "available": contact.is_available(),
        "subscribed": contact.is_subscribed(),
        "pending": pending,
        "presence": presence_info(contact.current_presence),
        "resources": [
            {"resource": resource, **presence_info(info)}
            for resource, info in contact.resources.items()
        ],
    }


def _ended_info(event: Event) -> dict[str, Any]:
    """What an event says of a behaviour that ended (and is no longer known)."""
    ref = event.data["behaviour"]
    return {
        "id": ref["id"],
        "name": ref["name"],
        "class": ref["class"],
        "module": "",
        "doc": None,
        "kind": ref["name"].split("/")[0] if "/" in ref["name"] else "Behaviour",
        "status": "killed" if event.data.get("killed") else "done",
        "mailbox": 0,
        "template": None,
        "started_at": None,
        "ended_at": event.to_dict()["time"],
        "exit_code": event.data.get("exit_code"),
    }


class AgentInspector:
    """
    The state of an agent for the web interface: its summary, behaviours and contacts.

    It remembers the last behaviours that ended (the agent forgets them), to keep
    showing them.
    """

    __slots__ = ("agent", "ended", "max_ended")

    def __init__(self, agent: "Agent", max_ended: int = 100) -> None:
        self.agent = agent
        self.ended: OrderedDict[int, dict[str, Any]] = OrderedDict()
        self.max_ended = max_ended

    def listen(self) -> None:
        """Starts remembering the behaviours that end."""
        if self._on_event not in self.agent.events._listeners:
            self.agent.events.add_listener(self._on_event)

    def _on_event(self, event: Event) -> None:
        if event.kind == EventKind.BEHAVIOUR_STARTED:
            self.ended.pop(event.data["behaviour"]["id"], None)
        elif event.kind == EventKind.BEHAVIOUR_ENDED:
            behaviour = self.find_behaviour(event.data["behaviour"]["id"])
            if behaviour is None:
                return
            self.ended[behaviour.id] = behaviour_info(behaviour)
            while len(self.ended) > self.max_ended:
                self.ended.popitem(last=False)

    def find_behaviour(self, behaviour_id: int) -> Behaviour | None:
        for behaviour in self.agent.behaviours:
            if behaviour.id == behaviour_id:
                return behaviour
        return None

    def behaviours(self) -> list[dict[str, Any]]:
        """The behaviours of the agent, and then the ones that ended."""
        alive = [behaviour_info(b) for b in self.agent.behaviours]
        ids = {b["id"] for b in alive}
        ended = [info for id, info in reversed(self.ended.items()) if id not in ids]
        ids.update(info["id"] for info in ended)
        # the ones that ended before the web interface started: what the events say
        for event in reversed(
            self.agent.events.list(kinds=[EventKind.BEHAVIOUR_ENDED])
        ):
            ref = event.data["behaviour"]
            if ref["id"] not in ids:
                ids.add(ref["id"])
                ended.append(_ended_info(event))
        return alive + ended

    def behaviour(self, behaviour_id: int) -> dict[str, Any] | None:
        behaviour = self.find_behaviour(behaviour_id)
        if behaviour is not None:
            return behaviour_info(behaviour)
        if behaviour_id in self.ended:
            return self.ended[behaviour_id]
        for event in reversed(
            self.agent.events.list(kinds=[EventKind.BEHAVIOUR_ENDED])
        ):
            if event.data["behaviour"]["id"] == behaviour_id:
                return _ended_info(event)
        return None

    def contacts(self) -> list[dict[str, Any]]:
        """Every contact of the roster (subscribed or not)."""
        presence = self.agent.presence
        if presence is None:
            return []
        pending = presence.pending_subscriptions
        contacts = [
            contact_info(c, pending=jid in pending)
            for jid, c in presence.contacts.items()
            if jid != self.agent.jid.bare
        ]
        contacts.sort(key=lambda c: (not c["available"], c["jid"] or ""))
        return contacts

    def summary(self) -> dict[str, Any]:
        agent = self.agent
        counts = agent.events.counts
        presence = agent.presence
        contacts = list(presence.contacts.values()) if presence else []
        started = agent.started_at if agent.is_alive() else None
        return {
            "jid": str(agent.jid),
            "name": agent.name,
            "class": type(agent).__name__,
            "doc": _doc(agent),
            "alive": agent.is_alive(),
            "started_at": _time(started),
            "uptime": (
                (datetime.datetime.now() - started).total_seconds() if started else None
            ),
            "presence": presence_info(presence.current_presence if presence else None),
            "messages": {
                "sent": counts[EventKind.MESSAGE_SENT],
                "received": counts[EventKind.MESSAGE_RECEIVED],
                "unmatched": counts[EventKind.MESSAGE_UNMATCHED],
            },
            "behaviours": {
                "total": len(agent.behaviours),
                "running": sum(
                    1 for b in agent.behaviours if behaviour_status(b) == "running"
                ),
            },
            "contacts": {
                "total": sum(1 for c in contacts if c.is_subscribed()),
                "available": sum(1 for c in contacts if c.is_available()),
                "pending": len(presence.pending_subscriptions) if presence else 0,
            },
            "events": {"last_id": agent.events.last_id, "size": agent.events.size},
            "barrier": barrier_info(agent),
        }
