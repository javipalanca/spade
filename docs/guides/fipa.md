# FIPA-ACL messages

[FIPA-ACL](http://www.fipa.org/specs/fipa00061/SC00061G.html) (Agent Communication Language) is the standard of the Foundation for Intelligent Physical Agents for the messages that agents exchange. Besides its content, a FIPA-ACL message says what the sender intends with it (its *performative*: inform, request, agree, refuse...) and how to interpret the content (its *language* and *ontology*), and it identifies the conversation it belongs to.

SPADE messages can carry all this information in their metadata, and the module `spade.fipa_message` helps to build and read them:

- `FIPAMessageBuilder` creates FIPA-ACL messages, with a fluent interface and some default values.
- `FIPAMessageParser` reads the FIPA-ACL fields of a received message, decodes its content and validates it.

The messages they create and read are ordinary `spade.message.Message` objects: they are sent with `behaviour.send()` (or `agent.send()`), received with `behaviour.receive()`, and they can be matched with templates like any other message.

## FIPA-ACL messages in SPADE

Each parameter of a FIPA-ACL message is stored in a field of the `Message` or in one of its metadata, whose names and values are strings (they travel through XMPP in a XEP-0004 data form):

| FIPA-ACL parameter | In the `Message`           | Meaning                                                                                |
|--------------------|----------------------------|----------------------------------------------------------------------------------------|
| sender             | `msg.sender`               | The JID of the sender.                                                                 |
| receiver           | `msg.to`                   | The JID of the receiver (a SPADE message has one receiver).                            |
| content            | `msg.body`                 | The content of the message (a JSON document, by default).                              |
| performative       | `performative` metadata    | The type of communicative act (see [Performatives](#performatives)).                   |
| language           | `language` metadata        | The language of the content (`json`, `string`, `fipa-sl`, `xml`...).                   |
| encoding           | `encoding` metadata        | The encoding of the content (`utf-8`).                                                 |
| ontology           | `ontology` metadata        | The vocabulary of the content: the meaning of its terms.                               |
| protocol           | `protocol` metadata        | The interaction protocol of the conversation (`fipa-request`, `fipa-contract-net`...). |
| conversation-id    | `conversation-id` metadata | The identifier of the conversation the message belongs to.                             |
| reply-with         | `reply-with` metadata      | The identifier of this message, which the replies to it carry in their `in-reply-to`.  |
| in-reply-to        | `in-reply-to` metadata     | The `reply-with` of the message this one answers.                                      |
| reply-by           | `reply-by` metadata        | The deadline to answer the message (a date and time in ISO 8601 format).               |

The builder also adds two metadata that are not part of FIPA-ACL: `content-type` (`application/json` or `text/plain`) and `creation-timestamp` (when the message was built, in ISO 8601 format).

!!! note
    As every metadata is a string, a message with FIPA-ACL metadata can also be created without the builder (`msg.set_metadata("performative", "inform")`), and read without the parser (`msg.get_metadata("performative")`). The builder and the parser just make it easier and less error prone.

## Creating messages

`FIPAMessageBuilder(sender, receiver)` starts a message, its `set_*` methods set its fields (each one returns the builder, so they can be chained) and `build()` returns the `Message`:

```python
from spade.fipa_message import FIPAMessageBuilder

msg = (
    FIPAMessageBuilder(sender="agent1@localhost", receiver="agent2@localhost")
    .set_performative("inform")
    .set_body({"temperature": 24, "city": "Valencia"})
    .set_ontology("weather")
    .set_protocol("fipa-request")
    .build()
)

await self.send(msg)
```

The performative is required: `build()` raises `PerformativeNotSetError` if it was not set.

### Default values

A new builder already has these metadata, which the `set_*` methods can change:

| Metadata             | Default value                                         |
|----------------------|-------------------------------------------------------|
| `conversation-id`    | A new identifier, e.g. `conv-1a2b3c4d`.               |
| `reply-with`         | A new identifier of the message, e.g. `msg-5e6f7a8b`. |
| `language`           | `json`                                                |
| `encoding`           | `utf-8`                                               |
| `ontology`           | `fipa-agent-communication`                            |
| `creation-timestamp` | The date and time when the builder was created.       |

The protocol, `in-reply-to` and `reply-by` are not set unless their methods are called.

### The methods of the builder

| Method                                 | What it does                                                                                                                                                                                                                                       |
|----------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `set_performative(performative)`       | Sets the performative. It raises `InvalidPerformativeError` (a `ValueError`) if it is not one of the [Performatives](#performatives) of FIPA-ACL.                                                                                                  |
| `set_body(content, as_json=True)`      | Sets the content. With `as_json=True` a dict, list, number... is encoded as JSON (a string is taken as JSON already encoded), and the language is `json`. With `as_json=False` the content is converted to a string, and the language is `string`. |
| `set_language(language)`               | Sets the language of the content. A warning is logged if it is not one of `fipa-sl`, `fipa-sl0`, `fipa-sl1`, `fipa-sl2`, `json`, `xml` or `string` (it is set anyway).                                                                             |
| `set_ontology(ontology)`               | Sets the ontology.                                                                                                                                                                                                                                 |
| `set_protocol(protocol)`               | Sets the interaction protocol. A warning is logged if it is not one of `fipa-request`, `fipa-query`, `fipa-subscribe`, `fipa-propose`, `fipa-contract-net`, `fipa-brokering` or `fipa-recruiting` (it is set anyway).                              |
| `set_conversation_id(conversation_id)` | Sets the identifier of the conversation, instead of the generated one.                                                                                                                                                                             |
| `set_in_reply_to(reply_with)`          | Sets the `in-reply-to`: the `reply-with` of the message that this one answers.                                                                                                                                                                     |
| `set_reply_by(minutes=5)`              | Sets the deadline to answer: `minutes` from now (in the local time of the sender).                                                                                                                                                                 |
| `set_custom_metadata(key, value)`      | Adds any other metadata (the value is converted to a string).                                                                                                                                                                                      |
| `build()`                              | Returns the `Message`.                                                                                                                                                                                                                             |

### Performatives

The performative is the intention of the sender: what the receiver is expected to understand (and maybe do) with the message. These are the performatives of FIPA-ACL ([FIPA SC00037J](http://www.fipa.org/specs/fipa00037/)), the valid values of `set_performative()` (`FIPAMessageBuilder.PERFORMATIVES` has them with their descriptions):

| Performative       | Meaning                                                                                                     |
|--------------------|-------------------------------------------------------------------------------------------------------------|
| `inform`           | The sender informs that something is true.                                                                  |
| `inform-if`        | The sender informs whether a proposition is true.                                                           |
| `inform-ref`       | The sender informs the value of a reference (e.g. of a query).                                              |
| `confirm`          | The sender confirms that something is true (the receiver was not sure of it).                               |
| `disconfirm`       | The sender informs that something is false (the receiver believed it was true).                             |
| `query-if`         | The sender asks whether a proposition is true.                                                              |
| `query-ref`        | The sender asks for the value of a reference.                                                               |
| `subscribe`        | The sender asks to be informed of the changes of a reference.                                               |
| `request`          | The sender asks the receiver to perform an action.                                                          |
| `request-when`     | The sender asks the receiver to perform an action when a condition holds.                                   |
| `request-whenever` | The sender asks the receiver to perform an action whenever a condition holds.                               |
| `agree`            | The sender agrees to perform the requested action.                                                          |
| `refuse`           | The sender refuses to perform the requested action (and maybe says why).                                    |
| `failure`          | The sender tried to perform the action, but it failed.                                                      |
| `not-understood`   | The sender did not understand the message it received.                                                      |
| `cancel`           | The sender cancels a request it made before.                                                                |
| `cfp`              | Call for proposals: the sender asks for proposals to perform an action.                                     |
| `propose`          | The sender makes a proposal (e.g. as an answer to a `cfp`).                                                 |
| `accept-proposal`  | The sender accepts a proposal.                                                                              |
| `reject-proposal`  | The sender rejects a proposal.                                                                              |
| `propagate`        | The sender asks the receiver to send the message to other agents.                                           |
| `proxy`            | The sender asks the receiver to act as a proxy: to send the message to the agents that match a description. |

## Reading messages

`FIPAMessageParser(msg)` reads the FIPA-ACL fields of a received message:

```python
from spade.fipa_message import FIPAMessageParser

msg = await self.receive(timeout=10)
if msg:
    parser = FIPAMessageParser(msg)
    if parser.get_performative() == "inform":
        data = parser.parse_body()  # {"temperature": 24, "city": "Valencia"}
```

| Method                                               | What it returns                                                                                                                                                                                                                                    |
|------------------------------------------------------|----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `get_performative()`                                 | The performative (`"unknown"` if the message has none).                                                                                                                                                                                            |
| `get_conversation_id()`                              | The identifier of the conversation (`"unknown"` if it has none).                                                                                                                                                                                   |
| `get_ontology()`, `get_language()`, `get_protocol()` | The ontology, language and protocol (`"unknown"` if not set).                                                                                                                                                                                      |
| `get_reply_with()`                                   | The identifier of the message (`""` if it has none).                                                                                                                                                                                               |
| `get_custom_metadata(key, default=None)`             | Any other metadata (`default` if it is not set).                                                                                                                                                                                                   |
| `parse_body()`                                       | The content: decoded from JSON if the language is `json` (or, with another language, if the body starts with `{` or `[` and it is valid JSON). Otherwise, or if the JSON is not valid, the body as it is (a string). It never raises an exception. |
| `validate_fipa_message()`                            | A tuple `(is_valid, error)`: the message is valid if it has a valid performative and a conversation-id, and a body that is valid JSON if its language is `json`. `error` explains why it is not valid (`""` if it is).                             |
| `is_valid_fipa_message()`                            | `True` if `validate_fipa_message()` finds no error.                                                                                                                                                                                                |
| `print_debug_info()`                                 | A text with the fields and the content of the message (if it is shorter than 500 characters), which is also logged (`INFO` level). Useful while developing.                                                                                        |

A message that is not valid can be answered with the `not-understood` performative:

```python
parser = FIPAMessageParser(msg)
valid, error = parser.validate_fipa_message()
if not valid:
    reply = FIPAMessageBuilder.create_response_message(
        original_msg=msg, content={"error": error}, performative="not-understood"
    )
    await self.send(reply)
```

## Conversations

The messages of a conversation share the same `conversation-id`, and each answer refers to the message it answers: its `in-reply-to` is the `reply-with` of that message. `create_response_message()` creates an answer that keeps all of this:

```python
reply = FIPAMessageBuilder.create_response_message(
    original_msg=msg,  # the received message
    content={"temperature": 24},
    performative="inform",  # "confirm" by default
)
await self.send(reply)
```

The answer goes from the receiver of `msg` to its sender, with the same `conversation-id`, ontology and protocol (`fipa-request` if `msg` has no protocol), and with the `reply-with` of `msg` as its `in-reply-to`. Its content is encoded as JSON.

### Receiving the messages of a conversation

Templates match the metadata of the messages, so a behaviour can receive only some performatives, only the messages of a protocol, or only the messages of one conversation:

```python
from spade.template import Template

# the requests of the fipa-request protocol
template = Template(metadata={"performative": "request", "protocol": "fipa-request"})
self.add_behaviour(AnswerRequests(), template)

# the answers to a request (any performative)
conversation = Template(metadata={"conversation-id": request.get_metadata("conversation-id")})
self.add_behaviour(WaitForTheAnswer(), conversation)
```

Templates can also be combined with `&`, `|` and `~` (see `agents:Using templates`): e.g. the answers that are not `agree`:

```python
template = conversation & ~Template(metadata={"performative": "agree"})
```

## Example: the FIPA Request protocol

In the [FIPA Request Interaction Protocol](http://www.fipa.org/specs/fipa00026/SC00026H.html) an initiator asks a participant to perform an action. The participant answers with `refuse` (it will not do it) or `agree` (it will), and then, after performing the action, with `inform` (the result) or `failure`.

In this example the `ClientAgent` (the initiator) asks the `WeatherAgent` (the participant) for the temperature of two cities. Each request is a conversation, waited for by its own behaviour, whose template matches the `conversation-id` of the request. The example runs the SPADE XMPP server itself (`embedded_xmpp_server=True`), so it needs no other server. It is in the `examples/fipa_request.py` file of the SPADE repository (`python examples/fipa_request.py`):

```python
--8<-- "examples/fipa_request.py"
```

Its output:

```console
Valencia: inform {'city': 'Valencia', 'temperature': 24}
Paris: failure {'reason': 'no data of Paris'}
```

## Shortcuts

The builder has two methods that create common messages in one call:

`FIPAMessageBuilder.create_request_message(sender, receiver, action, parameters=None)`
:   A `request` to perform `action`. Its content is `{"action": action, "parameters": parameters, "timestamp": ...}`, its protocol `fipa-request`, its ontology `action-request`, and it must be answered in 10 minutes (`reply-by`).

`FIPAMessageBuilder.create_inform_message(sender, receiver, content, ontology="general")`
:   An `inform` with `content` (encoded as JSON), with the given ontology and the protocol `fipa-subscribe`.

And `create_response_message(original_msg, content, performative="confirm")` creates the answer to a message (see [Conversations](#conversations)).
