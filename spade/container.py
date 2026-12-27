import asyncio
import errno
import logging
import signal
import socket
import sys
import threading
from concurrent.futures import ProcessPoolExecutor
from contextlib import suppress
from collections.abc import Awaitable, Callable, Coroutine
from typing import TYPE_CHECKING, Any, Protocol

import loguru
from pyjabber import AppConfig as pyjabber_config
from pyjabber.server import Server
from pyjabber.server_parameters import Parameters
from slixmpp import JID

from ._resources import ensure_file_descriptor_limit
from .events import EventBus
from .message import Message
from .startup import StartupOptions

if TYPE_CHECKING:
    from .agent import Agent

logger = logging.getLogger("SPADE")


def new_event_loop() -> asyncio.AbstractEventLoop:
    """
    Creates a new event loop: uvloop (winloop on Windows) if it is installed.

    No event loop policy is set (they are deprecated since Python 3.14): the loop
    is created directly.
    """
    if sys.platform == "win32":  # pragma: no cover (tested in the Windows CI)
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
    previous: asyncio.AbstractEventLoop | None = None,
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


class _XMPPSender(Protocol):
    """Who sends a message through XMPP: an agent or a behaviour."""

    async def _xmpp_send(self, msg: Message) -> None: ...


class MessageHook(Protocol):
    """What ``Container.add_message_hook()`` adds (see it)."""

    def on_send(self, msg: Message, sender: Any) -> None: ...

    def on_receive(self, msg: Message, behaviour: Any) -> None: ...


class Container(object):
    """
    The container class allows agents to exchange messages
    without using the XMPP socket if they are in the same
    process.
    The container is a singleton: ``Container()`` always returns the same instance.
    """

    __slots__ = (
        "__agents",
        "loop",
        "events",
        "_listeners",
        "_message_hooks",
        "is_running",
        "_connection_slots",
        "_startup_options",
    )
    _instance: "Container | None" = None
    _instance_lock = threading.Lock()

    def __new__(cls) -> "Container":
        if cls._instance is None:
            with cls._instance_lock:
                if cls._instance is None:
                    instance = super().__new__(cls)
                    instance._setup()
                    cls._instance = instance
        return cls._instance

    def _setup(self, previous_loop: asyncio.AbstractEventLoop | None = None) -> None:
        """Initialize the agent registry, connection slots, and event loop.

        Resource preparation is deferred until the first connection attempt.
        The semaphore is shared by all agents registered in this container.

        Args:
            previous_loop: Existing event loop to reuse if no loop is running and
                this loop has not been closed. None creates a loop when needed.
        """
        self._startup_options: StartupOptions | None = None
        self._connection_slots: asyncio.Semaphore | None = None
        self.__agents: dict[str, Agent] = {}
        # the events of the process that belong to no agent (e.g. its logs)
        self.events = EventBus()
        # called with (agent, registered) when an agent joins or leaves the container
        self._listeners: list[Callable[["Agent", bool], None]] = getattr(
            self, "_listeners", []
        )
        # see add_message_hook()
        self._message_hooks: list[MessageHook] = getattr(self, "_message_hooks", [])
        self.loop = get_or_create_eventloop(previous_loop)
        self.is_running = True

    def configure_startup(self, options: StartupOptions) -> None:
        """Configure startup before the first connection attempt.

        Args:
            options: Validated settings shared by every agent in this container.

        Raises:
            RuntimeError: If connection admission has already been initialized.
        """
        if self._connection_slots is not None:
            raise RuntimeError("Configure startup before starting agents")
        self._startup_options = options

    @property
    def connection_slots(self) -> asyncio.Semaphore:
        """Initialize process resources and return the shared admission semaphore.

        Returns:
            The semaphore used for connection attempts, excluding agent setup.
        """
        if self._connection_slots is None:
            options = self._startup_options or StartupOptions()
            ensure_file_descriptor_limit(options.fd_limit_target)
            self._connection_slots = asyncio.Semaphore(options.max_concurrent_starts)
            self._startup_options = options
        return self._connection_slots

    def reset(self) -> None:
        """Empty the container by unregistering all the agents."""
        self._setup(previous_loop=self.loop)

    def register(self, agent: "Agent") -> None:
        """
        Register an agent. Re-registering the same instance refreshes its loop
        without notifying listeners again.

        Args:
            agent (spade.agent.Agent): the agent to be registered
        """
        jid = str(agent.jid)
        previous = self.__agents.get(jid)
        self.__agents[jid] = agent
        agent.set_container(self)
        agent.set_loop(self.loop)
        if previous is not agent:
            self._notify(agent, True)

    def unregister(self, jid: str | JID) -> None:
        agent = self.__agents.pop(str(jid), None)
        if agent is not None:
            self._notify(agent, False)

    @property
    def agents(self) -> list["Agent"]:
        """The agents registered in the container (the ones of the process)."""
        return list(self.__agents.values())

    def add_listener(self, listener: Callable[["Agent", bool], None]) -> None:
        """
        Calls ``listener(agent, registered)`` when an agent joins the container
        (``registered`` is True: it is starting) or leaves it (it stopped).
        """
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: Callable[["Agent", bool], None]) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify(self, agent: "Agent", registered: bool) -> None:
        for listener in tuple(self._listeners):
            try:
                listener(agent, registered)
            except Exception:  # a listener must not break the agent
                logger.exception("Error in container listener %s", listener)

    def has_agent(self, jid: str | JID) -> bool:
        """
        Check if an agent is registered in the container.
        Args:
            jid (str): the jid of the agent to be checked.

        Returns:
            bool: wether the agent is or is not registered.
        """
        return str(jid) in self.__agents

    def get_agent(self, jid: str | JID) -> "Agent":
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

    def stop_agents(self) -> None:
        self.loop.run_until_complete(
            asyncio.gather(*[a.stop() for a in self.__agents.values()])
        )

    def add_message_hook(self, hook: "MessageHook") -> None:
        """
        Adds a hook that sees every message of the agents of the process: its
        ``on_send(msg, sender)`` is called before a message is sent (it may change
        its metadata, e.g. to add the context of a distributed trace), and its
        ``on_receive(msg, behaviour)`` when a behaviour receives one.
        """
        if hook not in self._message_hooks:
            self._message_hooks.append(hook)

    def remove_message_hook(self, hook: "MessageHook") -> None:
        if hook in self._message_hooks:
            self._message_hooks.remove(hook)

    def _hook_send(self, msg: Message, sender: Any) -> None:
        for hook in tuple(self._message_hooks):
            try:
                hook.on_send(msg, sender)
            except Exception:  # a hook must not break the messages
                logger.exception("Error in message hook %s", hook)

    def _hook_receive(self, msg: Message, behaviour: Any) -> None:
        for hook in tuple(self._message_hooks):
            try:
                hook.on_receive(msg, behaviour)
            except Exception:
                logger.exception("Error in message hook %s", hook)

    async def send(self, msg: Message, behaviour: _XMPPSender) -> None:
        """
        This method sends the message using the container mechanism
        when the receiver is also registered in the container. Otherwise,
        it uses the XMPP send method from the original behaviour.
        Args:
            msg (spade.message.Message): the message to be sent
            behaviour: the behaviour (or agent) that is sending the message
        """
        if self._message_hooks:
            self._hook_send(msg, behaviour)
        to = str(msg.to)
        if to in self.__agents:
            # the receiver gets its own copy, as it does through XMPP
            self.__agents[to].dispatch(msg._copy())
        else:
            await behaviour._xmpp_send(msg=msg)

    def run(self, coro: Awaitable[Any]) -> None:
        self.loop.run_until_complete(coro)


