# -*- coding: utf-8 -*-
import asyncio
import logging

from . import agent
from . import behaviour
from . import fipa_message
from . import message
from . import template
from .agent import AgentType
from .barrier import Barrier, BarrierBroken, BarrierError, BarrierPass, BarrierTimeout
from .startup import StartupOptions
from .container import run_container as run  # noqa: F401

__author__ = """Javi Palanca"""
__email__ = "jpalanca@gmail.com"
__version__ = "4.3.0"

__all__ = [
    "agent",
    "behaviour",
    "fipa_message",
    "message",
    "template",
    "StartupOptions",
    "Barrier",
    "BarrierTimeout",
    "BarrierError",
    "BarrierBroken",
    "BarrierPass",
]

logger = logging.getLogger("SPADE")


async def wait_until_finished(agents: list[AgentType] | AgentType) -> None:
    """
    Waits until the agents are stopped (e.g. by themselves, or with ctrl+C).

    If the wait is cancelled (e.g. when ``spade.run()`` ends with ctrl+C), the agents
    that are still alive are stopped.

    Args:
        agents (Agent | list[Agent]): an agent or a list of agents.
    """
    if not isinstance(agents, list):
        agents = [agents]
    try:
        await asyncio.gather(*[ag._wait_until_stopped() for ag in agents])
    finally:  # e.g. cancelled: the agents are stopped
        await asyncio.gather(*[a.stop() for a in agents if a.is_alive()])


async def start_agents(
    agents: list[AgentType],
    barrier: bool = False,
    timeout: float | None = None,
) -> None:
    """
    Starts several agents concurrently (with the default arguments of ``start()``).

    With ``barrier=True`` the agents begin together: each one connects and runs its
    ``setup()``, and their behaviours begin at once when all of them have started,
    so none sends a message to an agent that does not exist yet. Then it returns
    when the behaviours have begun. For agents in several processes, use a
    :class:`~spade.Barrier`.

    Args:
        agents (list[Agent]): the agents to start.
        barrier (bool): whether the agents begin together (Default value = False)
        timeout (float, optional): with ``barrier=True``, seconds to wait for all
            of them; then the agents are stopped and ``BarrierTimeout`` is raised
            (None: no limit) (Default value = None)

    Raises:
        BarrierTimeout: if not all the agents started in time.
    """
    if not isinstance(agents, list):
        agents = [agents]
    if not barrier:
        await asyncio.gather(*[ag.start() for ag in agents])
        return
    together = Barrier(
        "start_agents:" + ",".join(sorted(str(ag.jid.bare) for ag in agents)),
        [ag.jid for ag in agents],
        timeout=timeout,
    )
    together._local = True  # all its agents are here: they send nothing
    started = await asyncio.gather(
        *[ag.start(barrier=together) for ag in agents], return_exceptions=True
    )
    errors = [result for result in started if isinstance(result, BaseException)]
    if errors:
        # an agent did not start: the others would wait for it forever
        await asyncio.gather(*[ag.stop() for ag in agents if ag.is_alive()])
        raise errors[0]
    await together.wait()
