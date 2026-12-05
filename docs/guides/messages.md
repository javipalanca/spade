# Messages and templates

Messages are the basis of every multi-agent system: they are the centre of the "computing as interaction" paradigm.
This guide explains how SPADE agents send and receive messages, and how each behaviour selects the messages it
receives with templates.

## Messages

A message is an instance of `spade.message.Message`, with these fields:

| Field | Meaning |
| --- | --- |
| `to` | The JID of the receiver (a string, or a `slixmpp.JID`). |
| `sender` | The JID of the sender. When a behaviour sends the message, it is the agent if it is not set. |
| `body` | The content of the message: a string (`""` if it has none). Serialize other data, e.g. as JSON. |
| `thread` | The identifier of a conversation (optional). |
| `metadata` | A dict of strings to strings: extra fields of the message, like the [FIPA-ACL](fipa.md) ones (`performative`, `ontology`, `language`...). |

```python
from spade.message import Message

msg = Message(to="receiver@localhost", body="Hello World")
msg.set_metadata("performative", "inform")  # or: Message(..., metadata={"performative": "inform"})
msg.thread = "conversation-1"

msg.get_metadata("performative")  # "inform"
reply = msg.make_reply()  # a copy with the sender and receiver exchanged
```

The metadata travels with the message in an XMPP Data Form ([XEP-0004](https://xmpp.org/extensions/xep-0004.html)),
so it reaches any XMPP client or agent. For FIPA-ACL messages, SPADE has a builder and a parser: see
[FIPA-ACL messages](fipa.md).

## Sending and receiving

A behaviour sends a message with **`await self.send(msg)`**, and receives one with
**`msg = await self.receive(timeout=...)`**. Both are coroutines, so they always must be called with `await`.

In this example, a sender agent sends an `inform` message to a receiver agent, whose behaviour only receives the
`inform` messages (its template):

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.message import Message
from spade.template import Template


class SenderAgent(Agent):
    class InformBehav(OneShotBehaviour):
        async def run(self):
            print("InformBehav running")
            msg = Message(to="receiver@localhost")      # instantiate the message
            msg.set_metadata("performative", "inform")  # set the "inform" FIPA performative
            msg.set_metadata("ontology", "myOntology")  # set the ontology of the message content
            msg.set_metadata("language", "OWL-S")       # set the language of the message content
            msg.body = "Hello World"                    # set the message content

            await self.send(msg)
            print("Message sent!")

            # stop the agent from the behaviour
            await self.agent.stop()

    async def setup(self):
        print("SenderAgent started")
        self.add_behaviour(self.InformBehav())


class ReceiverAgent(Agent):
    class RecvBehav(OneShotBehaviour):
        async def run(self):
            print("RecvBehav running")
            msg = await self.receive(timeout=10)  # wait for a message for 10 seconds
            if msg:
                print(f"Message received with content: {msg.body}")
            else:
                print("Did not receive any message after 10 seconds")

            # stop the agent from the behaviour
            await self.agent.stop()

    async def setup(self):
        print("ReceiverAgent started")
        template = Template()
        template.set_metadata("performative", "inform")
        self.add_behaviour(self.RecvBehav(), template)


async def main():
    receiver = ReceiverAgent("receiver@localhost", "password")
    await receiver.start()
    print("Receiver started")

    sender = SenderAgent("sender@localhost", "password")
    await sender.start()
    print("Sender started")

    await spade.wait_until_finished(receiver)
    print("Agents finished")


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python send_and_recv.py
ReceiverAgent started
Receiver started
RecvBehav running
SenderAgent started
Sender started
InformBehav running
Message sent!
Message received with content: Hello World
Agents finished
```

The `RecvBehav` behaviour receives the message because its template asks for the *performative* **inform** in the
metadata, and the message has it: the message and the template match.

### Waiting for messages

The `timeout` of `receive()` is the maximum number of seconds to wait for a message:

| Call | What it does |
| --- | --- |
| `await self.receive(timeout=10)` | Waits at most 10 seconds. Returns the message, or `None` if none arrives. |
| `await self.receive(timeout=math.inf)` | Waits for a message without time limit: it never returns `None`. |
| `await self.receive()` | Does **not** wait: returns the first message of the mailbox, or `None` if it is empty (the same as `timeout=0`). |

!!! warning "`receive()` without timeout does not wait"
    Calling `receive()` without timeout in the `run()` of a `CyclicBehaviour` keeps the CPU busy while the mailbox is
    empty, and SPADE logs a warning when it detects it. To process the messages as they arrive, wait for them:

    ```python
    import math

    class ProcessMessages(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=math.inf)
            ...  # process msg
    ```

    Use `receive(timeout=0)` to check the mailbox on purpose, e.g. in a behaviour that also does other things.

Killing a behaviour (`kill()`, `agent.stop()` or `agent.remove_behaviour()`) interrupts its wait: its `run()` ends
there with `asyncio.CancelledError` (`finally` blocks are run), and then its `on_end()` is run.

`self.mailbox_size()` is the number of messages waiting in the mailbox of the behaviour.

### Sending messages from the agent

Messages are usually sent from a behaviour (`await self.send(msg)`). A started agent can also send a message by
itself, for example from its `setup()` or from the main coroutine, with `await agent.send(msg)`. As
`behaviour.send()`, it sets the agent as the sender of the message if there is none:

```python
async def main():
    sender = Agent("sender@localhost", "password")
    await sender.start()
    await sender.send(Message(to="receiver@localhost", body="Hello World"))
```

`agent.send()` raises `RuntimeError` if the agent is not started.

!!! note "Messages in the same program"
    A message for an agent of the same Python program is delivered directly, without going through the XMPP server;
    otherwise it is sent through XMPP. In both cases the receiver gets its own copy of the message.

## Templates

**Templates** are the way SPADE dispatches the received messages to the behaviours that are waiting for them. When
you add a behaviour to an agent, you can give it a template: the agent delivers to that behaviour the messages that
match the template. A behaviour without template receives every message.

A `Template` has the same fields as a `Message`, and a message matches the template when all the fields set in the
template are equal in the message (the fields not set in the template can have any value):

```python
from spade.message import Message
from spade.template import Template

template = Template()
template.sender = "sender1@host"
template.to = "recv1@host"
template.body = "Hello World"
template.thread = "thread-id"
template.metadata = {"performative": "query"}

message = Message()
message.sender = "sender1@host"
message.to = "recv1@host"
message.body = "Hello World"
message.thread = "thread-id"
message.set_metadata("performative", "query")

assert template.match(message)
```

A template can also be created with its fields: `Template(sender="friend@localhost", metadata={"performative":
"request"})`. It is given as the second argument of `add_behaviour()`:

```python
template = Template(metadata={"performative": "request"})
self.add_behaviour(AnswerRequests(), template)
```

!!! note
    A message is delivered to **every** behaviour whose template matches it. If no behaviour matches a message, the
    agent logs a warning and the message is discarded.

### Combining templates

Templates can be combined with the bitwise operators `&`, `|`, `^` and `~` to create more complex templates:

| Operator | Matches the messages that... |
| --- | --- |
| `t1 & t2` | match `t1` **and** `t2` |
| `t1 \| t2` | match `t1` **or** `t2` |
| `t1 ^ t2` | match **only one** of `t1` and `t2` (xor) |
| `~t1` | do **not** match `t1` |

```python
t1 = Template()
t1.sender = "sender1@host"
t2 = Template()
t2.to = "recv1@host"
t2.metadata = {"performative": "query"}

m = Message()
m.sender = "sender1@host"
m.to = "recv1@host"
m.metadata = {"performative": "query"}

# the AND operator
assert (t1 & t2).match(m)

t3 = Template()
t3.sender = "not_valid_sender@host"

# the NOT operator
assert (~t3).match(m)
```

## Message history (traces)

Each agent keeps a history of the messages that it sends and receives (the last 1000), in `agent.traces`. The
[web interface](web.md) shows it, and you can query it:

```python
agent.traces.received(limit=5)            # the last 5 received messages
agent.traces.filter(to="friend@localhost")  # the messages exchanged with a contact
agent.traces.all()                        # every event
```

Each event is a tuple `(timestamp, message, category)`, where the category is the behaviour that sent or received
the message.