def check_port_in_use(port: int, host: str = "0.0.0.0") -> bool:
    """Checks if a port is in use"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            return s.connect_ex((host, port)) == 0
        except OSError:  # e.g. a domain that does not resolve
            return False


def _embedded_server_parameters(options: dict[str, Any] | None) -> Parameters:
    """The parameters of the embedded XMPP server, whose ports must be free."""
    parameters = Parameters(
        **{"host": "localhost", "database_in_memory": True, **(options or {})}
    )
    for address in parameters.bind_addresses or [parameters.host]:
        for port in (parameters.client_port, parameters.server_port):
            if check_port_in_use(port, address):
                raise OSError(
                    errno.EADDRINUSE,
                    f"The port {port} of {address} is already in use (is another XMPP "
                    "server running?). The embedded server can use other ports, e.g. "
                    "xmpp_server_options={'client_port': 6222, 'server_port': 6269}",
                )
    return parameters


def _ignore_interrupt() -> None:  # pragma: no cover (runs in the worker processes)
    """Ctrl+C is for the main process: it stops the processes of the server."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)


def _quiet_server_processes() -> ProcessPoolExecutor | None:
    """
    Gives the embedded server (PyJabber uses processes for SASL) processes that
    ignore Ctrl+C. Otherwise each of them prints a ``KeyboardInterrupt`` traceback
    when Ctrl+C is pressed (it is sent to every process of the terminal), at least
    where processes are spawned (macOS, Windows).

    Returns:
        The new pool of processes (shut down when the server stops), or None if the
        server has none.
    """
    config = pyjabber_config.app_config
    old = getattr(config, "process_pool_exe", None)
    if config is None or not isinstance(old, ProcessPoolExecutor):
        return None
    import attrs  # a dependency of PyJabber, whose configuration is an attrs class

    workers = getattr(old, "_max_workers", None)  # the same number of processes
    pool = ProcessPoolExecutor(workers, initializer=_ignore_interrupt)
    pyjabber_config.app_config = attrs.evolve(config, process_pool_exe=pool)
    old.shutdown(wait=False)  # no process was started yet
    return pool


