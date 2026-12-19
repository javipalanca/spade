"""
Every kind of barrier of SPADE, to watch them in the web interface.

Two processes share the barriers, as two programs on two machines would:

* This one runs the XMPP server, a referee, a chair and some workers.
* The other one (started by this one) runs some visitors.

What happens:

* **start** (participants, a tree across both processes): every agent of the two
  processes begins together.
* **tick** (participants, a tree): the workers wait for each other at the end of
  every step, round after round.
* **tables** (by number, coordinated by the referee): each 4 players that arrive
  sit at a table, workers and visitors alike. A player that waits too long gives
  up its wait (``BarrierTimeout``) and tries again later.
* **meeting** (an open group, coordinated by the chair): workers and visitors join
  it and leave it at any moment, and it releases its members when all of them are
  waiting. Now and then the chair aborts it (``BarrierBroken``).

Open the Barriers tab of the view of each process:

* http://localhost:9000/ — the tree of start and tick, and the referee's and the
  chair's barriers as the coordinator sees them: the table that fills, the ring of
  members, the last releases.
* http://localhost:9001/ — the visitors: the same tree of start, and tables and
  meeting as the agents that use them see them (their coordinator is in the other
  process).

Run it with:

    python examples/barriers.py

Stop it with Ctrl+C (or give it a --duration in seconds).
"""

import asyncio
import logging
import random
import subprocess
import sys

import click

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, PeriodicBehaviour

DOMAIN = "localhost"
REFEREE = f"referee@{DOMAIN}"
CHAIR = f"chair@{DOMAIN}"

logger = logging.getLogger("barriers")


async def pause(behaviour, low, high):
    """Sleeps a while. A receive() with a timeout (these agents get no messages)
    rather than asyncio.sleep(): stopping the agent interrupts it."""
    await behaviour.receive(timeout=random.uniform(low, high))


def workers(n):
    return [f"worker{i}@{DOMAIN}" for i in range(n)]


def visitors(n):
    return [f"visitor{i}@{DOMAIN}" for i in range(n)]


class Tick(CyclicBehaviour):
    """A step of work, and then it waits for the other workers (a tree)."""

    async def on_start(self):
        self.tick = self.barrier("tick", participants=self.agent.team)

    async def run(self):
        await pause(self, 0.5, 4)
        step = await self.tick.wait()
        if self.agent.name == "worker0" and step.generation % 5 == 0:
            logger.info("tick: step %s done by every worker", step.generation)


class Play(CyclicBehaviour):
    """Sits at a table of the referee with 3 more players (by number)."""

    async def on_start(self):
        self.tables = self.barrier("tables", coordinator=REFEREE)

    async def run(self):
        await pause(self, 1, 8)
        try:
            table = await self.tables.wait(timeout=12)
        except spade.BarrierTimeout:
            logger.info("%s: nobody came to the table, trying later", self.agent.name)
            return
        if table.index == 0:  # the first one to arrive tells it
            players = ", ".join(jid.split("@")[0] for jid in table.agents)
            logger.info("tables: table %s is %s", table.generation, players)


class Meet(CyclicBehaviour):
    """Joins the meeting of the chair, meets for a while and leaves (open group)."""

    async def on_start(self):
        self.meeting = self.barrier("meeting", coordinator=CHAIR)
        self.member = False

    async def run(self):
        if not self.member:
            await pause(self, 2, 15)
            await self.meeting.join()
            self.member = True
            return
        await pause(self, 0.5, 5)
        try:
            met = await self.meeting.wait(timeout=20)
            if met.index == 0:
                logger.info("meeting: %s members met", len(met.agents))
        except spade.BarrierBroken:
            logger.info("%s: the chair broke the meeting", self.agent.name)
        except spade.BarrierTimeout:
            pass  # another member left without telling: it just goes on
        if random.random() < 0.15:
            await self.meeting.leave()
            self.member = False


class Worker(Agent):
    async def setup(self):
        self.add_behaviour(Tick())
        number = int(self.name.removeprefix("worker"))
        if number % 2 == 0:
            self.add_behaviour(Play())
        if number % 3 == 0:
            self.add_behaviour(Meet())


class Visitor(Agent):
    async def setup(self):
        self.add_behaviour(Play())
        self.add_behaviour(Meet())


class Referee(Agent):
    async def setup(self):
        self.barrier("tables", parties=4)  # it coordinates it: no coordinator


class Chair(Agent):
    class Adjourn(PeriodicBehaviour):
        """Now and then the chair breaks the meeting."""

        async def run(self):
            meeting = self.barrier("meeting")
            if random.random() < 0.3:
                logger.info("chair: aborting the meeting")
                meeting.abort()

    async def setup(self):
        meeting = self.barrier("meeting")  # an open group: no parties
        self.add_behaviour(self.Adjourn(period=20))
        logger.info("chair: the meeting is %s", meeting.mode)


async def main_process(n_workers, n_visitors, web_port, duration):
    team = workers(n_workers)
    everybody = [REFEREE, CHAIR, *team, *visitors(n_visitors)]
    agents = [Referee(REFEREE, "password"), Chair(CHAIR, "password")]
    for jid in team:
        worker = Worker(jid, "password")
        worker.team = team
        agents.append(worker)
    # the visitors: another process, with its own view on the next port
    other = subprocess.Popen(
        [
            sys.executable,
            __file__,
            "--visitors",
            f"--workers={n_workers}",
            f"--visitor-count={n_visitors}",
            f"--web-port={web_port + 1}",
            f"--duration={duration}",
        ]
    )
    try:
        print(f"Barriers of this process: http://localhost:{web_port}/")
        print(f"Barriers of the visitors: http://localhost:{web_port + 1}/")
        await spade.start_agents(
            agents, barrier="start", participants=everybody, timeout=120
        )
        logger.info("start: the %s agents of both processes began", len(everybody))
        await asyncio.sleep(duration or float("inf"))
    finally:
        await asyncio.gather(*[agent.stop() for agent in agents])
        other.terminate()


async def visitors_process(n_workers, n_visitors, duration):
    everybody = [REFEREE, CHAIR, *workers(n_workers), *visitors(n_visitors)]
    agents = [Visitor(jid, "password") for jid in visitors(n_visitors)]
    await asyncio.sleep(2)  # the XMPP server of the other process starts
    await spade.start_agents(
        agents, barrier="start", participants=everybody, timeout=120
    )
    try:
        await asyncio.sleep(duration or float("inf"))
    finally:
        await asyncio.gather(*[agent.stop() for agent in agents])


@click.command()
@click.option("--workers", "n_workers", default=12, help="How many workers.")
@click.option("--visitor-count", "n_visitors", default=6, help="How many visitors.")
@click.option("--web-port", default=9000, help="The port of the view of this process.")
@click.option("--duration", default=0, help="Seconds to run (0: until Ctrl+C).")
@click.option("--visitors", "is_visitors", is_flag=True, hidden=True)
def run(n_workers, n_visitors, web_port, duration, is_visitors):
    logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logger.setLevel(logging.INFO)
    if is_visitors:
        spade.run(
            visitors_process(n_workers, n_visitors, duration),
            web=web_port,
        )
    else:
        spade.run(
            main_process(n_workers, n_visitors, web_port, duration),
            embedded_xmpp_server=True,
            web=web_port,
        )


if __name__ == "__main__":
    run()
