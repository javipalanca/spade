"""
OpenTelemetry for SPADE: the messages of the agents (and the states of their FSMs)
as spans of distributed traces, which Jaeger, Grafana Tempo, Langfuse, Phoenix... show.

It needs OpenTelemetry (``pip install spade[otel]``) and a tracer provider with an
exporter (see the documentation of OpenTelemetry)::

    import spade.otel

    spade.otel.instrument()  # every agent of the process, now and later

The context of the trace travels in the metadata of the messages (W3C
``traceparent`` and ``tracestate``, as SPADE-LLM does), even to agents of other
processes or machines: a conversation between several agents is one trace. Each
message sent is a span (``send <performative>``, of kind ``PRODUCER``), each message
received by a behaviour is another (``receive <performative>``, ``CONSUMER``) and
what the behaviour sends after receiving it belongs to its trace.
"""

import logging
from collections.abc import Iterable
from typing import TYPE_CHECKING, Any

from .container import Container
from .events import Event, EventKind
from .message import Message

if TYPE_CHECKING:
    from .agent import Agent

logger = logging.getLogger("spade.otel")

try:
    from opentelemetry import context as otel_context
    from opentelemetry import propagate, trace
    from opentelemetry.trace import SpanKind, Status, StatusCode

    HAS_OTEL = True
except ImportError:  # pragma: no cover (tested without OpenTelemetry in the CI)
    HAS_OTEL = False

# the metadata of the messages with the context of the trace (W3C Trace Context)
TRACE_METADATA_KEYS = ("traceparent", "tracestate")

TRACER_NAME = "spade"


def trace_id(msg: Message) -> str | None:
    """The id of the trace of a message (from its ``traceparent``), if it has one."""
    parent = msg.metadata.get("traceparent") if msg.metadata else None
    if not parent:
        return None
    parts = str(parent).split("-")
    return parts[1] if len(parts) >= 4 and len(parts[1]) == 32 else None


def _attributes(msg: Message, agent: str | None) -> dict[str, Any]:
    attributes: dict[str, Any] = {
        "messaging.system": "xmpp",
        "messaging.destination.name": str(msg.to.bare) if not msg.empty_to() else "",
        "spade.sender": str(msg.sender.bare) if not msg.empty_sender() else "",
        "spade.agent": agent or "",
    }
    if msg.thread:
        attributes["messaging.message.conversation_id"] = msg.thread
    for key, value in (msg.metadata or {}).items():
        if key not in TRACE_METADATA_KEYS:
            attributes[f"spade.metadata.{key}"] = str(value)
    if msg.body:
        attributes["messaging.message.body.size"] = len(msg.body.encode())
    return attributes


def _name(verb: str, msg: Message) -> str:
    performative = (msg.metadata or {}).get("performative")
    return f"{verb} {performative}" if performative else verb


def _agent_of(sender: Any) -> "Agent | None":
    # the sender of a message is a behaviour (its agent) or an agent
    agent = getattr(sender, "agent", None)
    if agent is not None:
        return agent  # type: ignore[no-any-return,unused-ignore]
    return sender if hasattr(sender, "jid") else None


