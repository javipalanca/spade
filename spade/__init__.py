# -*- coding: utf-8 -*-
import asyncio
import logging
from collections.abc import Iterable

from slixmpp import JID

from . import agent
from . import behaviour
from . import fipa_message
from . import message
from . import template
from .agent import AgentType
from .barrier import (
    AgentBarrier,
    Barrier,
    BarrierBroken,
    BarrierError,
    BarrierPass,
    BarrierTimeout,
    _tree,
)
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
    "AgentBarrier",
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
    barrier: bool | str = False,
    timeout: float | None = None,
    participants: Iterable[str | JID] | None = None,
) -> None:
    """
    Starts several agents concurrently (with the default arguments of ``start()``).

    With a barrier the agents begin together: each one connects and runs its
    ``setup()``, and their behaviours begin at once when all of them have started,
    so none sends a message to an agent that does not exist yet. Then it returns
    when the behaviours have begun.

    ``barrier=True`` waits for these agents. For agents in several processes or
    machines, give the barrier a name and all its ``participants``: each process
    starts its own agents with the same name and participants::

        await spade.start_agents(mine, barrier="market", participants=all_jids)

    The agents can wait at the same barrier again later, in their behaviours, with
    ``self.barrier("market", participants=all_jids)``.

    Args:
        agents (list[Agent]): the agents to start.
        barrier (bool | str): whether the agents begin together, or the name of
            the barrier (Default value = False)
        timeout (float, optional): with a barrier, seconds to wait for all of them;
            then the agents are stopped and ``BarrierTimeout`` is raised (None: no
            limit) (Default value = None)
        participants (list[str], optional): with a named barrier, the JIDs of all
            its agents, in every process (default: these agents)

    Raises:
        BarrierTimeout: if not all the agents started in time.
    """
    if not isinstance(agents, list):
        agents = [agents]
    if not barrier:
        await asyncio.gather(*[ag.start() for ag in agents])
        return
    mine = {str(ag.jid.bare) for ag in agents}
    if barrier is True:
        together = Barrier(
            "start_agents:" + ",".join(sorted(mine)), mine, timeout=timeout
        )
    else:
        together = _tree(
            barrier, mine if participants is None else participants, timeout, 1.0, None
        )
    if together.jids <= mine:
        together._local = True  # all its agents are here: they send nothing
    started = await asyncio.gather(
        *[ag._start_at(together) for ag in agents], return_exceptions=True
    )
    errors = [result for result in started if isinstance(result, BaseException)]
    if errors:
        # an agent did not start: the others would wait for it forever
        await asyncio.gather(*[ag.stop() for ag in agents if ag.is_alive()])
        raise errors[0]
    await together._started()
