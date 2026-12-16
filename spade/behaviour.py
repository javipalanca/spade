import asyncio
import collections
import contextvars
import itertools
import logging
import math
import os
from pathlib import Path
import time
import weakref
from abc import ABCMeta, abstractmethod
from asyncio import CancelledError
from collections.abc import Awaitable, Callable
from datetime import timedelta, datetime
from threading import Event
from typing import IO, TYPE_CHECKING, Any, TypeVar
from urllib.parse import urlparse

import aiohttp
from slixmpp.plugins.xep_0363.http_upload import (
    UploadServiceNotFound,
    FileTooBig,
    HTTPError,
)

from .events import EventKind, behaviour_ref
from .message import Message
from .template import Template

if TYPE_CHECKING:
    from .agent import Agent
    from .barrier import Barrier, BarrierPass
    from .presence import PresenceManager
    from .web import WebApp

now = datetime.now

logger = logging.getLogger("spade.behaviour")

BehaviourType = TypeVar("BehaviourType", bound="Behaviour")

# receive() without timeout does not wait. Called this many times in a row on an
# empty mailbox within BUSY_LOOP_WINDOW seconds, the behaviour is busy waiting.
BUSY_LOOP_POLLS = 1000
BUSY_LOOP_WINDOW = 1.0
_busy_loop_warned: set[type] = set()  # behaviour classes already warned about

_KILLED = object()  # result of a wait interrupted by kill()

# the ids of the behaviours: unique in the process (e.g. to find one in the web)
_behaviour_ids = itertools.count(1)

# str() of each behaviour class (weak keys: classes created at runtime are freed)
_behaviour_names: "weakref.WeakKeyDictionary[type, str]" = weakref.WeakKeyDictionary()

# The behaviour whose task is running the current code. Tasks created from a
# behaviour (asyncio.gather, create_task, Agent.submit) inherit it, so Agent.stop()
# knows which behaviour is (maybe indirectly) waiting for it to finish.
running_behaviour: "contextvars.ContextVar[Behaviour | None]" = contextvars.ContextVar(
    "spade_running_behaviour", default=None
)


