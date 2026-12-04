import asyncio
import logging
import sys
import threading
from contextlib import suppress
from typing import Coroutine, Awaitable, Optional

import loguru
from pyjabber.server import Server
from pyjabber.server_parameters import Parameters

from .behaviour import BehaviourType
from .message import Message

logger = logging.getLogger("SPADE")


def new_event_loop() -> asyncio.AbstractEventLoop:  # pragma: no cover
    """
    Creates a new event loop: uvloop (winloop on Windows) if it is installed.

    No event loop policy is set (they are deprecated since Python 3.14): the loop
    is created directly.
    """
    if sys.platform == "win32":
        try:
            import winloop  # pyright: ignore[reportMissingImports]

            factory = getattr(winloop, "new_event_loop", None) or winloop.Loop
            return factory()
        except ImportError:
            # slixmpp needs a selector loop on Windows (the default is proactor)
            return asyncio.SelectorEventLoop()
    try:
        import uvloop

        return uvloop.new_event_loop()
    except ImportError:
        return asyncio.new_event_loop()


def get_or_create_eventloop(
    previous: Optional[asyncio.AbstractEventLoop] = None,
) -> asyncio.AbstractEventLoop:
    """
    Returns the running event loop or, if there is none, ``previous`` (if it is
    not closed) or a new one (uvloop or winloop if available), which is set as
    the current event loop.
    """
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        pass
    if previous is not None and not previous.is_closed():
        return previous
    loop = new_event_loop()
    asyncio.set_event_loop(loop)
    return loop


class Container(object):
    """
    The container class allows agents to exchange messages
    without using the XMPP socket if they are in the same
    process.
    The container is a singleton: ``Container()`` always returns the same instance.
    """

    __slots__ = ("__agents", "loop", "is_running")
    _instance = None
    _instance_lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._setup()
                    cls._instance = instance
        return cls._instance

    def _setup(self, previous_loop: Optional[asyncio.AbstractEventLoop] = None):
        self.__agents = {}
        self.loop = get_or_create_eventloop(previous_loop)
        self.is_running = True

    def reset(self) -> None:
        """Empty the container by unregistering all the agents."""
        self._setup(previous_loop=self.loop)

    def register(self, agent) -> None:
        """
        Register a new agent.

        Args:
            agent (spade.agent.Agent): the agent to be registered
        """
        self.__agents[str(agent.jid)] = agent
        agent.set_container(self)
        agent.set_loop(self.loop)

    def unregister(self, jid: str) -> None:
        if str(jid) in self.__agents:
            del self.__agents[str(jid)]

    def has_agent(self, jid: str) -> bool:
        """
        Check if an agent is registered in the container.
        Args:
            jid (str): the jid of the agent to be checked.

        Returns:
            bool: wether the agent is or is not registered.
        """
        return str(jid) in self.__agents

    def get_agent(self, jid: str):
        """
        Returns a registered agent
        Args:
            jid (str): the identifier of the agent

        Returns:
            spade.agent.Agent: the agent you were looking for

        Raises:
            KeyError: if the agent is not found
        """
        return self.__agents[str(jid)]

    def stop_agents(self):
        self.loop.run_until_complete(
            asyncio.gather(*[a.stop() for a in self.__agents.values()])
        )

    async def send(self, msg: Message, behaviour: BehaviourType) -> None:
        """
        This method sends the message using the container mechanism
        when the receiver is also registered in the container. Otherwise,
        it uses the XMPP send method from the original behaviour.
        Args:
            msg (spade.message.Message): the message to be sent
            behaviour: the behaviour that is sending the message
        """
        to = str(msg.to)
        if to in self.__agents:
            # the receiver gets its own copy, as it does through XMPP
            self.__agents[to].dispatch(msg._copy())
        else:
            await behaviour._xmpp_send(msg=msg)

    def run(self, coro: Awaitable) -> None:  # pragma: no cover
        self.loop.run_until_complete(coro)


def run_container(
    main_func: Coroutine, embedded_xmpp_server: bool = False
) -> None:  # pragma: no cover
    """
    Runs the main coroutine of a SPADE program, and then stops its agents.

    An exception raised by ``main_func`` is raised again once the agents are
    stopped and the event loop is closed (a ``KeyboardInterrupt`` just stops SPADE).
    """
    container = Container()
    server = None
    error = None

    try:
        if embedded_xmpp_server:
            loguru.logger.remove()  # Silent server
            server_instance = Server(
                Parameters(host="localhost", database_in_memory=True)
            )
            server = container.loop.create_task(server_instance.start())
            container.run(server_instance.ready.wait())
            logger.info("SPADE XMPP server running on localhost:5222")

        container.run(main_func)
    except KeyboardInterrupt:
        logger.warning("Keyboard interrupt received. Stopping SPADE...")
    except Exception as e:  # pragma: no cover
        # it is raised again after stopping the agents and closing the loop
        logger.error(f"Exception in the event loop: {e!r}. Stopping SPADE...")
        error = e

    container.stop_agents()

    # Close server
    if embedded_xmpp_server and server:
        server.cancel()
        container.run(server)

    # Cancel all pending tasks
    tasks = asyncio.all_tasks(loop=container.loop)

    for task in tasks:
        task.cancel()
        with suppress(asyncio.CancelledError):
            container.run(task)

    # Shutdown asynchronous generators
    container.loop.run_until_complete(container.loop.shutdown_asyncgens())

    # Close the event loop
    container.loop.close()
    logger.debug("Loop closed")

    if error is not None:
        raise error