def _signal_handlers() -> dict[signal.Signals, Any]:
    """The handlers of the signals that the embedded server replaces."""
    if threading.current_thread() is not threading.main_thread():
        return {}  # pragma: no cover (signals are handled in the main thread)
    names = ("SIGINT", "SIGTERM", "SIGABRT")
    return {sig: signal.getsignal(sig) for sig in (getattr(signal, n) for n in names)}


def _restore_signal_handlers(handlers: dict[signal.Signals, Any]) -> None:
    """
    PyJabber handles Ctrl+C (and SIGTERM) by raising ``SystemExit(1)`` anywhere:
    the agents would not be stopped and the program would end with an error. With
    the handlers of the program, Ctrl+C is a ``KeyboardInterrupt``, which stops SPADE.
    """
    for sig, handler in handlers.items():
        if handler is not None:
            signal.signal(sig, handler)


def _web_options(web: int | dict[str, Any] | None) -> dict[str, Any] | None:
    """The arguments of ``SystemWeb.start()`` for the ``web`` of ``run_container()``."""
    if web is None or web is False:
        return None
    if isinstance(web, bool):
        return {}
    if isinstance(web, int):
        return {"port": web}
    if isinstance(web, dict):
        return dict(web)
    raise TypeError("web must be a port (int) or a dict of options")


def run_container(
    main_func: Coroutine[Any, Any, Any],
    embedded_xmpp_server: bool = False,
    xmpp_server_options: dict[str, Any] | None = None,
    startup_options: StartupOptions | None = None,
    web: int | dict[str, Any] | None = None,
) -> None:
    """
    Runs the main coroutine of a SPADE program, and then stops its agents.

    An exception raised by ``main_func`` is raised again once the agents are
    stopped and the event loop is closed (a ``KeyboardInterrupt`` just stops SPADE).

    Args:
        main_func (Coroutine): the main coroutine of the program.
        embedded_xmpp_server (bool): run an XMPP server (PyJabber) while the program
            runs, with the domain ``localhost`` and an in-memory database.
        xmpp_server_options (dict, optional): options of the embedded XMPP server,
            the parameters of the PyJabber server: ``client_port`` (5222, the port
            of the agents), ``server_port`` (5269), ``host`` (``"localhost"``, the
            XMPP domain), ``bind_addresses``, ``database_in_memory`` (True),
            ``database_path``... Example: ``{"client_port": 6222}``.
        startup_options: Connection concurrency and file descriptor settings.
            Omitted values use SPADE_* environment variables, then defaults.
        web (int or dict, optional): starts the view of the whole process (every
            agent, who talks to whom, their events and logs) on this port, or with
            these arguments of ``SystemWeb.start()``: ``{"port": 10000, "hostname":
            "localhost", "token": True, "log_level": "DEBUG"}``.
    """
    if xmpp_server_options and not embedded_xmpp_server:
        main_func.close()
        raise ValueError("xmpp_server_options needs embedded_xmpp_server=True")
    if embedded_xmpp_server:
        try:
            parameters = _embedded_server_parameters(xmpp_server_options)
        except Exception:
            main_func.close()  # it is not run
            raise
    web_options = _web_options(web)
    container = Container()
    server: asyncio.Task[Any] | None = None
    server_processes: ProcessPoolExecutor | None = None
    system_web = None
    error: Exception | None = None

    try:
        if startup_options is not None:
            container.configure_startup(startup_options)
        if embedded_xmpp_server:
            loguru.logger.remove()  # Silent server
            server_instance = Server(parameters)
            server_processes = _quiet_server_processes()
            handlers = _signal_handlers()
            server = container.loop.create_task(server_instance.start())
            try:
                container.run(server_instance.ready.wait())
            except SystemExit:  # PyJabber could not listen (e.g. a port in use)
                # its SystemExit leaves the loop once per task: let the server end
                with suppress(SystemExit):
                    container.run(server)
                raise RuntimeError("The embedded XMPP server could not start") from None
            finally:
                _restore_signal_handlers(handlers)
            logger.info(
                "SPADE XMPP server running on %s:%s",
                parameters.host,
                parameters.client_port,
            )

        if web_options is not None:
            from .web.system import SystemWeb

            xmpp = None
            if embedded_xmpp_server:
                xmpp = {"host": parameters.host, "client_port": parameters.client_port}
            system_web = SystemWeb(container, xmpp_server=xmpp)
            container.run(system_web.start(**web_options))

        container.run(main_func)
    except KeyboardInterrupt:
        logger.warning("Keyboard interrupt received. Stopping SPADE...")
    except Exception as e:
        # it is raised again after stopping the agents and closing the loop
        logger.error(f"Exception in the event loop: {e!r}. Stopping SPADE...")
        error = e
        main_func.close()  # if it was not run (no-op if it was)

    container.stop_agents()
    if system_web is not None:
        container.run(system_web.stop())

    # Close server
    if server is not None and not server.done():
        server.cancel()
        container.run(server)
    elif server is not None and not server.cancelled():
        server.exception()  # retrieved: it is the cause of the RuntimeError above
    if server_processes is not None:
        server_processes.shutdown(wait=True, cancel_futures=True)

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