def _describe(value: Any) -> Any:
    """A value (e.g. an exit code) as it can be sent as JSON."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, BaseException):
        return f"{type(value).__name__}: {value}"
    return repr(value)


def _resolve(waiter: asyncio.Future[Any], result: Any) -> None:
    if not waiter.done():
        waiter.set_result(result)


class Mailbox(asyncio.Queue[Message]):
    """
    The mailbox of a behaviour: an asyncio.Queue that also wakes up the waits of
    ``Behaviour.receive()``, which do not need a task.
    """

    def _init(self, maxsize: int) -> None:
        super()._init(maxsize)
        self.message_waiters: set[asyncio.Future[Any]] = set()

    def _put(self, item: Message) -> None:
        super()._put(item)
        for waiter in self.message_waiters:
            _resolve(waiter, True)


class BehaviourNotFinishedException(Exception):
    """ """

    pass


class NotValidState(Exception):
    """ """

    pass


class NotValidTransition(Exception):
    """ """

    pass


class Behaviour(object, metaclass=ABCMeta):
    """
    Base class of every behaviour (cyclic, one shot, periodic, timeout, FSM...).

    It runs ``run()`` until the behaviour is done or killed: by default, until it is
    killed (as a ``CyclicBehaviour``). To create a behaviour, inherit from one of its
    subclasses and override ``run()`` (and ``on_start()`` and ``on_end()`` if needed).
    """

    __slots__ = (
        "id",
        "started_at",
        "ended_at",
        "agent",
        "template",
        "_force_kill",
        "_is_done",
        "_ended",
        "_exit_code",
        "presence",
        "web",
        "is_running",
        "queue",
        "on_start",
        "on_end",
        "_task",
        "_waiters",
        "_empty_polls",
        "_empty_polls_since",
    )

    def __init__(self) -> None:
        # unique in the process: it tells apart two behaviours of the same class
        self.id: int = next(_behaviour_ids)
        # when its last run started and ended (None until then)
        self.started_at: datetime | None = None
        self.ended_at: datetime | None = None
        # set when the behaviour is added to an agent (None until then)
        self.agent: Agent = None  # type: ignore[assignment]
        self.presence: PresenceManager = None  # type: ignore[assignment]
        self.web: WebApp = None  # type: ignore[assignment]
        self.queue: Mailbox = None  # type: ignore[assignment]
        self._is_done: asyncio.Event = None  # type: ignore[assignment]
        # set when the run of the behaviour ends (for join)
        self._ended: asyncio.Event = None  # type: ignore[assignment]

        self.template: Template | None = None
        self._force_kill = Event()
        self._exit_code: Any = 0
        self.is_running = False
        self._task: asyncio.Task[None] | None = None
        self._waiters: set[asyncio.Future[Any]] = set()  # waits ended by kill()
        self._empty_polls = 0
        self._empty_polls_since = 0.0

        # run when the behaviour starts and when it ends (they may be overridden)
        self.on_start: Callable[[], Awaitable[None]]
        self.on_end: Callable[[], Awaitable[None]]
        for name in ("on_start", "on_end"):
            if getattr(type(self), name) is getattr(Behaviour, name):
                setattr(self, name, getattr(self, f"_default_{name}"))

    def set_agent(self, agent: "Agent") -> None:
        """
        Links behaviour with its owner agent

        Args:
          agent (spade.agent.Agent): the agent who owns the behaviour

        """
        self.agent = agent
        # the same events are kept: a join() in progress keeps waiting on them
        if self._is_done is None:
            self._is_done = asyncio.Event()
            self._ended = asyncio.Event()
        self._mark_running()
        self.queue = Mailbox()
        self.presence = agent.presence
        self.web = agent.web

    def set_template(self, template: Template | None) -> None:
        """
        Sets the template that is used to match incoming
        messages with this behaviour.

        Args:
          template (spade.template.Template): the template to match with

        """
        self.template = template

    def match(self, message: Message) -> bool:
        """
        Matches a message with the behaviour's template

        Args:
          message(spade.message.Message): the message to match with

        Returns:
          bool: wheter the messaged matches or not

        """
        if self.template:
            return self.template.match(message)
        return True

    def set(self, name: str, value: Any) -> None:
        """
        Stores a knowledge item in the agent knowledge base.

        Args:
          name (str): name of the item
          value (Any): value of the item

        """
        self.agent.set(name, value)

    def get(self, name: str) -> Any:
        """
        Recovers a knowledge item from the agent's knowledge base.

        Args:
          name (str): name of the item

        Returns:
          Any: the object retrieved or None

        """
        return self.agent.get(name)

    def start(self) -> None:
        """starts behaviour in the event loop"""
        previous = self._task
        self._force_kill = Event()  # every run starts alive
        self._task = self.agent.submit(self._start(previous))
        self.is_running = True

    def _is_current_run(self) -> bool:
        """Whether the running coroutine belongs to the last start() of the behaviour."""
        return self._task is None or self._task is asyncio.current_task()

    async def _start(self, previous: asyncio.Task[None] | None = None) -> None:
        """
        Start coroutine. runs on_start coroutine and then
        runs the _step coroutine where the body of the behaviour
        is called.

        Args:
          previous (asyncio.Task, optional): the task of the previous run of the
            behaviour, if it was added again before that run finished.
        """
        if previous is not None and not previous.done():
            # The previous run (removed or killed) ends, with its on_end, first.
            await asyncio.wait([previous])
        running_behaviour.set(self)
        await self.agent._alive.wait()
        self.started_at = now()
        self.ended_at = None
        self.agent.events.behaviour_event(EventKind.BEHAVIOUR_STARTED, self)
        try:
            await self.on_start()
        except Exception as e:
            logger.exception("Exception running on_start in behaviour %s: %s", self, e)
            self.kill(exit_code=e)
        await self._step()
        if self._is_current_run():
            self._mark_done()

    def _mark_done(self) -> None:
        """The behaviour is done: is_done() is True and join() returns."""
        self._is_done.clear()
        self._ended.set()

    def _mark_running(self) -> None:
        """The behaviour runs (again): is_done() is False and join() waits."""
        self._is_done.set()
        self._ended.clear()

    def kill(self, exit_code: Any | None = None) -> None:
        """
        Stops the behaviour

        Args:
          exit_code (object, optional): the exit code of the behaviour (Default value = None)

        """
        self._force_kill.set()
        if exit_code is not None:
            self._exit_code = exit_code
        logger.debug("Killing behaviour %s with exit code: %s", self, exit_code)
        self._interrupt_wait()

    def _interrupt_wait(self) -> None:
        """Ends the waits in progress (receive, or the sleep of a periodic behaviour)."""
        for waiter in list(self._waiters):
            loop = waiter.get_loop()
            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                _resolve(waiter, _KILLED)
            else:  # kill() from another thread
                loop.call_soon_threadsafe(_resolve, waiter, _KILLED)

    async def _wait(self, timeout: float | None, for_message: bool = False) -> bool:
        """
        Waits ``timeout`` seconds (None: no limit) or, if ``for_message``, until a
        message arrives to the mailbox. It does not create any task.

        kill() interrupts the wait: then it raises asyncio.CancelledError, which
        ends the current run() of the behaviour (and its on_end() is run).

        Returns:
            bool: whether a message arrived (False: the timeout was reached).
        """
        loop = asyncio.get_running_loop()
        waiter = loop.create_future()
        timer = None
        if timeout is not None:
            timer = loop.call_later(timeout, _resolve, waiter, False)
        self._waiters.add(waiter)
        if for_message:
            self.queue.message_waiters.add(waiter)
        try:
            result = await waiter
        finally:
            self._waiters.discard(waiter)
            self.queue.message_waiters.discard(waiter)
            if timer is not None:
                timer.cancel()
        if result is _KILLED:
            raise CancelledError(f"Behaviour {self} killed")
        return result

    def is_killed(self) -> bool:
        """
        Checks if the behaviour was killed by means of the kill() method.

        Returns:
          bool: whether the behaviour is killed or not

        """
        return self._force_kill.is_set()

    @property
    def exit_code(self) -> Any:
        """
        Returns the exit_code of the behaviour.
        It only works when the behaviour is done or killed,
        otherwise it raises an exception.

        Returns:
          object: the exit code of the behaviour

        Raises:
            BehaviourNotFinishedException: if the behaviour is not yet finished

        """
        if self._done() or self.is_killed():
            return self._exit_code
        else:
            raise BehaviourNotFinishedException

    @exit_code.setter
    def exit_code(self, value: Any) -> None:
        """
        Sets a new exit code to the behaviour.

        Args:
          value (object): the new exit code

        """
        self._exit_code = value

    def _done(self) -> bool:
        """
        Returns True if the behaviour has finished
        else returns False

        Returns:
          bool: whether the behaviour is finished or not

        """
        return False

    def is_done(self) -> bool:
        """
        Check if the behaviour is finished

        Returns:
             bool: whether the behaviour is finished or not
        """
        return not self._is_done.is_set()

    async def join(self, timeout: float | None = None) -> None:
        """
        Wait for the behaviour to complete

        Args:
            timeout (Optional[float]): an optional timeout to wait to join (if None, the join is blocking)

        Returns:
            None

        Raises:
            TimeoutError: if the timeout is reached
        """

        return await self._async_join(timeout=timeout)

    async def _async_join(self, timeout: float | None) -> None:
        """
        Coroutine to wait until a behaviour is finished

        Args:
            timeout (Optional[float]): an optional timeout to wait to join

        Raises:
            TimeoutError: fi the timeout is reached
        """
        if self.is_done():
            return
        try:
            await asyncio.wait_for(self._ended.wait(), timeout)
        except TimeoutError:
            raise TimeoutError from None

    async def _default_on_start(self) -> None:
        """
        Coroutine called before the behaviour is started.
        """
        pass

    async def _default_on_end(self) -> None:
        """
        Coroutine called after the behaviour is done or killed.
        """
        pass

    @abstractmethod
    async def run(self) -> None:
        """
        Body of the behaviour.
        To be implemented by user.
        """
        raise NotImplementedError  # pragma: no cover

    async def _run(self) -> None:
        """
        Function to be overload by more complex behaviours.
        In other case it just calls run() coroutine.
        """
        await self.run()

    async def _step(self) -> None:
        """
        Main loop of the behaviour.
        checks whether behaviour is done or killed,
        ortherwise it calls run() coroutine.
        """
        while not self._done() and not self.is_killed() and self._is_current_run():
            try:
                await self._run()
                await asyncio.sleep(0)  # relinquish cpu
            except CancelledError:
                # kill() while waiting in receive() (or for the next period), or
                # Agent.stop() cancelling the behaviours still running after its
                # timeout: the behaviour ends, running its on_end
                logger.debug("Behaviour {} cancelled".format(self))
                self._force_kill.set()
                task = asyncio.current_task()
                if task is not None:
                    task.uncancel()  # the cancellation is handled: on_end runs
                break
            except Exception as e:
                logger.exception("Exception running behaviour %s: %s", self, e)
                self.kill(exit_code=e)
        try:
            await self.on_end()
        except Exception as e:
            logger.exception("Exception running on_end in behaviour %s: %s", self, e)
            self.kill(exit_code=e)
        if self._is_current_run():
            self.is_running = False
            self.ended_at = now()
            self.agent.events.behaviour_event(
                EventKind.BEHAVIOUR_ENDED,
                self,
                killed=self.is_killed(),
                exit_code=_describe(self._exit_code),
            )
            self.agent._behaviour_finished(self)

    async def enqueue(self, message: Message) -> None:
        """
        Enqueues a message in the behaviour's mailbox.

        It can be overridden to be told of every new message: the override must
        call ``await super().enqueue(message)``, which puts the message in the
        mailbox at once.

        Args:
            message (spade.message.Message): the message to be enqueued
        """
        self.queue.put_nowait(message)  # the mailbox has no size limit

    def mailbox_size(self) -> int:
        """
        Checks if there is a message in the mailbox

        Returns:
          int: the number of messages in the mailbox

        """
        return self.queue.qsize()

    async def send(self, msg: Message) -> None:
        """
        Sends a message.

        Args:
            msg (spade.message.Message): the message to be sent.
        """
        if msg.empty_sender():
            msg.sender = str(self.agent.jid)
            logger.debug("Adding agent's jid as sender to message: %s", msg)
        await self.agent.container.send(msg, self)
        msg.sent = True
        self.agent.traces.append(msg, category=str(self))
        self.agent.events.publish(
            EventKind.MESSAGE_SENT, message=msg, behaviour=self._event_ref()
        )

    def _event_ref(self) -> dict[str, Any]:
        """How the events name this behaviour (e.g. the ones of its messages)."""
        return behaviour_ref(self)

    async def _xmpp_send(self, msg: Message) -> None:
        slixmpp_msg = msg.prepare(self.agent.client)
        slixmpp_msg.send()

    async def wait_at(
        self, barrier: "Barrier", timeout: float | None = None
    ) -> "BarrierPass":
        """Waits until the barrier releases its agents.

        Any barrier can be waited at, at any moment, and again and again: the agents
        of a barrier with participants (each wait is a new round), any agent at a
        barrier by number (each ``parties`` agents are a batch), and the members of
        an open group (see :meth:`join_barrier`). The behaviours of an agent that
        wait at the same barrier at the same time count as one arrival.

        Args:
          barrier (Barrier): the barrier to wait at
          timeout (float | None): seconds to wait at most (default: the ``timeout``
            of the barrier, or forever). It only gives up this wait: the agent goes
            on running.

        Returns:
          BarrierPass: which release it was (``generation``), the place of the
          agent in it (``index``) and the agents released (up to 100 of them).

        Raises:
          BarrierTimeout: if it was not released in time
          BarrierBroken: if the coordinator aborted the barrier
          BarrierError: if the barrier does not take this agent
        """
        return await barrier._arrive(self.agent, timeout)

    async def join_barrier(
        self, barrier: "Barrier", timeout: float | None = None
    ) -> None:
        """Joins the agent to an open group: its releases wait for it from now on.

        If some members wait at the barrier now, they wait for this agent too. It
        ends when the coordinator has it as a member.

        Raises:
          BarrierTimeout: if the coordinator did not answer in time
          BarrierError: if it is not an open group
        """
        from .barrier_groups import hub_of

        await hub_of(self.agent).join(barrier, timeout)

    async def leave_barrier(self, barrier: "Barrier") -> None:
        """The agent leaves an open group: its releases no longer wait for it."""
        from .barrier_groups import hub_of

        hub_of(self.agent).leave(barrier)

    async def receive(self, timeout: float | None = None) -> Message | None:
        """
        Receives a message for this behaviour.

        * ``receive()`` or ``receive(timeout=0)``: does not wait. It returns the
          first message of the mailbox, or None if it is empty.
        * ``receive(timeout=10)``: waits at most 10 seconds for a message, and
          returns None if none arrives.
        * ``receive(timeout=math.inf)``: waits for a message without time limit.

        Killing the behaviour (``kill()``, ``Agent.stop()``,
        ``Agent.remove_behaviour()``) interrupts the wait: the current ``run()``
        ends there with ``asyncio.CancelledError`` (``finally`` blocks are run),
        and then ``on_end()`` is run. A killed behaviour does not wait (e.g. in its
        ``on_end()``): ``receive()`` returns the first message, or None.

        Warning:
            ``receive()`` without timeout does not wait: calling it in a loop (e.g.
            in the ``run()`` of a CyclicBehaviour) with an empty mailbox keeps the
            CPU busy. Use a timeout to wait for the messages.

        Args:
            timeout (float, optional): maximum number of seconds to wait
                (``math.inf``: no limit; None or 0: no wait)

        Returns:
            spade.message.Message: a Message or None
        """
        if self.queue.empty():
            if not timeout or timeout < 0 or self.is_killed():
                if timeout is None:
                    self._check_busy_loop()
                return None
            loop = asyncio.get_running_loop()
            deadline = None if math.isinf(timeout) else loop.time() + timeout
            # a loop, in case another coroutine of the behaviour takes the message
            while self.queue.empty():
                remaining = None if deadline is None else deadline - loop.time()
                if remaining is not None and remaining <= 0:
                    return None
                if not await self._wait(remaining, for_message=True):
                    return None
        self._empty_polls = 0
        msg = self.queue.get_nowait()
        container = getattr(self.agent, "container", None)
        if container is not None and container._message_hooks:
            container._hook_receive(msg, self)
        return msg

    def _check_busy_loop(self) -> None:
        """Warns once per class when receive() without timeout is busy waiting."""
        clock = time.monotonic()
        if self._empty_polls == 0:
            self._empty_polls_since = clock
        self._empty_polls += 1
        if self._empty_polls < BUSY_LOOP_POLLS:
            return
        if (
            clock - self._empty_polls_since <= BUSY_LOOP_WINDOW
            and type(self) not in _busy_loop_warned
        ):
            _busy_loop_warned.add(type(self))
            logger.warning(
                f"Behaviour {type(self).__name__} calls receive() without timeout "
                "in a loop with an empty mailbox: receive() does not wait, so the "
                "agent is busy waiting. Use receive(timeout=...) to wait for "
                "messages (math.inf: no limit), or receive(timeout=0) to poll the "
                "mailbox on purpose."
            )
        self._empty_polls = 0

    async def upload_file(
        self, filename: str, input_file: IO[bytes] | None
    ) -> str | None:
        """
        Discovers the XEP 0363 service, and tries to send the file.

        Args:
            filename (str): Path to the file to upload (or only the name if ``input_file`` is provided)
            input_file (IO[bytes]): Optional binary file stream on the file

        Returns:
            An url used to download the uploaded file (GET HTTP method)
        """
        try:
            return await self.agent.client.plugin["xep_0363"].upload_file(
                filename=filename, input_file=input_file
            )
        except UploadServiceNotFound:
            logger.error("HTTP Upload service not found in server. Unable to upload")
            return None
        except FileTooBig:
            logger.error("File exceed the size limits of the server")
            return None
        except HTTPError:
            logger.error("HTTP Error during the upload")
            return None
        except Exception:
            logger.error("Service unavailable")
            return None

    async def send_file(self, to: str, url: str) -> None:
        """
        Sends the url containing the file uploaded via the ``upload_file`` method.
        This method does not ensure nor check that the url is valid.

        Args:
            to (str): JID of the agent to send the file
            url (str): Url obtained by using the ``upload_file`` class method

        """
        msg = Message(to=to)
        msg.set_metadata("performative", "0363")
        msg.set_metadata("url", url)
        await self.send(msg)

    async def upload_and_send_file(
        self, to: str, filename: str, input_file: IO[bytes] | None
    ) -> str | None:
        """
        Discovers the XEP 0363 service, and tries to send the file.
        In a success case, the url of the file will be automatically send
        to the ``to`` parameter

        Args:
            to (str): JID of the user to send the new uploaded file
            filename (str): Path to the file to upload (or only the name if ``input_file`` is provided)
            input_file (IO[bytes]): Optional binary file stream on the file

        Returns:
            The url obtained in the file upload. Can be reused with other agents.
        """
        url = await self.upload_file(filename, input_file)
        if url:
            await self.send_file(to, url)
        return url

    async def download_file(self, url: str, dest_path: str | None) -> Path | None:
        """
        Downloads a file from a 0363 slot (url) into the ``dest_path``
        (or execution dir if not provided)

        Args:
            url (str): URL of the slot to download.
            dest_path (str): Path to put the downloaded file. Must be an existing dir.
        """
        if dest_path is None:
            dest_path = os.getcwd()

        path = Path(dest_path)
        if path.suffix or not path.is_dir():
            raise ValueError(
                "dest_path must be an existing valid dir, with no filename"
            )

        filename = Path(urlparse(url).path).name or "download"
        filepath = path / filename

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url) as resp:
                    if not resp.ok:
                        logger.error(
                            f"Error downloading from {url}: HTTP {resp.status}"
                        )
                        return None
                    # the disk is written in a thread, not to block the event loop
                    file = await asyncio.to_thread(open, filepath, "wb")
                    try:
                        async for chunk in resp.content.iter_chunked(65536):
                            await asyncio.to_thread(file.write, chunk)
                    finally:
                        await asyncio.to_thread(file.close)

            return filepath
        except aiohttp.ClientError as e:
            logger.error(f"Error downloading from {url}: {e}")
            filepath.unlink(missing_ok=True)  # do not leave half a file
            return None

    def __str__(self) -> str:
        # it names the traces of every message: computed once per class
        cls = self.__class__
        try:
            return _behaviour_names[cls]
        except KeyError:
            name = "{}/{}".format(
                "/".join(base.__name__ for base in cls.__bases__), cls.__name__
            )
            _behaviour_names[cls] = name
            return name


class CyclicBehaviour(Behaviour, metaclass=ABCMeta):
    """This behaviour is executed cyclically until it is stopped."""

    __slots__ = ()


class OneShotBehaviour(CyclicBehaviour, metaclass=ABCMeta):
    """This behaviour is only executed once"""

    __slots__ = "_already_executed"

    def __init__(self) -> None:
        super().__init__()
        self._already_executed = False

    def _done(self) -> bool:
        """ """
        if not self._already_executed:
            self._already_executed = True
            return False
        return True


def _seconds_until(moment: datetime) -> float:
    """Seconds from now until ``moment`` (naive: local time, or timezone aware)."""
    return (moment - datetime.now(moment.tzinfo)).total_seconds()


class PeriodicBehaviour(CyclicBehaviour, metaclass=ABCMeta):
    """This behaviour is executed periodically with an interval"""

    __slots__ = ("_period", "_next_activation", "_deadline")

    def __init__(self, period: float, start_at: datetime | None = None) -> None:
        """
        Creates a periodic behaviour.

        Args:
            period (float): interval of the behaviour in seconds
            start_at (datetime.datetime): whether to start the behaviour with an offset
                (naive, in local time, or timezone aware)
        """
        super().__init__()
        self._period: timedelta
        self.period = period  # seconds

        if start_at:
            self._next_activation = start_at
        else:
            self._next_activation = now()
        # when to run next, in time.monotonic() seconds: changes of the wall
        # clock (DST, NTP) do not move the activations
        self._deadline: float | None = None

    @property
    def period(self) -> timedelta:
        """Get the period."""
        return self._period

    @period.setter
    def period(self, value: float) -> None:
        """
        Set the period.

        Args:
          value (float): seconds
        """
        if value < 0:
            raise ValueError("Period must be greater or equal than zero.")
        self._period = timedelta(seconds=value)

    async def _run(self) -> None:
        clock = time.monotonic()
        if self._deadline is None:
            self._deadline = clock + _seconds_until(self._next_activation)
        remaining = self._deadline - clock
        if remaining <= 0:
            logger.debug("Periodic behaviour activated: %s", self)
            await self.run()
            clock = time.monotonic()
            period = self._period.total_seconds()
            if period <= 0:
                self._deadline = clock
            elif self._deadline <= clock:
                # the activations missed while running are skipped
                missed = math.floor((clock - self._deadline) / period) + 1
                self._deadline += missed * period
            self._next_activation = datetime.now(
                self._next_activation.tzinfo
            ) + timedelta(seconds=self._deadline - clock)
        else:
            logger.debug(
                "Periodic behaviour going to sleep for %s seconds: %s", remaining, self
            )
            await self._wait(remaining)


class TimeoutBehaviour(OneShotBehaviour, metaclass=ABCMeta):
    """This behaviour is executed once at after specified datetime"""

    __slots__ = ("_timeout", "_timeout_triggered", "_deadline")

    def __init__(self, start_at: datetime) -> None:
        """
        Creates a timeout behaviour, which is run at start_at

        Args:
            start_at (datetime.datetime): when to start the behaviour (naive, in
                local time, or timezone aware)
        """
        super().__init__()

        self._timeout = start_at
        self._timeout_triggered = False
        self._deadline: float | None = None  # in time.monotonic() seconds

    async def _run(self) -> None:
        if self._deadline is None:
            self._deadline = time.monotonic() + _seconds_until(self._timeout)
        remaining = self._deadline - time.monotonic()
        if remaining > 0:
            logger.debug(
                "Timeout behaviour going to sleep for %s seconds: %s", remaining, self
            )
            await self._wait(remaining)  # kill() interrupts it
        if time.monotonic() >= self._deadline:
            logger.debug("Timeout behaviour activated: %s", self)
            await self.run()
            self._timeout_triggered = True

    def _done(self) -> bool:
        """ """
        return self._timeout_triggered


class State(OneShotBehaviour, metaclass=ABCMeta):
    """A state of a FSMBehaviour is a OneShotBehaviour"""

    __slots__ = ("next_state", "receive", "_fsm", "_state_name")

    def __init__(self) -> None:
        super().__init__()
        self.next_state: str | None = None
        self.receive = None  # type: ignore[assignment]  # the receive() of its FSM
        # the FSM it belongs to, and its name there (set by add_state())
        self._fsm: FSMBehaviour | None = None
        self._state_name: str | None = None

    def _event_ref(self) -> dict[str, Any]:
        """A state is part of its FSM: the events name the FSM and the state."""
        if self._fsm is None:
            return behaviour_ref(self)
        return {**behaviour_ref(self._fsm), "state": self._state_name}

    def set_next_state(self, state_name: str) -> None:
        """
        Set the state to transition to when this state is finished.
        state_name must be a valid state and the transition must be registered.
        If set_next_state is not called then current state is a final state.

        Args:
          state_name (str): the name of the state to transition to

        """
        self.next_state = state_name


class FSMBehaviour(CyclicBehaviour):
    """A behaviour composed of states (oneshotbehaviours) that may transition from one state to another."""

    __slots__ = ("_states", "_transitions", "current_state", "initial_state", "setup")

    def __init__(self) -> None:
        super().__init__()
        self._states: dict[str, State] = {}
        self._transitions: collections.defaultdict[str, list[str]] = (
            collections.defaultdict(list)
        )
        self.current_state: str | None = None
        self.initial_state: str | None = None

        # run when the FSM is created, to add its states and transitions
        self.setup: Callable[[], None]
        if getattr(type(self), "setup") is getattr(FSMBehaviour, "setup"):
            self.setup = self._default_setup

        self.setup()

    def _default_setup(self) -> None:
        """ """
        pass

    def add_state(self, name: str, state: State, initial: bool = False) -> None:
        """Adds a new state to the FSM.

        Args:
          name (str): the name of the state, which is used as its identifier.
          state (spade.behaviour.State): The state class
          initial (bool, optional): wether the state is the initial state or not. (Only one initial state is allowed) (Default value = False)

        """
        if not issubclass(state.__class__, State):
            raise AttributeError("state must be subclass of spade.behaviour.State")
        self._states[name] = state
        state._fsm = self
        state._state_name = name
        if initial:
            self.current_state = name
            self.initial_state = name

    def get_state(self, name: str) -> State:
        return self._states[name]

    def get_states(self) -> dict[str, State]:
        return self._states

    def add_transition(self, source: str, dest: str) -> None:
        """Adds a transition from one state to another.

        Args:
          source (str): the name of the state from where the transition starts
          dest (str): the name of the state where the transition ends

        """
        self._transitions[source].append(dest)

    def is_valid_transition(self, source: str, dest: str) -> bool:
        """
        Checks if a transitions is registered in the FSM

        Args:
          source (str): the source state name
          dest (str): the destination state name

        Returns:
          bool: wether the transition is valid or not

        """
        if dest not in self._states or source not in self._states:
            raise NotValidState
        elif dest not in self._transitions[source]:
            raise NotValidTransition
        return True

    async def _run(self) -> None:
        current = self.current_state
        if current is None:
            raise NotValidState("The FSM has no initial state")
        behaviour = self._states[current]
        if behaviour.agent is not self.agent:
            behaviour.set_agent(self.agent)
        else:  # linked by the agent, or it ran before: it just runs (again)
            behaviour._mark_running()
        # the states receive the messages of the FSM
        behaviour.receive = self.receive  # type: ignore[method-assign]
        logger.info("FSM running state %s", self.current_state)
        self.agent.events.behaviour_event(EventKind.FSM_STATE, self, state=current)
        try:
            await behaviour.on_start()
        except Exception as e:
            logger.exception(
                "Exception running on_start in state %s of %s: %s",
                self.current_state,
                self,
                e,
            )
            self.kill(exit_code=e)
        try:
            await behaviour.run()
        except Exception as e:
            logger.exception(
                "Exception running state %s of %s: %s", self.current_state, self, e
            )
            self.kill(exit_code=e)
        try:
            await behaviour.on_end()
        except Exception as e:
            logger.exception(
                "Exception running on_end in state %s of %s: %s",
                self.current_state,
                self,
                e,
            )
            self.kill(exit_code=e)

        dest = behaviour.next_state
        # the transition is chosen in each run: if the state runs again and does not
        # call set_next_state(), it is a final state (it does not repeat the old one)
        behaviour.next_state = None
        behaviour._mark_done()

        if dest:
            try:
                if self.is_valid_transition(current, dest):
                    logger.info(
                        "FSM transiting from %s to %s.", self.current_state, dest
                    )
                    self.current_state = dest
                    self.agent.events.behaviour_event(
                        EventKind.FSM_TRANSITION, self, source=current, dest=dest
                    )
            except NotValidState as e:
                logger.error(
                    f"FSM could not transitate to state {dest}. That state does not exist."
                )
                self.kill(exit_code=e)
            except NotValidTransition as e:
                logger.error(
                    f"FSM could not transitate to state {dest}. That transition is not registered."
                )
                self.kill(exit_code=e)
        else:
            logger.info(
                "FSM arrived to a final state (no transitions found). Killing FSM."
            )
            self.kill()

    async def run(self) -> None:
        """
        In this kind of behaviour there is no need to overload run.
        The run methods to be overloaded are in the State class.
        """
        raise RuntimeError  # pragma: no cover

    def to_graphviz(self) -> str:
        """
        Converts the FSM behaviour structure to Graphviz syntax

        Returns:
          str: the graph in Graphviz syntax

        """
        graph = "digraph finite_state_machine { rankdir=LR; node [fixedsize=true];"
        for origin, dest in self._transitions.items():
            origin = origin.replace(" ", "_")
            for d in dest:
                d = d.replace(" ", "_")
                graph += "{0} -> {1};".format(origin, d)
        graph += "}"
        return graph
