import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from spade.agent import Agent
from spade.container import Container
from spade.startup import StartupOptions


@pytest.mark.asyncio
async def test_spade_limits_connections_and_releases_before_setup(monkeypatch):
    """Spade limits connections and releases before setup."""
    container = Container()
    container.reset()
    monkeypatch.setattr("spade.agent.XMPPClient", MagicMock())
    active = peak = 0
    child_started = False

    class TestAgent(Agent):
        async def _async_connect(self, timeout=10):
            """async connect."""
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.005)
            active -= 1

        async def setup(self):
            """Start a child to verify that setup does not hold a connection slot."""
            nonlocal child_started
            if self.name == "parent":
                await TestAgent("child@localhost", "x").start()
                child_started = True

    await asyncio.gather(
        *(TestAgent(f"a{i}@localhost", "x").start() for i in range(150))
    )
    assert peak == 100
    container.reset()
    container.configure_startup(StartupOptions(max_concurrent_starts=1))
    await asyncio.wait_for(TestAgent("parent@localhost", "x").start(), timeout=1)
    assert child_started
    container.reset()


@pytest.mark.asyncio
async def test_failed_or_cancelled_start_cleans_client(monkeypatch):
    """Failed or cancelled start cleans client."""
    Container().reset()
    fake = MagicMock()
    monkeypatch.setattr("spade.agent.XMPPClient", lambda *args: fake)
    for error in (OSError("lost"), asyncio.CancelledError()):
        agent = Agent("a@localhost", "x")
        monkeypatch.setattr(agent, "_async_connect", AsyncMock(side_effect=error))
        stop = AsyncMock()
        monkeypatch.setattr(agent, "stop", stop)
        with pytest.raises(type(error)):
            await agent.start()
        stop.assert_awaited_once()
    assert fake.abort.call_count == 2
    assert fake.cancel_connection_attempt.call_count == 2
    Container().reset()


@pytest.mark.asyncio
async def test_errors_while_cleaning_a_failed_start_are_logged(monkeypatch, caplog):
    """The error of the start is raised, not those of cleaning after it."""
    Container().reset()
    fake = MagicMock()
    fake.abort.side_effect = RuntimeError("abort")
    monkeypatch.setattr("spade.agent.XMPPClient", lambda *args: fake)
    agent = Agent("a@localhost", "x")
    monkeypatch.setattr(agent, "_async_connect", AsyncMock(side_effect=OSError("lost")))
    monkeypatch.setattr(agent, "stop", AsyncMock(side_effect=RuntimeError("stop")))
    with pytest.raises(OSError, match="lost"):
        await agent.start()
    assert "Error aborting startup for a@localhost" in caplog.text
    assert "Error cleaning up startup for a@localhost" in caplog.text
    Container().reset()


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [OSError("lost"), asyncio.CancelledError()])
async def test_failed_connection_releases_real_client_tasks(monkeypatch, error):
    """Failed connection releases real client tasks."""
    container = Container()
    container.reset()
    agent = Agent("cleanup@localhost", "test")

    async def fail_connect(timeout):
        """Fail after creating the client background task."""
        agent.client._run_out_filters = asyncio.create_task(asyncio.sleep(60))
        raise error

    monkeypatch.setattr(agent, "_async_connect", fail_connect)
    with pytest.raises(type(error)):
        await agent.start()
    assert agent.client._run_out_filters.done()
    assert not container.has_agent(str(agent.jid))
    assert not agent.is_alive()
    container.reset()


def test_options_precedence_and_validation(monkeypatch):
    """Explicit settings override the environment, including invalid env values."""
    monkeypatch.setenv("SPADE_STARTUP_CONCURRENCY", "7")
    monkeypatch.setenv("SPADE_FD_LIMIT_TARGET", "32768")
    options = StartupOptions()
    assert options.max_concurrent_starts == 7
    assert options.fd_limit_target == 32768
    monkeypatch.setenv("SPADE_STARTUP_CONCURRENCY", "invalid")
    assert StartupOptions(max_concurrent_starts=3).max_concurrent_starts == 3
    assert options.max_concurrent_starts == 7
    with pytest.raises(ValueError):
        StartupOptions()
    for value in (0, -1, 1.5, True):
        with pytest.raises(ValueError):
            StartupOptions(max_concurrent_starts=value)
    with pytest.raises(ValueError):
        StartupOptions(max_concurrent_starts=1, fd_limit_target=-1)


@pytest.mark.asyncio
async def test_waiting_cancellation_and_timeout_scope(monkeypatch):
    """Waiting opens no client and does not consume the connection deadline."""
    container = Container()
    container.reset()
    adjust = MagicMock()
    monkeypatch.setattr("spade.container.ensure_file_descriptor_limit", adjust)
    container.configure_startup(
        StartupOptions(max_concurrent_starts=1, fd_limit_target=0)
    )
    client_factory = MagicMock()
    monkeypatch.setattr("spade.agent.XMPPClient", client_factory)
    connected = AsyncMock()
    monkeypatch.setattr(Agent, "_async_connect", connected)
    async with container.connection_slots:
        cancelled = Agent("cancelled@localhost", "test")
        waiting = Agent("waiting@localhost", "test")
        first = asyncio.create_task(cancelled.start(timeout=0.01))
        second = asyncio.create_task(waiting.start(timeout=0.01))
        await asyncio.sleep(0.03)
        client_factory.assert_not_called()
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
        assert not container.has_agent(str(cancelled.jid))
    await second
    connected.assert_awaited_once_with(timeout=0.01)
    adjust.assert_called_once_with(0)
    with pytest.raises(RuntimeError, match="before starting"):
        container.configure_startup(StartupOptions())
    container.reset()


@pytest.mark.asyncio
async def test_cleanup_error_preserves_startup_error(monkeypatch):
    """Cleanup failures cannot hide the original connection failure."""
    Container().reset()
    agent = Agent("fail@localhost", "test")
    monkeypatch.setattr("spade.agent.XMPPClient", MagicMock())
    monkeypatch.setattr(
        agent, "_async_connect", AsyncMock(side_effect=OSError("original"))
    )
    monkeypatch.setattr(agent, "stop", AsyncMock(side_effect=RuntimeError("cleanup")))
    with pytest.raises(OSError, match="original"):
        await agent.start()
    Container().reset()
