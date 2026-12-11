# Tracing with OpenTelemetry

SPADE can send the messages of its agents to [OpenTelemetry](https://opentelemetry.io) as spans of **distributed
traces**: a conversation between several agents, even on different machines, is one trace, which tools such as
[Jaeger](https://www.jaegertracing.io), [Grafana Tempo](https://grafana.com/oss/tempo/),
[Langfuse](https://langfuse.com) or [Phoenix](https://phoenix.arize.com) show as a timeline.

## Installing it

```bash
pip install "spade[otel]"
```

It installs the OpenTelemetry API and SDK. Configure a tracer provider with an exporter (see the
[OpenTelemetry documentation](https://opentelemetry.io/docs/languages/python/)), e.g. OTLP to a local Jaeger
(`pip install opentelemetry-exporter-otlp`):

```python
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor

provider = TracerProvider(resource=Resource.create({"service.name": "my-agents"}))
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
```

Then instrument SPADE, once, before or after creating the agents:

```python
import spade.otel

spade.otel.instrument()
```

## What is traced

- **Each message sent** is a span `send <performative>` (kind `PRODUCER`), and **each message received** by a
  behaviour, `receive <performative>` (kind `CONSUMER`), with the sender, receiver, thread and metadata of the message
  as attributes (`messaging.*` and `spade.*`).
- The context of the trace travels in the metadata of the message (`traceparent` and `tracestate`, the
  [W3C Trace Context](https://www.w3.org/TR/trace-context/)): the receiver continues the trace of the sender, and what
  a behaviour sends after receiving a message (e.g. its reply) belongs to the trace of that message.
- **Each state of a FSM** is a span `state <name>`, from the moment it starts until the next one (`fsm=False` to skip
  them).
- Other events, as spans of their own: `spade.otel.instrument(events=["presence", "bdi", "log"])` (by kind or family).

SPADE-LLM uses the same metadata for its spans (`invoke_agent`, `chat`, `execute_tool`): the messages of SPADE agents
and the reasoning of LLM agents are one trace.

## Linking the web interface to the traces

Messages with a trace show its id in the web interface (in the details of a message). Give the address of a trace in
your tool, with `{trace_id}`, to link them:

```python
agent.web.start(port=10000, trace_url="http://localhost:16686/trace/{trace_id}")  # Jaeger
```

or, for every web interface of the process, the variable `SPADE_TRACE_URL`
(`export SPADE_TRACE_URL="http://localhost:16686/trace/{trace_id}"`).

## Without OpenTelemetry

Nothing is traced until `spade.otel.instrument()` is called; without OpenTelemetry installed it raises `ImportError`
with what to install. `spade.otel.uninstrument()` stops tracing. The [events of the agents](web.md#events-of-the-agent)
can also be exported as JSON Lines from the web interface, without OpenTelemetry.

See the [API reference](../reference/otel.md).
