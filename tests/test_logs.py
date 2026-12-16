import asyncio
import logging

import pytest

from spade import logs
from spade.behaviour import OneShotBehaviour
from spade.container import Container

from .factories import MockedAgentFactory


@pytest.fixture
def capture():
    root = logging.getLogger()
    level = root.level
    factory = logging.getLogRecordFactory()
    yield logs.install()
    logs.uninstall()
    root.setLevel(level)
    assert logging.getLogRecordFactory() is factory


def log_events(bus):
    return [e for e in bus.list(kinds=["log"])]


def test_a_record_of_no_agent_goes_to_the_events_of_the_process(capture):
    container = Container()
    logging.getLogger("myapp").warning("Hello %s", "world")
    event = log_events(container.events)[-1]
    assert event.data["text"] == "Hello world"
    assert event.data["level"] == "WARNING"
    assert event.data["logger"] == "myapp"
    assert event.data["source"].endswith(
        "test_logs.py:" + event.data["source"].split(":")[-1]
    )


async def test_a_record_of_a_behaviour_goes_to_its_agent(capture):
    logging.getLogger("myapp").setLevel(logging.INFO)
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    class Talk(OneShotBehaviour):
        async def run(self):
            logging.getLogger("myapp").info("Inside")
            try:
                raise ValueError("boom")
            except ValueError:
                logging.getLogger("myapp").exception("Failed")

    behaviour = Talk()
    agent.add_behaviour(behaviour)
    await behaviour.join()
    events = log_events(agent.events)
    texts = [e.data["text"] for e in events]
    assert "Inside" in texts and "Failed" in texts
    failed = next(e for e in events if e.data["text"] == "Failed")
    assert failed.data["behaviour"]["id"] == behaviour.id
    assert "ValueError: boom" in failed.data["exception"]
    assert failed.data["levelno"] == logging.ERROR
    await agent.stop()


async def test_a_task_of_the_agent_logs_to_it(capture):
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    async def work():
        logging.getLogger("myapp").warning("From a task")

    await agent.submit(work())
    assert [e.data["text"] for e in log_events(agent.events)][-1] == "From a task"
    assert "behaviour" not in log_events(agent.events)[-1].data
    await agent.stop()


async def test_a_record_of_another_thread_goes_to_its_agent(capture):
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    def blocking():
        logging.getLogger("myapp").warning("From a thread")

    async def work():
        await asyncio.to_thread(blocking)

    await agent.submit(work())
    await asyncio.sleep(0.05)  # it is published in the loop of the agent
    assert [e.data["text"] for e in log_events(agent.events)][-1] == "From a thread"
    await agent.stop()


def test_ignored_loggers_and_level(capture):
    container = Container()
    before = len(log_events(container.events))
    logging.getLogger("aiohttp.access").warning("GET /spade/api/events")
    assert len(log_events(container.events)) == before

    logs.install("ERROR")
    logging.getLogger("myapp").warning("too low")
    assert len(log_events(container.events)) == before
    logging.getLogger("myapp").error("high enough")
    assert log_events(container.events)[-1].data["text"] == "high enough"
    assert logs.effective_level() == "ERROR"


def test_the_root_logger_is_lowered_only_if_logging_is_not_configured():
    root = logging.getLogger()
    level, handlers = root.level, root.handlers[:]
    try:
        root.handlers = []
        root.setLevel(logging.WARNING)
        logs.install()
        assert root.level == logging.INFO
        logs.uninstall()

        root.handlers = [logging.NullHandler()]
        root.setLevel(logging.WARNING)
        logs.install()
        assert root.level == logging.WARNING
        assert logs.effective_level() == "WARNING"
    finally:
        logs.uninstall()
        root.handlers = handlers
        root.setLevel(level)


def test_install_twice_keeps_one_capture(capture):
    assert logs.install() is capture
    with pytest.raises(ValueError):
        logs.install("LOUD")


def test_a_wrong_format_is_still_captured():
    record = logging.LogRecord(
        "myapp", logging.WARNING, "f.py", 1, "%d items", ("many",), None
    )
    assert "many" in logs.LogCapture.data(record)["text"]


def test_uninstall_under_another_factory_disables_it():
    previous = logging.getLogRecordFactory()
    capture = logs.install()
    outer = lambda *a, **k: capture(*a, **k)  # noqa: E731
    logging.setLogRecordFactory(outer)
    logs.uninstall()
    assert capture.enabled is False
    logging.setLogRecordFactory(previous)


async def test_a_record_of_another_thread_is_published_in_the_loop_of_its_bus():
    from spade.events import EventBus

    bus = EventBus()
    loop = asyncio.get_running_loop()
    await asyncio.to_thread(logs.LogCapture._publish, bus, loop, {"text": "far"})
    await asyncio.sleep(0)  # it is published in the loop, not in the thread
    assert [e.data["text"] for e in log_events(bus)] == ["far"]


def test_the_text_of_an_exception_already_formatted():
    record = logging.LogRecord("myapp", logging.ERROR, "f.py", 1, "failed", (), None)
    record.exc_text = "Traceback: boom"
    assert logs.LogCapture.data(record)["exception"] == "Traceback: boom"


def test_uninstall_without_install_does_nothing():
    factory = logging.getLogRecordFactory()
    logs.uninstall()
    logs.uninstall()
    assert logging.getLogRecordFactory() is factory
