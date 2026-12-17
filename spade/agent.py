import asyncio
import contextvars
import datetime
import logging
from asyncio import Task
from hashlib import md5
from types import TracebackType
from typing import Any, Self, TypeVar
from collections.abc import Coroutine, Iterable

from slixmpp import JID
from slixmpp import Message as slixmppMessage

from .barrier import TREE, AgentBarrier, Barrier, _barrier_of
from .barrier_groups import hub_of
from .behaviour import Behaviour, FSMBehaviour, running_behaviour
from .behaviour import BehaviourType  # noqa: F401  (it was imported from here)
from .container import Container
from .events import EventBus, EventKind, behaviour_ref
from .logs import current_agent
from .message import Message
from .presence import PresenceManager
from .template import Template
from .trace import TraceStore
from .web import WebApp
from .xmpp_client import XMPPClient

logger = logging.getLogger("spade.Agent")

AgentType = TypeVar("AgentType", bound="Agent")
T = TypeVar("T")


class AuthenticationFailure(Exception):
    """ """

    pass


class DisconnectedException(Exception):
    """ """

    pass


class ConnectionFailure(DisconnectedException):
    """The agent could not connect to the XMPP server in time."""

    pass


class Agent(object):
    __slots__ = (
        "jid",
        "password",
        "xmpp_port",
        "verify_security",
        "behaviours",
        "_values",
        "client",
        "presence",
        "loop",
        "container",
        "web",
        "traces",
        "events",
        "started_at",
        "_alive",
        "_stopped",
        "_tasks",
        "__dict__",
    )

    def __init__(
        self, jid: str, password: str, port: int = 5222, verify_security: bool = False
    ) -> None:
        """
        Creates an agent

        Args:
          jid (str): The identifier of the agent in the form username@server
          password (str): The password to connect to the server
          port (int): The port of the XMPP server (Default value = 5222). The agent
            connects to the server of its domain (``server``) in that port.
          verify_security (bool): Whether to verify or not the SSL certificates
        """
        self.jid = JID(jid)
        self.password = password
        self.xmpp_port = port
        self.verify_security = verify_security

        self.behaviours: list[Behaviour] = []
        self._values: dict[str, Any] = {}

        # created when the agent starts (None until then)
        self.client: XMPPClient = None  # type: ignore[assignment]
        self.presence: PresenceManager = None  # type: ignore[assignment]
        self.loop: asyncio.AbstractEventLoop | None = None

        self.traces = TraceStore(size=1000)
        # what happens in the agent: messages, behaviours, presence...
        self.events = EventBus()

        # (the listeners of the container are told about the agent: e.g. the view
        # of the whole process follows its events)
        self.container = Container()
        self.container.register(self)

        self.loop = self.container.loop

        # Web service
        self.web = WebApp(agent=self)

        self.started_at: datetime.datetime | None = None

        self._alive = asyncio.Event()
        # the barrier that the behaviours wait for (see start(barrier=...))
        self._barrier: Barrier | None = None
        self._barrier_participant: Any = None
        self._barrier_hub: Any = None  # its barriers with a coordinator
        self._stopped = asyncio.Event()  # set while the agent is not alive
        self._stopped.set()
        self._tasks: set[Task[Any]] = (
            set()
        )  # keeps a reference to the tasks of submit()

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self.loop = loop

    def set_container(self, container: Container) -> None:
        """
        Sets the container to which the agent is attached

        Args:
            container (spade.container.Container): the container to be attached to
        """
        self.container = container

    async def start(
        self,
        auto_register: bool = True,
        timeout: float | None = 10.0,
        barrier: AgentBarrier | Barrier | None = None,
    ) -> None:
        """
        Starts this agent.

        Args:
            auto_register (bool): register the agent in the server (Default value = True)
            timeout (float, optional): seconds to wait for the connection to the
                XMPP server, retrying, before raising ``ConnectionFailure``
                (None: no limit) (Default value = 10.0)
            barrier (AgentBarrier, optional): a barrier of participants, from
                ``agent.barrier(name, participants=jids)`` (or a ``spade.Barrier``).
                The agent connects and runs its ``setup()``, and ``start()``
                returns; its behaviours wait until all the agents of the barrier
                have started, and then they all begin at once. To wait until they
                have begun, start them with ``spade.start_agents(agents,
                barrier=name, participants=jids)``.

        Returns:
            None

        Raises:
            ConnectionFailure: if the agent could not connect to the server in time
            AuthenticationFailure: if the server rejected the credentials
            ValueError: if the barrier is not a barrier of participants
        """
        if isinstance(barrier, AgentBarrier):
            barrier = barrier._barrier
        if barrier is not None and barrier.mode != TREE:
            raise ValueError(
                f"The agents start together at a barrier of participants, not at "
                f"{barrier!r}"
            )
        return await self._start_at(barrier, auto_register, timeout)

    async def _start_at(
        self,
        barrier: Barrier | None,
        auto_register: bool = True,
        timeout: float | None = 10.0,
    ) -> None:
        """Starts the agent; its behaviours wait at the barrier, if any."""
        if barrier is not None and self.is_alive():
            raise RuntimeError(f"Agent {self.jid} is already started")
        self._barrier = barrier
        return await self._async_start(auto_register=auto_register, timeout=timeout)

    def barrier(
        self,
        name: str,
        participants: Iterable[str | JID] | None = None,
        *,
        parties: int | None = None,
        coordinator: str | JID | None = None,
        timeout: float | None = None,
        retry: float = 1.0,
        fanout: int | None = None,
    ) -> AgentBarrier:
        """A barrier, where this agent and others wait for each other.

        The name comes first; the other arguments say which kind it is::

            self.barrier("market", participants=jids)    # these agents
            self.barrier("batch", parties=50)            # each 50 agents
            self.barrier("phase")                        # an open group
            self.barrier("batch", coordinator="boss@x")  # a barrier of another agent

        Without ``participants`` nor ``coordinator``, this agent coordinates the
        barrier: the other agents refer to it with its name and this JID. Asking
        again for a barrier gives the same one.

        Args:
            name: The name of the barrier: the same in every agent and process.
            participants: The JIDs of all the agents of the barrier (they form a
                tree, with no coordinator).
            parties: How many agents a barrier coordinated by this agent releases
                at once (none: it is an open group).
            coordinator: The JID of the agent that coordinates the barrier, if it
                is another one.
            timeout: The default timeout of ``wait()``, in seconds (None: forever).
            retry: Seconds before an agent tells the barrier again that it waits,
                if it was not released (the delay doubles each time, up to 32
                times ``retry``). Messages are seldom lost: it is a safety net.
            fanout: The most children of an agent in the tree of a barrier of
                participants (16 by default): the same in every process.

        Returns:
            AgentBarrier: ``await barrier.wait()``, ``join()``, ``leave()``,
            ``abort()``.
        """
        state = _barrier_of(
            self, name, participants, parties, coordinator, timeout, retry, fanout
        )
        return AgentBarrier(self, state)

    async def _async_start(
        self, auto_register: bool = True, timeout: float | None = 10.0
    ) -> None:
        """Connect the agent, run setup, and activate its behaviours.

        Wait for the container's shared connection slot before creating the XMPP
        client. Release the slot before hooks after connection and setup, so those
        methods can start other agents. Clean up a failed or cancelled startup
        before propagating the original exception. Cleanup errors are logged.

        Args:
            auto_register: Whether to register the account with the XMPP server.
            timeout: Maximum connection time in seconds after acquiring a slot.
                Queueing for that slot is excluded. None disables this deadline.

        Raises:
            ConnectionFailure: If the connection deadline expires.
            AuthenticationFailure: If the server rejects the credentials.
            DisconnectedException: If the connection closes during startup.
            asyncio.CancelledError: If startup is cancelled.
        """
        if self.is_alive():
            logger.warning(f"Agent {self.jid} is already started.")
            return
        # a stopped agent leaves the container: it joins it again
        self.container.register(self)
        # what is logged while it starts (and by the tasks of its XMPP client) is its own
        token = current_agent.set(self)
        try:
            await self._start_and_setup(auto_register, timeout)
        finally:
            current_agent.reset(token)

    async def _start_and_setup(
        self, auto_register: bool, timeout: float | None
    ) -> None:
        try:
            await self._hook_plugin_before_connection()

            async with self.container.connection_slots:
                self.client = XMPPClient(
                    self.jid, self.password, self.verify_security, auto_register
                )
                # Presence service
                self.presence = PresenceManager(agent=self, approve_all=False)

                await self._async_connect(timeout=timeout)

            # it answers the agents that wait at its barriers (or that it has none)
            hub_of(self).attach()
            await self._hook_plugin_after_connection()

            await self.setup()
            self._alive.set()
            self._stopped.clear()
            self.started_at = datetime.datetime.now()
            self.events.publish(EventKind.AGENT_STARTED, jid=str(self.jid))
            if self._barrier is not None:
                # the behaviours begin when everybody is at the barrier
                self._barrier_participant = self._barrier._join(self)
            else:
                self._start_behaviours()
        except (Exception, asyncio.CancelledError):
            try:
                if self.client is not None:
                    self.client.cancel_connection_attempt()
                    self.client.abort()
            except Exception:
                logger.exception("Error aborting startup for %s", self.jid)
            try:
                await self.stop()
            except Exception:
                logger.exception("Error cleaning up startup for %s", self.jid)
            raise

    def _start_behaviours(self, keep_messages: bool = False) -> None:
        for behaviour in self.behaviours:
            if not behaviour.is_running:
                # the messages that arrived while it waited at a barrier
                mailbox = behaviour.queue if keep_messages else None
                behaviour.set_agent(self)
                if mailbox is not None:
                    behaviour.queue = mailbox
                if isinstance(behaviour, FSMBehaviour):
                    for _, state in behaviour.get_states().items():
                        state.set_agent(self)
                behaviour.start()

    @property
    def waiting_at_barrier(self) -> bool:
        """Whether the behaviours of the agent wait for its barrier."""
        participant = self._barrier_participant
        return participant is not None and not participant.released

    def _release_from_barrier(self) -> None:
        """Everybody is at the barrier: the behaviours begin."""
        if self.is_alive():
            self._start_behaviours(keep_messages=True)

    async def _hook_plugin_before_connection(self, *args: Any, **kwargs: Any) -> None:
        """
        Hook for plugins (mixins), run before connecting to the XMPP server.

        A mixin that overrides it must call
        ``await super()._hook_plugin_before_connection(*args, **kwargs)``
        so that every plugin of the agent is run.
        """
        await self._default_hook_plugin_before_connection()

    async def _hook_plugin_after_connection(self, *args: Any, **kwargs: Any) -> None:
        """
        Hook for plugins (mixins), run after connecting to the XMPP server and
        before ``setup()``.

        A mixin that overrides it must call
        ``await super()._hook_plugin_after_connection(*args, **kwargs)``
        so that every plugin of the agent is run.
        """
        await self._default_hook_plugin_after_connection()

    async def _default_hook_plugin_before_connection(self) -> None:
        """Kept for backwards compatibility: override the hook instead."""

    async def _default_hook_plugin_after_connection(self) -> None:
        """Kept for backwards compatibility: override the hook instead."""

    async def _async_connect(self, timeout: float | None = 10.0) -> None:
        """connect and authenticate to the XMPP server. Async mode."""
        client = self.client
        client.connected_event = asyncio.Event()
        client.disconnected_event = asyncio.Event()
        client.failed_auth_event = asyncio.Event()

        outcome: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        connection_errors: list[Any] = []

        def finish(event: asyncio.Event, result: str) -> None:
            event.set()
            if not outcome.done():
                outcome.set_result(result)

        client.add_event_handler(
            "session_start",
            lambda _: finish(client.connected_event, "connected"),
        )
        client.add_event_handler(
            "disconnected",
            lambda _: finish(client.disconnected_event, "disconnected"),
        )
        client.add_event_handler(
            "failed_all_auth",
            lambda _: finish(client.failed_auth_event, "failed_auth"),
        )
        # slixmpp keeps retrying after a failed attempt: remember why it failed
        client.add_event_handler("connection_failed", connection_errors.append)
        client.add_event_handler("message", self._message_received)

        client.connect(host=self.jid.host, port=self.xmpp_port)

        try:
            result = await asyncio.wait_for(asyncio.shield(outcome), timeout)
        except TimeoutError:
            client.cancel_connection_attempt()
            client.abort()
            reason = f" ({connection_errors[-1]})" if connection_errors else ""
            raise ConnectionFailure(
                f"Could not connect to the XMPP server at {self.jid.host}:"
                f"{self.xmpp_port} in {timeout} seconds{reason}. Is the server "
                "running? (e.g. 'spade run')"
            ) from None

        if result == "failed_auth":
            raise AuthenticationFailure(
                "Could not authenticate the agent. Check user and password or use auto_register=True"
            )
        elif result == "disconnected":
            raise DisconnectedException("Error during the connection with the server")

        logger.info("Agent %s connected and authenticated.", self.jid)

    async def setup(self) -> None:
        """
        Setup agent before startup.
        This coroutine may be overloaded.
        """
        await asyncio.sleep(0)

    @property
    def name(self) -> str:
        """
        Returns the name of the agent (the string before the '@')

        Returns:
            str: the name of the agent (the string before the '@')
        """
        return self.jid.node

    @property
    def avatar(self) -> str:
        """
        Generates a unique avatar for the agent based on its JID.
        Uses Gravatar service with MonsterID option.

        Returns:
          str: the url of the agent's avatar

        """
        return self.build_avatar_url(self.jid.bare)

    @staticmethod
    def build_avatar_url(jid: str) -> str:
        """
        Static method to build a gravatar url with the agent's JID

        Args:
          jid (aioxmpp.JID): an XMPP identifier

        Returns:
          str: a URL for the gravatar

        """
        digest = md5(str(jid).encode("utf-8")).hexdigest()  # nosec
        return "http://www.gravatar.com/avatar/{md5}?d=monsterid".format(md5=digest)

    def submit(self, coro: Coroutine[Any, Any, T]) -> Task[T]:
        """
        Runs a coroutine in the event loop of the agent.
        this call is not blocking.

        Args:
          coro (Coroutine): the coroutine to be run

        Returns:
            asyncio.Task: the Task assigned to the coroutine execution

        """
        # the records it logs belong to the agent (see spade.logs)
        context = contextvars.copy_context()
        context.run(current_agent.set, self)
        task = asyncio.create_task(coro, context=context)
        # the event loop keeps only weak references to its tasks
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def add_behaviour(
        self, behaviour: Behaviour, template: Template | None = None
    ) -> None:
        """
        Adds and starts a behaviour to the agent.
        If template is not None it is used to match
        new messages and deliver them to the behaviour.

        Args:
          behaviour (spade.behaviour.Behaviour): the behaviour to be started (of any kind)
          template (spade.template.Template, optional): the template to match messages with (Default value = None)

        """
        behaviour.set_agent(agent=self)
        if isinstance(behaviour, FSMBehaviour):
            for _, state in behaviour.get_states().items():
                state.set_agent(self)
        behaviour.set_template(template)
        self.behaviours.append(behaviour)
        self.events.behaviour_event(EventKind.BEHAVIOUR_ADDED, behaviour)
        if self.is_alive() and not self.waiting_at_barrier:
            behaviour.start()

    def remove_behaviour(self, behaviour: Behaviour) -> None:
        """
        Removes a behaviour from the agent.
        The behaviour is first killed.

        Args:
          behaviour (spade.behaviour.Behaviour): the behaviour instance to be removed

        """
        if not self.has_behaviour(behaviour):
            raise ValueError("This behaviour is not registered")
        self.behaviours.remove(behaviour)
        behaviour.kill()
        self.events.behaviour_event(EventKind.BEHAVIOUR_REMOVED, behaviour)

    def _behaviour_finished(self, behaviour: Behaviour) -> None:
        """Run by a behaviour when it ends: it is unregistered if it still is."""
        if behaviour in self.behaviours:
            self.behaviours.remove(behaviour)

    def has_behaviour(self, behaviour: Behaviour) -> bool:
        """
        Checks if a behaviour is added to an agent.

        Args:
          behaviour (spade.behaviour.Behaviour): the behaviour instance to check

        Returns:
          bool: a boolean that indicates wether the behaviour is inside the agent.

        """
        return behaviour in self.behaviours

    async def stop(self, timeout: float = 5.0) -> None:
        """
        Stops this agent.

        Its behaviours are killed: the ``run()`` of a behaviour waiting for a
        message (or for its next period) is interrupted, and the behaviours end
        running their ``on_end()`` while the agent is still connected. The
        behaviours still running after ``timeout`` seconds are cancelled (their
        ``on_end()`` is run too).

        Args:
          timeout (float): seconds to wait for the behaviours to end (Default value = 5.0)
        """
        return await self._async_stop(timeout=timeout)

    async def _async_stop(self, timeout: float = 5.0) -> None:
        """Stops an agent and kills all its behaviours."""
        if self._barrier_participant is not None:
            self._barrier_participant.stop()
            self._barrier_participant = None
            self._barrier = None
        if self._barrier_hub is not None:
            self._barrier_hub.stop()
        if self.presence:
            self.presence.set_unavailable()
        behaviours = list(self.behaviours)
        for behav in behaviours:
            behav.kill()
        await self._wait_behaviours(behaviours, timeout)
        if self.is_alive():
            self.events.publish(EventKind.AGENT_STOPPED, jid=str(self.jid))
        await self.web.stop()

        if self.is_alive():
            # Disconnect from XMPP server
            await self.client.disconnect()
            logger.info("Client disconnected.")

        # slixmpp leaves its sending loop running after disconnecting (it is only
        # cancelled when the client is garbage collected): one task per agent
        sending_loop = getattr(self.client, "_run_out_filters", None)
        if sending_loop is not None and not sending_loop.done():
            sending_loop.cancel()
            await asyncio.wait([sending_loop])

        self._alive.clear()
        self._stopped.set()
        # the messages sent to it from this process go through XMPP from now on
        if (
            self.container.has_agent(str(self.jid))
            and self.container.get_agent(str(self.jid)) is self
        ):
            self.container.unregister(self.jid)

    @staticmethod
    async def _wait_behaviours(behaviours: list[Behaviour], timeout: float) -> None:
        """Waits for the (killed) behaviours to end, and cancels the late ones."""
        # A behaviour stopping its own agent, directly or from a task it created
        # (e.g. asyncio.gather), is not waited for: it ends after stop() returns.
        current = asyncio.current_task()
        caller = running_behaviour.get()
        tasks = {
            b._task
            for b in behaviours
            if b._task is not None
            and b._task is not current
            and b is not caller
            and not b._task.done()
        }
        if not tasks:
            return
        _, pending = await asyncio.wait(tasks, timeout=timeout)
        if pending:
            logger.warning(
                f"Cancelling {len(pending)} behaviour(s) still running {timeout}s "
                "after stopping the agent."
            )
            for task in pending:
                task.cancel()
            await asyncio.wait(pending, timeout=1.0)

    async def __aenter__(self) -> Self:
        """
        ``async with Agent(jid, password) as agent:`` starts the agent (with the
        default arguments of ``start()``) and stops it at the end of the block,
        even if an exception is raised.
        """
        await self.start()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.stop()

    async def send(self, msg: Message) -> None:
        """
        Sends a message from the agent itself, outside its behaviours (e.g. from
        ``setup()`` or from the main coroutine).

        The sender is the agent if it is not set. As ``behaviour.send()``, the
        message is delivered directly to a receiver in the same process, or
        through XMPP otherwise.

        Args:
            msg (spade.message.Message): the message to be sent.

        Raises:
            RuntimeError: if the agent is not started.
        """
        if not self.is_alive():
            raise RuntimeError(
                f"Agent {self.jid} cannot send messages: it is not started"
            )
        if msg.empty_sender():
            msg.sender = str(self.jid)
        await self.container.send(msg, self)
        msg.sent = True
        self.traces.append(msg)
        self.events.publish(EventKind.MESSAGE_SENT, message=msg, behaviour=None)

    async def _xmpp_send(self, msg: Message) -> None:
        msg.prepare(self.client).send()

    async def _wait_until_stopped(self) -> None:
        """Waits until the agent is stopped (it returns at once if it is not alive)."""
        await self._stopped.wait()

    def is_alive(self) -> bool:
        """
        Checks if the agent is alive.

        Returns:
          bool: wheter the agent is alive or not

        """
        return self._alive.is_set()

    def set(self, name: str, value: Any) -> None:
        """
        Stores a knowledge item in the agent knowledge base.

        Args:
          name (str): name of the item
          value (object): value of the item

        """
        self._values[name] = value

    def get(self, name: str) -> Any:
        """
        Recovers a knowledge item from the agent's knowledge base.

        Args:
          name(str): name of the item

        Returns:
          object: the object retrieved or None

        """
        if name in self._values:
            return self._values[name]
        else:
            return None

    def _message_received(self, msg: slixmppMessage) -> list[asyncio.Future[Any]]:
        """
        Callback run when an XMPP Message is reveived.
        This callback delivers the message to every behaviour
        that is waiting for it. First, the aioxmpp.Message is
        converted to spade.message.Message

        Args:
          msg (slixmpp.Message): the message just received.

        Returns:
            list(asyncio.Future): a list of futures of the appended of the message at each matched behaviour.

        """

        return self.dispatch(Message.from_node(msg))

    def dispatch(self, msg: Message) -> list[asyncio.Future[Any]]:
        """
        Dispatch the message to every behaviour that is waiting for
        it using their templates match.

        Args:
          msg (spade.message.Message): the message to dispatch.

        Returns:
            list(asyncio.Future): a future for the queuing of the message in each matching behaviour.

        """
        logger.debug("Got message: %s", msg)
        tasks: list[asyncio.Future[Any]] = []
        matched: list[dict[str, Any]] = []
        for behaviour in (x for x in self.behaviours if x.match(msg)):
            if getattr(behaviour.enqueue, "__func__", None) is Behaviour.enqueue:
                # straight to the mailbox: no task per message and behaviour
                behaviour.queue.put_nowait(msg)
                queued = asyncio.get_running_loop().create_future()
                queued.set_result(None)
                tasks.append(queued)
            else:  # enqueue() overridden (e.g. to wake up the behaviour)
                tasks.append(self.submit(behaviour.enqueue(msg)))
            logger.debug("Message enqueued to behaviour: %s", behaviour)
            self.traces.append(msg, category=str(behaviour))
            matched.append(behaviour_ref(behaviour))
        if matched:
            self.events.publish(
                EventKind.MESSAGE_RECEIVED, message=msg, behaviours=matched
            )
        else:
            logger.warning(f"No behaviour matched for message: {msg}")
            self.traces.append(msg)
            self.events.publish(EventKind.MESSAGE_UNMATCHED, message=msg, behaviours=[])
        return tasks
