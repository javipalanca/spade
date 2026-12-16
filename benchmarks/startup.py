"""Starting and stopping many agents against an XMPP server.

    uv run spade run --memory        # in another terminal
    uv run python benchmarks/startup.py [agents]

The first round registers new accounts; the second one starts the same agents in a new process (as when a program
runs again: the accounts exist); the third one starts them again in this process.
"""

import asyncio
import subprocess
import sys
import time
import uuid

import spade
from spade.agent import Agent

AGENTS = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 500


async def round_trip(prefix: str, label: str, again: bool = False) -> None:
    agents = [Agent(f"{prefix}{i}@localhost", "secret") for i in range(AGENTS)]
    for attempt in range(2 if again else 1):
        start, cpu = time.perf_counter(), time.process_time()
        await asyncio.gather(*[agent.start(timeout=120) for agent in agents])
        elapsed, used = time.perf_counter() - start, time.process_time() - cpu
        what = label if attempt == 0 else "started again in the same process"
        print(
            f"{AGENTS} agents, {what}: {elapsed:.2f} s ({elapsed / AGENTS * 1000:.1f} ms each, "
            f"{used / AGENTS * 1000:.1f} ms of CPU in this process)"
        )
        await asyncio.gather(*[agent.stop() for agent in agents])


if __name__ == "__main__":
    if len(sys.argv) > 2:  # the second process
        spade.run(round_trip(sys.argv[2], "accounts that exist", again=True))
    else:
        prefix = f"bench-{uuid.uuid4().hex[:6]}-"
        spade.run(round_trip(prefix, "new accounts"))
        subprocess.run([sys.executable, __file__, str(AGENTS), prefix], check=True)
