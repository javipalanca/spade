"""
The logs of the agents, live: the records of ``logging`` are published as ``log``
events of the agent that wrote them (and of its behaviour), so the web interface can
show them as they happen.

A record belongs to an agent if it is written while one of its behaviours runs, or
from a task of the agent (``agent.submit()``, its XMPP client, its web server). The
records of no agent (e.g. of the main coroutine) are published in the events of the
process: ``Container().events``.

The capture is installed when a web interface starts (``install()``). It sees the
records that ``logging`` lets through (whatever its handlers print): if the program did not configure ``logging``
(nothing would be printed below WARNING), the level of the root logger is lowered to
``INFO`` so that the web interface shows them, without printing anything new.
"""

import asyncio
import contextvars
import logging
import threading
import traceback
from typing import TYPE_CHECKING, Any

from .events import EventBus, behaviour_ref

if TYPE_CHECKING:
    from .agent import Agent

LOG = "log"  # the kind of the events of the records

# the agent whose task is running the current code (see Agent.submit())
current_agent: "contextvars.ContextVar[Agent | None]" = contextvars.ContextVar(
    "spade_current_agent", default=None
)

# loggers whose records are not published: the access log of the web server would
# publish a record for each request of the web interface itself
IGNORED = ("aiohttp.access",)

MAX_TEXT = 8000


def _agent_and_behaviour() -> tuple["Agent | None", Any]:
    from .behaviour import running_behaviour

    behaviour = running_behaviour.get()
    if behaviour is not None and behaviour.agent is not None:
        return behaviour.agent, behaviour
    return current_agent.get(), None


class LogCapture:
    """
    Publishes each record of ``logging`` as a ``log`` event: in the events of its
    agent, or in the events of the process (``Container().events``) if it belongs to
    no agent.

    It is not a handler: it sees the records as they are created (with
    ``logging.setLogRecordFactory()``), so it does not change what the handlers of the
    program print, nor whether ``logging.basicConfig()`` configures them.
    """

    def __init__(self, level: int = logging.NOTSET) -> None:
        self.level = level
        self.enabled = True
        self._local = threading.local()  # what is published must not be logged again
        self._factory = logging.getLogRecordFactory()

    def __call__(self, *args: Any, **kwargs: Any) -> logging.LogRecord:
        record = self._factory(*args, **kwargs)
        if (
            self.enabled
            and record.levelno >= self.level
            and not record.name.startswith(IGNORED)
            and not getattr(self._local, "busy", False)
        ):
            self._local.busy = True
            try:
                self.capture(record)
            except Exception:  # pragma: no cover (logging must never break an agent)
                pass
            finally:
                self._local.busy = False
        return record

    def capture(self, record: logging.LogRecord) -> None:
        agent, behaviour = _agent_and_behaviour()
        data = self.data(record)
        if behaviour is not None:
            data["behaviour"] = behaviour_ref(behaviour)
        if agent is not None:
            bus, loop = agent.events, agent.loop
        else:
            from .container import Container

            container = Container()
            bus, loop = container.events, container.loop
        self._publish(bus, loop, data)

    @staticmethod
    def _publish(
        bus: EventBus, loop: asyncio.AbstractEventLoop | None, data: dict[str, Any]
    ) -> None:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if loop is not None and running is not loop and loop.is_running():
            # a record of another thread: the bus is used in the loop of the agent
            loop.call_soon_threadsafe(lambda: bus.publish(LOG, **data))
        else:
            bus.publish(LOG, **data)

    @staticmethod
    def data(record: logging.LogRecord) -> dict[str, Any]:
        """What the event of a record says."""
        try:
            text = record.getMessage()
        except Exception:  # a wrong format string: what was logged
            text = f"{record.msg!r} {record.args!r}"
        exception = None
        if record.exc_info and record.exc_info[0] is not None:
            exception = "".join(traceback.format_exception(*record.exc_info))
        elif record.exc_text:
            exception = record.exc_text
        return {
            "level": record.levelname,
            "levelno": record.levelno,
            "logger": record.name,
            "text": text[:MAX_TEXT],
            "exception": exception[-MAX_TEXT:] if exception else None,
            "source": f"{record.pathname}:{record.lineno}",
            "function": record.funcName,
            "thread": record.threadName,
        }


_capture: LogCapture | None = None


def _level(level: int | str | None) -> int | None:
    if isinstance(level, str):
        number = logging.getLevelName(level.upper())
        if not isinstance(number, int):
            raise ValueError(f"Unknown logging level: {level}")
        return number
    return level


def install(level: int | str | None = None) -> LogCapture:
    """
    Starts publishing the records of ``logging`` as events (once per process; later
    calls only change the level).

    Args:
        level: the lowest level published (by default, every record that ``logging``
            lets through). If ``logging`` is not configured (the root logger has no
            handlers), the root logger is lowered to this level (``INFO`` by default):
            without handlers only warnings are printed, so nothing new is printed.

    Returns:
        The capture of the records.
    """
    global _capture
    number = _level(level)
    root = logging.getLogger()
    if not root.handlers:
        wanted = number if number is not None else logging.INFO
        if root.level > wanted:
            root.setLevel(wanted)
    if _capture is None:
        _capture = LogCapture()
        logging.setLogRecordFactory(_capture)
    _capture.enabled = True
    if number is not None:
        _capture.level = number
    return _capture


def uninstall() -> None:
    """Stops publishing the records of ``logging`` as events."""
    global _capture
    if _capture is None:
        return
    if logging.getLogRecordFactory() is _capture:
        logging.setLogRecordFactory(_capture._factory)
    else:  # another factory wraps it: it is only disabled
        _capture.enabled = False
    _capture = None


def effective_level() -> str:
    """The name of the lowest level that reaches the web interface."""
    level = logging.getLogger().getEffectiveLevel()
    if _capture is not None:
        level = max(level, _capture.level)
    return logging.getLevelName(level)
