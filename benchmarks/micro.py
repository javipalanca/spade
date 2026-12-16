"""The cost of the pieces of a message and of an agent, in microseconds."""

import asyncio
import timeit

from spade.agent import Agent
from spade.message import Message
from spade.xmpp_client import XMPPClient

METADATA = {"performative": "inform", "ontology": "benchmark"}


def measure(label: str, function, number: int = 20000) -> None:
    seconds = timeit.timeit(function, number=number) / number
    print(f"{label:45s} {seconds * 1e6:8.1f} µs")


async def main() -> None:
    client = XMPPClient("a@localhost", "x", verify_security=False, auto_register=True)
    plain = Message(to="b@localhost", sender="a@localhost", body="hello")
    full = Message(
        to="b@localhost",
        sender="a@localhost",
        body="hello",
        thread="t1",
        metadata=METADATA,
    )
    plain_stanza, full_stanza = plain.prepare(client), full.prepare(client)

    measure(
        "Message(to, sender, body)",
        lambda: Message(to="b@localhost", sender="a@localhost", body="hello"),
    )
    measure("Message.prepare() without metadata", lambda: plain.prepare(client))
    measure("Message.prepare() with 2 metadata", lambda: full.prepare(client))
    measure(
        "Message.from_node() without metadata", lambda: Message.from_node(plain_stanza)
    )
    measure(
        "Message.from_node() with 2 metadata", lambda: Message.from_node(full_stanza)
    )
    measure(
        "XMPPClient()", lambda: XMPPClient("a@localhost", "x", False, True), number=300
    )
    measure("Agent()", lambda: Agent("z@localhost", "x"), number=300)


asyncio.run(main())