class Instrumentation:
    """
    What ``instrument()`` installs: a hook of the messages of the container and a
    listener of the events of its agents.
    """

    def __init__(
        self,
        container: Container,
        tracer_provider: Any = None,
        fsm: bool = True,
        events: Iterable[str] = (),
    ) -> None:
        from . import __version__

        self.container = container
        self.tracer = trace.get_tracer(TRACER_NAME, __version__, tracer_provider)
        self.fsm = fsm
        self.events = tuple(events)
        self._listening: dict[int, tuple["Agent", Any]] = {}
        self._states: dict[tuple[int, int], Any] = {}  # (agent, behaviour): span

    def install(self) -> None:
        self.container.add_message_hook(self)
        self.container.add_listener(self._on_agent)
        for agent in self.container.agents:
            self._follow(agent)

    def uninstall(self) -> None:
        self.container.remove_message_hook(self)
        self.container.remove_listener(self._on_agent)
        for agent, listener in self._listening.values():
            if listener in agent.events._listeners:
                agent.events.remove_listener(listener)
        self._listening.clear()
        for span in self._states.values():
            span.end()
        self._states.clear()

    # Messages

    def on_send(self, msg: Message, sender: Any) -> None:
        agent = _agent_of(sender)
        jid = str(agent.jid.bare) if agent is not None else None
        span = self.tracer.start_span(
            _name("send", msg), kind=SpanKind.PRODUCER, attributes=_attributes(msg, jid)
        )
        try:
            carrier: dict[str, str] = {}
            propagate.inject(carrier, context=trace.set_span_in_context(span))
            for key in TRACE_METADATA_KEYS:
                if key in carrier:
                    msg.set_metadata(key, carrier[key])
        finally:
            span.end()

    def on_receive(self, msg: Message, behaviour: Any) -> None:
        carrier = {
            key: str(msg.metadata[key])
            for key in TRACE_METADATA_KEYS
            if msg.metadata and msg.metadata.get(key)
        }
        parent = propagate.extract(carrier) if carrier else None
        agent = getattr(behaviour, "agent", None)
        jid = str(agent.jid.bare) if agent is not None else None
        attributes = _attributes(msg, jid)
        attributes["spade.behaviour"] = str(behaviour)
        span = self.tracer.start_span(
            _name("receive", msg),
            context=parent,
            kind=SpanKind.CONSUMER,
            attributes=attributes,
        )
        span.end()
        # what the behaviour does next (e.g. its reply) belongs to the trace
        otel_context.attach(trace.set_span_in_context(span))

    # Events of the agents

    def _on_agent(self, agent: "Agent", registered: bool) -> None:
        if registered:
            self._follow(agent)

    def _follow(self, agent: "Agent") -> None:
        if not (self.fsm or self.events) or id(agent) in self._listening:
            return
        events = getattr(agent, "events", None)
        if events is None:  # pragma: no cover (an agent being built)
            return

        def listener(event: Event) -> None:
            try:
                self._on_event(agent, event)
            except Exception:  # pragma: no cover (tracing must not break the agent)
                logger.exception("Error tracing the event %s", event)

        self._listening[id(agent)] = (agent, listener)
        events.add_listener(listener)

    def _on_event(self, agent: "Agent", event: Event) -> None:
        jid = str(agent.jid.bare)
        behaviour = event.data.get("behaviour")
        if self.fsm and isinstance(behaviour, dict):
            key = (id(agent), behaviour["id"])
            if event.kind == EventKind.FSM_STATE:
                previous = self._states.pop(key, None)
                if previous is not None:
                    previous.end()
                self._states[key] = self.tracer.start_span(
                    f"state {event.data.get('state')}",
                    attributes={
                        "spade.agent": jid,
                        "spade.behaviour": behaviour["name"],
                        "spade.fsm.state": str(event.data.get("state")),
                    },
                )
                return
            if event.kind == EventKind.BEHAVIOUR_ENDED:
                span = self._states.pop(key, None)
                if span is not None:
                    span.end()
        if self.events and event.matches(self.events):
            span = self.tracer.start_span(
                event.kind,
                attributes={
                    "spade.agent": jid,
                    **{
                        f"spade.{k}": v
                        if isinstance(v, (str, bool, int, float))
                        else str(v)
                        for k, v in event.data.items()
                        if v is not None
                    },
                },
            )
            if event.kind == "log" and event.data.get("levelno", 0) >= logging.ERROR:
                span.set_status(Status(StatusCode.ERROR, event.data.get("text", "")))
            span.end()


_instrumentation: "Instrumentation | None" = None


def instrument(
    tracer_provider: Any = None,
    fsm: bool = True,
    events: Iterable[str] = (),
) -> Instrumentation:
    """
    Traces the messages of every agent of the process (the ones that exist and the
    ones created later) with OpenTelemetry.

    Args:
        tracer_provider: the tracer provider (by default, the global one).
        fsm: a span for each state that the FSM behaviours run.
        events: other events traced as spans, by kind or family, e.g.
            ``["presence", "bdi", "log"]``.

    Returns:
        The instrumentation (``uninstrument()`` removes it).

    Raises:
        ImportError: if OpenTelemetry is not installed.
    """
    global _instrumentation
    if not HAS_OTEL:
        raise ImportError(
            "spade.otel needs OpenTelemetry: pip install spade[otel] "
            "(or opentelemetry-api and opentelemetry-sdk)"
        )
    uninstrument()
    _instrumentation = Instrumentation(Container(), tracer_provider, fsm, events)
    _instrumentation.install()
    return _instrumentation


def uninstrument() -> None:
    """Stops tracing the agents."""
    global _instrumentation
    if _instrumentation is not None:
        _instrumentation.uninstall()
        _instrumentation = None
