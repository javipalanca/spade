"""Messages between agents of the same process: they pile up in a mailbox, then it is drained.

uv run python benchmarks/local_messages.py [messages]
"""

import asyncio
import sys
import time
from unittest.mock import AsyncMock

from spade.agent import Agent
from spade.behaviour import CyclicBehaviour
from spade.message import Message

MESSAGES = int(sys.argv[1]) if len(sys.argv) > 1 else 100_000


class Offline(Agent):
    """An agent that does not connect to a server: its messages stay in the process."""

    def __init__(self, jid: str) -> None:
        super().__init__(jid, "x")
        self._async_connect = AsyncMock()


class Consumer(CyclicBehaviour):
    def __init__(self, go: asyncio.Event, done: asyncio.Event) -> None:
        super().__init__()
        self.go, self.done, self.count = go, done, 0

    async def run(self) -> None:
        await self.go.wait()  # the messages pile up first
        if await self.receive(timeout=10):
            self.count += 1
            if self.count == MESSAGES:
                self.done.set()


async def main() -> None:
    sender, receiver = Offline("sender@localhost"), Offline("receiver@localhost")
    await sender.start()
    await receiver.start()
    go, done = asyncio.Event(), asyncio.Event()
    receiver.add_behaviour(Consumer(go, done))
    messages = [
        Message(
            to="receiver@localhost", body=str(i), metadata={"performative": "inform"}
        )
        for i in range(MESSAGES)
    ]

    start = time.perf_counter()
    for message in messages:
        await sender.send(message)
    sent = time.perf_counter()
    go.set()
    await done.wait()
    drained = time.perf_counter()

    print(
        f"send:  {MESSAGES / (sent - start):10,.0f} messages/s ({(sent - start) / MESSAGES * 1e6:.1f} µs each)"
    )
    print(
        f"drain: {MESSAGES / (drained - sent):10,.0f} messages/s ({(drained - sent) / MESSAGES * 1e6:.1f} µs each)"
        f" from a mailbox of {MESSAGES:,}"
    )
    await sender.stop()
    await receiver.stop()


asyncio.run(main())
