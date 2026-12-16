import asyncio
from unittest.mock import AsyncMock, patch

import pytest

pytest.importorskip("opentelemetry.sdk")

from opentelemetry.sdk.trace import TracerProvider  # noqa: E402
from opentelemetry.sdk.trace.export import SimpleSpanProcessor  # noqa: E402
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (  # noqa: E402
    InMemorySpanExporter,
)
from opentelemetry.trace import SpanKind  # noqa: E402

import spade.otel  # noqa: E402
from spade.behaviour import CyclicBehaviour, FSMBehaviour, OneShotBehaviour, State  # noqa: E402
from spade.container import Container  # noqa: E402
from spade.message import Message  # noqa: E402
from spade.template import Template  # noqa: E402

from .factories import MockedAgentFactory  # noqa: E402


@pytest.fixture
def spans():
    Container().reset()
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    spade.otel.instrument(provider, events=["app"])
    yield exporter
    spade.otel.uninstrument()


def test_trace_id_of_a_message():
    msg = Message(metadata={"traceparent": "00-" + "a" * 32 + "-" + "b" * 16 + "-01"})
    assert spade.otel.trace_id(msg) == "a" * 32
    assert spade.otel.trace_id(Message()) is None
    assert spade.otel.trace_id(Message(metadata={"traceparent": "bad"})) is None


async def test_a_conversation_is_one_trace(spans):
    a = MockedAgentFactory(jid="a@server")
    b = MockedAgentFactory(jid="b@server")
    await a.start(auto_register=False)
    await b.start(auto_register=False)

    class Pong(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=5)
            if msg:
                reply = msg.make_reply()
                reply.set_metadata("performative", "inform")
                await self.send(reply)

    class Ping(OneShotBehaviour):
        async def run(self):
            msg = Message(to="b@server", body="ping", thread="t1")
            msg.set_metadata("performative", "request")
            await self.send(msg)
            self.reply = await self.receive(timeout=5)

    b.add_behaviour(Pong())
    ping = Ping()
    a.add_behaviour(ping, Template(metadata={"performative": "inform"}))
    await ping.join()
    assert ping.reply is not None and "traceparent" in ping.reply.metadata

    finished = spans.get_finished_spans()
    names = [s.name for s in finished]
    assert names[:4] == [
        "send request",
        "receive request",
        "send inform",
        "receive inform",
    ]
    assert len({s.context.trace_id for s in finished[:4]}) == 1
    send, receive, reply, back = finished[:4]
    assert send.kind == SpanKind.PRODUCER and receive.kind == SpanKind.CONSUMER
    assert receive.parent.span_id == send.context.span_id
    assert reply.parent.span_id == receive.context.span_id
    assert back.parent.span_id == reply.context.span_id
    assert send.attributes["messaging.destination.name"] == "b@server"
    assert send.attributes["messaging.message.conversation_id"] == "t1"
    assert send.attributes["spade.metadata.performative"] == "request"
    await a.stop()
    await b.stop()


async def test_the_states_of_a_fsm_and_other_events(spans):
    agent = MockedAgentFactory(jid="f@server")
    await agent.start(auto_register=False)

    class One(State):
        async def run(self):
            self.set_next_state("TWO")

    class Two(State):
        async def run(self):
            pass

    fsm = FSMBehaviour()
    fsm.add_state("ONE", One(), initial=True)
    fsm.add_state("TWO", Two())
    fsm.add_transition("ONE", "TWO")
    agent.add_behaviour(fsm)
    await fsm.join()
    agent.events.publish("app.decision", choice="left", detail={"x": 1})
    await asyncio.sleep(0.01)
    names = [s.name for s in spans.get_finished_spans()]
    assert "state ONE" in names and "state TWO" in names
    event = next(s for s in spans.get_finished_spans() if s.name == "app.decision")
    assert event.attributes["spade.choice"] == "left"
    assert event.attributes["spade.detail"] == "{'x': 1}"
    await agent.stop()


def test_uninstrument_removes_the_hook(spans):
    container = Container()
    assert container._message_hooks
    spade.otel.uninstrument()
    assert not container._message_hooks


def test_without_opentelemetry_instrument_says_how_to_install_it():
    with patch.object(spade.otel, "HAS_OTEL", False):
        with pytest.raises(ImportError, match="spade\\[otel\\]"):
            spade.otel.instrument()


async def test_a_failing_hook_does_not_break_the_messages():
    Container().reset()
    agent = MockedAgentFactory(jid="h@server")
    await agent.start(auto_register=False)

    class Broken:
        def on_send(self, msg, sender):
            raise RuntimeError("send")

        def on_receive(self, msg, behaviour):
            raise RuntimeError("receive")

    hook = Broken()
    Container().add_message_hook(hook)
    try:
        with patch.object(agent, "_xmpp_send", new=AsyncMock()) as xmpp:
            await agent.send(Message(to="far@away", body="x"))
        xmpp.assert_awaited_once()

        class Read(OneShotBehaviour):
            async def run(self):
                self.msg = await self.receive(timeout=1)

        reader = Read()
        agent.add_behaviour(reader)
        agent.dispatch(Message(sender="far@away", to="h@server", body="y"))
        await reader.join()
        assert reader.msg.body == "y"
    finally:
        Container().remove_message_hook(hook)
        await agent.stop()


def test_the_agent_of_the_sender_of_a_message():
    from types import SimpleNamespace

    agent = SimpleNamespace(jid="a@server")
    assert spade.otel._agent_of(SimpleNamespace(agent=agent)) is agent  # a behaviour
    assert spade.otel._agent_of(agent) is agent
    assert spade.otel._agent_of(object()) is None


async def test_the_agents_that_exist_before_instrument_are_traced_too():
    Container().reset()
    agent = MockedAgentFactory(jid="early@server")
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    spade.otel.instrument(provider, events=["app", "log"])
    try:
        agent.events.publish("app.hello")
        agent.events.publish("log", levelno=40, text="it failed")
        hello, failed = exporter.get_finished_spans()
        assert (
            hello.name == "app.hello"
            and hello.attributes["spade.agent"] == "early@server"
        )
        assert failed.status.status_code.name == "ERROR"
        assert failed.status.description == "it failed"
    finally:
        spade.otel.uninstrument()


async def test_uninstrument_ends_the_state_that_runs(spans):
    agent = MockedAgentFactory(jid="f@server")
    await agent.start(auto_register=False)
    entered, leave = asyncio.Event(), asyncio.Event()

    class Forever(State):
        async def run(self):
            entered.set()
            await leave.wait()

    fsm = FSMBehaviour()
    fsm.add_state("WAIT", Forever(), initial=True)
    agent.add_behaviour(fsm)
    await asyncio.wait_for(entered.wait(), 1)
    assert not spans.get_finished_spans()
    spade.otel.uninstrument()
    assert [s.name for s in spans.get_finished_spans()] == ["state WAIT"]
    leave.set()
    await agent.stop()
