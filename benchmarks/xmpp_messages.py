"""Messages through the XMPP server between two processes.

    uv run spade run --memory        # in another terminal
    uv run python benchmarks/xmpp_messages.py [messages] [--metadata]

It starts the receiver in a child process, sends the messages from this one and prints the rate of each side, and how
much CPU the receiver used per message.
"""

import asyncio
import multiprocessing
import sys
import time
import uuid

import spade
from spade.agent import Agent
from spade.behaviour import PeriodicBehaviour
from spade.message import Message

MESSAGES = int(next((a for a in sys.argv[1:] if a.isdigit()), 30_000))
METADATA = (
    {"performative": "inform", "ontology": "benchmark"}
    if "--metadata" in sys.argv
    else None
)


class Sink(PeriodicBehaviour):
    """It reads nothing: the messages stay in the mailbox (stop() ends its wait)."""

    async def run(self) -> None:
        pass


def receive(jid: str, ready, result) -> None:
    async def main() -> None:
        agent = Agent(jid, "secret")
        await agent.start()
        sink = Sink(period=3600)
        agent.add_behaviour(sink)
        ready.set()
        while sink.mailbox_size() == 0:
            await asyncio.sleep(0.001)
        start, cpu = time.perf_counter(), time.process_time()
        while sink.mailbox_size() < MESSAGES:
            await asyncio.sleep(0.01)
        result.put((time.perf_counter() - start, time.process_time() - cpu))
        await agent.stop()

    spade.run(main())


async def send(to: str) -> float:
    agent = Agent(f"sender-{uuid.uuid4().hex[:8]}@localhost", "secret")
    await agent.start()
    start = time.perf_counter()
    for i in range(MESSAGES):
        await agent.send(Message(to=to, body=str(i), metadata=METADATA))
    elapsed = time.perf_counter() - start
    await asyncio.sleep(1)
    await agent.stop()
    return elapsed


if __name__ == "__main__":
    receiver = f"receiver-{uuid.uuid4().hex[:8]}@localhost"
    ready, result = multiprocessing.Event(), multiprocessing.Queue()
    child = multiprocessing.Process(target=receive, args=(receiver, ready, result))
    child.start()
    ready.wait(60)
    sent = asyncio.run(send(receiver))
    received, cpu = result.get(timeout=600)
    child.join()
    kind = "with metadata" if METADATA else "without metadata"
    print(f"{MESSAGES:,} messages {kind}")
    print(f"send:    {MESSAGES / sent:10,.0f} messages/s")
    print(
        f"receive: {MESSAGES / received:10,.0f} messages/s, {cpu / MESSAGES * 1e6:.0f} µs of CPU each"
    )
