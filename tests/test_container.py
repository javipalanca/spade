import asyncio
import sys

import pytest
from unittest.mock import AsyncMock, MagicMock, Mock, call

from slixmpp import JID

from spade.behaviour import OneShotBehaviour, CyclicBehaviour
from spade.container import Container
from spade.message import Message
from .factories import MockedAgentFactory


async def test_use_container():
    container = Container()
    container.reset()

    agent = MockedAgentFactory()

    assert agent.container == Container()

    assert container.has_agent(str(agent.jid))
    assert container.get_agent(str(agent.jid)) == agent

    await agent.stop()


async def test_send_message_with_container():
    class FakeReceiverAgent:
        def __init__(self):
            self.jid = "fake_receiver_agent@server"

        def set_container(self, c):
            pass

        def set_loop(self, loop):
            pass

        def stop(self):
            pass

        def is_alive(self):
            return False

    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            message = Message(to="fake_receiver_agent@server")
            await self.send(message)
            self.kill()

    container = Container()
    container.reset()
    fake_receiver_agent = FakeReceiverAgent()
    container.register(fake_receiver_agent)

    fake_receiver_agent.dispatch = MagicMock()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    agent.client.send = Mock()
    behaviour = SendBehaviour()
    agent.add_behaviour(behaviour)

    await behaviour.join()

    assert agent.client.send.call_count == 0

    assert fake_receiver_agent.dispatch.call_count == 1
    assert (
        str(fake_receiver_agent.dispatch.call_args[0][0].to)
        == "fake_receiver_agent@server"
    )

    await agent.stop()


async def test_send_message_to_outer_with_container():
    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            message = Message(to="to@outerhost")
            await self.send(message)
            self.kill()

    container = Container()
    container.reset()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    behaviour = SendBehaviour()
    behaviour._xmpp_send = AsyncMock()
    agent.add_behaviour(behaviour)

    await behaviour.join()

    assert container.has_agent(str(agent.jid))
    assert not container.has_agent("to@outerhost")

    assert behaviour._xmpp_send.await_count == 1

    args, kwargs = behaviour._xmpp_send.await_args
    msg_arg = kwargs["msg"]
    assert msg_arg.to == JID("to@outerhost")

    await agent.stop()


def test_unregister():
    container = Container()

    agent = MockedAgentFactory()
    agent2 = MockedAgentFactory(jid="agent2@server")

    assert container.has_agent(str(agent.jid))
    assert container.has_agent(str(agent2.jid))

    container.unregister(agent.jid)

    assert not container.has_agent(str(agent.jid))
    assert container.has_agent(str(agent2.jid))


async def test_cancel_tasks():
    agent = MockedAgentFactory()

    class Behav(CyclicBehaviour):
        async def run(self):
            await asyncio.sleep(100)
            self.has_finished = True

    behav = Behav()
    behav.has_finished = False
    agent.add_behaviour(behaviour=behav)
    await agent.start()

    assert not behav.has_finished

    await agent.stop()

    assert not behav.has_finished


async def test_receiver_gets_a_copy_of_the_message():
    sender = MockedAgentFactory(jid="copy_sender@localhost")
    receiver = MockedAgentFactory(jid="copy_receiver@localhost")
    received = []

    class Receive(OneShotBehaviour):
        async def run(self):
            received.append(await self.receive(timeout=5))

    class Send(OneShotBehaviour):
        async def run(self):
            await self.send(self.msg)

    receive = Receive()
    receiver.add_behaviour(receive)
    await receiver.start(auto_register=False)
    await sender.start(auto_register=False)

    send = Send()
    send.msg = Message(
        to="copy_receiver@localhost", body="hi", thread="t", metadata={"k": "v"}
    )
    sender.add_behaviour(send)
    await receive.join()

    msg = received[0]
    assert msg is not send.msg
    assert msg == send.msg and msg.thread == "t"
    assert send.msg.sent and not msg.sent
    msg.set_metadata("k", "changed")  # the receiver does not change the sender's
    assert send.msg.get_metadata("k") == "v"
    # the receiver lists it among its received messages (it was marked as sent)
    assert [m for _, m, _ in receiver.traces.received()] == [msg]

    await sender.stop()
    await receiver.stop()


def test_copy_keeps_the_attributes_of_subclasses():
    class MyMessage(Message):
        pass

    msg = MyMessage(to="a@b", body="x")
    msg.extra = 42
    copy = msg._copy()
    assert type(copy) is MyMessage and copy.extra == 42 and copy is not msg


def test_run_raises_the_exception_of_main_after_stopping(tmp_path):
    """spade.run() used to log one line and end with exit code 0."""
    import subprocess
    import sys
    import textwrap

    script = tmp_path / "main.py"
    script.write_text(
        textwrap.dedent(
            """
            import spade
            from spade.agent import Agent

            class Stopping(Agent):
                async def stop(self, timeout=5.0):
                    print("agent stopped")
                    await super().stop(timeout)

            async def main():
                Stopping("run_error@localhost", "x")
                raise ValueError("boom in main")

            spade.run(main())
            print("not reached")
            """
        )
    )
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 1
    assert "agent stopped" in result.stdout and "not reached" not in result.stdout
    assert "ValueError: boom in main" in result.stderr
    assert result.stderr.count("Traceback") == 1


def test_container_is_a_singleton():
    assert Container() is Container()


async def test_reset_keeps_the_running_loop():
    container = Container()
    container.reset()
    assert container.loop is asyncio.get_running_loop()
    assert Container().loop is container.loop


def _run_script(tmp_path, code):
    import subprocess
    import sys
    import textwrap

    script = tmp_path / "main.py"
    script.write_text(textwrap.dedent(code))
    return subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )


def test_run_does_not_use_the_deprecated_loop_policies(tmp_path):
    # asyncio.set_event_loop_policy() is deprecated in Python 3.14
    result = _run_script(
        tmp_path,
        """
        import asyncio
        import warnings
        warnings.filterwarnings(
            "error", message=".*event_loop_policy", category=DeprecationWarning
        )

        def fail(policy):
            raise AssertionError("set_event_loop_policy() called")

        asyncio.set_event_loop_policy = fail  # in any Python version
        import spade

        async def main():
            print("main run")

        spade.run(main())
        """,
    )
    assert result.returncode == 0, result.stderr
    assert "main run" in result.stdout


def test_run_uses_uvloop_if_available(tmp_path):
    import sys

    if sys.platform == "win32":
        pytest.skip("uvloop is not available on Windows")
    try:
        import uvloop  # noqa: F401
    except ImportError:  # e.g. uvloop < 0.22 in Python 3.14
        pytest.skip("uvloop cannot be imported")
    result = _run_script(
        tmp_path,
        """
        import asyncio
        import spade

        async def main():
            print(type(asyncio.get_running_loop()).__module__)

        spade.run(main())
        # the global event loop policy is not changed
        print(type(asyncio.new_event_loop()).__module__)
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["uvloop", "asyncio.unix_events"]


def test_get_or_create_eventloop_reuses_the_previous_loop_if_open():
    from spade.container import get_or_create_eventloop

    previous = asyncio.new_event_loop()
    try:
        assert get_or_create_eventloop(previous) is previous
    finally:
        previous.close()
    loop = get_or_create_eventloop(previous)
    try:
        assert loop is not previous and not loop.is_closed()
    finally:
        asyncio.set_event_loop(None)
        loop.close()


def test_run_without_uvloop_uses_the_asyncio_loop(tmp_path):
    result = _run_script(
        tmp_path,
        """
        import asyncio
        import sys
        # import uvloop / winloop raise ImportError
        sys.modules["uvloop"] = sys.modules["winloop"] = None
        import spade

        async def main():
            print(type(asyncio.get_running_loop()).__module__)

        spade.run(main())
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split()[0].startswith("asyncio")


def test_run_cancels_the_pending_tasks(tmp_path):
    result = _run_script(
        tmp_path,
        """
        import asyncio
        import spade

        async def forever():
            try:
                await asyncio.sleep(1000)
            except asyncio.CancelledError:
                print("task cancelled")
                raise

        async def main():
            asyncio.get_running_loop().create_task(forever())
            await asyncio.sleep(0)

        spade.run(main())
        print("loop closed")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["task", "cancelled", "loop", "closed"]


def test_run_stops_spade_on_keyboard_interrupt(tmp_path):
    result = _run_script(
        tmp_path,
        """
        import spade

        async def main():
            raise KeyboardInterrupt

        spade.run(main())
        print("stopped")
        """,
    )
    assert result.returncode == 0, result.stderr
    assert "Stopping SPADE" in result.stderr
    assert "stopped" in result.stdout


async def test_start_agents_accepts_a_single_agent():
    import spade

    agent = MockedAgentFactory()
    await spade.start_agents(agent)
    assert agent.is_alive()
    await agent.stop()


def _free_port():
    """A free port below the ephemeral range, which outgoing connections use."""
    import random
    import socket

    while True:
        port = random.randint(20000, 32000)
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
            except OSError:
                continue
            return port


def test_run_with_the_embedded_server_in_other_ports(tmp_path):
    """The embedded server and the agents in ports that are not the default ones."""
    for _ in range(3):  # again if another process takes a port in the meantime
        client_port, server_port = _free_port(), _free_port()
        result = _embedded_server_script(tmp_path, client_port, server_port)
        if "already in use" not in result.stderr:
            break
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["received:", "hello", "done"]


def _embedded_server_script(tmp_path, client_port, server_port):
    return _run_script(
        tmp_path,
        f"""
        import spade
        from spade.agent import Agent
        from spade.behaviour import OneShotBehaviour
        from spade.message import Message

        class Receiver(Agent):
            class Recv(OneShotBehaviour):
                async def run(self):
                    msg = await self.receive(timeout=10)
                    print("received:", msg.body if msg else None)
                    await self.agent.stop()

            async def setup(self):
                self.add_behaviour(self.Recv())

        async def main():
            receiver = Receiver("receiver@localhost", "x", port={client_port})
            sender = Agent("sender@localhost", "x", port={client_port})
            await receiver.start()
            await sender.start()
            await sender.send(Message(to="receiver@localhost", body="hello"))
            await spade.wait_until_finished(receiver)

        # PyJabber runs processes: in Python 3.14 they import this module again
        if __name__ == "__main__":
            spade.run(
                main(),
                embedded_xmpp_server=True,
                xmpp_server_options={{
                    "client_port": {client_port}, "server_port": {server_port}
                }},
            )
            print("done")
        """,
    )


@pytest.mark.skipif(sys.platform == "win32", reason="Ctrl+C of a terminal")
@pytest.mark.parametrize("start_method", ["fork", "spawn"])
def test_ctrl_c_with_the_embedded_server_stops_spade_quietly(tmp_path, start_method):
    """
    Ctrl+C (SIGINT to every process of the terminal) stops the agents: PyJabber does
    not turn it into SystemExit(1) and its processes do not print tracebacks.
    """
    import os
    import signal
    import subprocess
    import textwrap
    import time

    if start_method == "fork" and sys.platform == "darwin":
        pytest.skip("fork is not safe on macOS")
    client_port, server_port = _free_port(), _free_port()
    script = tmp_path / "main.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import multiprocessing

            import spade
            from spade.agent import Agent

            async def main():
                agents = [Agent(f"{{n}}@localhost", "x", port={client_port}) for n in "ab"]
                for agent in agents:
                    await agent.start()  # SASL runs in the processes of the server
                print("ready", flush=True)
                await spade.wait_until_finished(agents)

            if __name__ == "__main__":
                multiprocessing.set_start_method("{start_method}", force=True)
                spade.run(
                    main(),
                    embedded_xmpp_server=True,
                    xmpp_server_options={{
                        "client_port": {client_port}, "server_port": {server_port}
                    }},
                )
                print("stopped", flush=True)
            """
        )
    )
    process = subprocess.Popen(
        [sys.executable, str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,  # its own process group, as in a terminal
    )
    try:
        assert process.stdout.readline().strip() == "ready", process.stderr.read()
        time.sleep(0.5)
        os.killpg(process.pid, signal.SIGINT)
        stdout, stderr = process.communicate(timeout=30)
    finally:
        if process.poll() is None:  # pragma: no cover (only if it hangs)
            os.killpg(process.pid, signal.SIGKILL)
            process.wait()
    assert process.returncode == 0, stderr
    assert stdout.split() == ["stopped"]
    assert "Traceback" not in stderr
    assert "Keyboard interrupt received" in stderr


def test_run_with_the_embedded_server_in_a_port_in_use():
    import errno
    import socket

    from spade.container import run_container

    async def main():
        pass  # pragma: no cover (not run)

    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        port = busy.getsockname()[1]
        with pytest.raises(OSError, match=f"The port {port} .* already in use") as e:
            run_container(
                main(),
                embedded_xmpp_server=True,
                xmpp_server_options={"client_port": port},
            )
    assert e.value.errno == errno.EADDRINUSE


def test_xmpp_server_options_need_the_embedded_server():
    from spade.container import run_container

    async def main():
        pass  # pragma: no cover (not run)

    with pytest.raises(ValueError, match="embedded_xmpp_server=True"):
        run_container(main(), xmpp_server_options={"client_port": 6222})


def test_run_when_the_embedded_server_cannot_listen(tmp_path):
    """The port is taken after the check: PyJabber raises SystemExit."""
    result = _run_script(
        tmp_path,
        """
        import socket
        import spade
        import spade.container

        spade.container.check_port_in_use = lambda port, host: False
        busy = socket.socket()
        busy.bind(("127.0.0.1", 0))
        busy.listen()

        async def main():
            print("main run")

        try:
            spade.run(
                main(),
                embedded_xmpp_server=True,
                xmpp_server_options={"client_port": busy.getsockname()[1]},
            )
        except RuntimeError as e:
            print("error:", e)
        """,
    )
    assert result.returncode == 0, result.stderr
    assert "main run" not in result.stdout
    assert "error: The embedded XMPP server could not start" in result.stdout
    assert "never retrieved" not in result.stderr
    assert "never awaited" not in result.stderr


def test_run_configures_startup_for_precreated_agents(tmp_path):
    """Explicit run options apply even when agents already created the container."""
    result = _run_script(
        tmp_path,
        """
        import spade
        from unittest.mock import patch

        agent = spade.agent.Agent("precreated@localhost", "test")

        async def main():
            with patch("spade.container.ensure_file_descriptor_limit") as adjust:
                slots = agent.container.connection_slots
                assert slots._value == 3
                adjust.assert_called_once_with(0)

        spade.run(main(), startup_options=spade.StartupOptions(
            max_concurrent_starts=3, fd_limit_target=0,
        ))
        """,
    )
    assert result.returncode == 0, result.stderr


async def test_listener_notified_once_per_start_and_stop():
    container = Container()
    container.reset()
    listener = Mock()
    container.add_listener(listener)
    try:
        agent = MockedAgentFactory()
        for _ in range(2):
            await agent.start(auto_register=False)
            await agent.stop()
        assert listener.call_args_list == [call(agent, True), call(agent, False)] * 2
    finally:
        container.remove_listener(listener)


def test_listener_notified_when_another_agent_reuses_the_jid():
    container = Container()
    container.reset()
    first = MockedAgentFactory()
    listener = Mock()
    container.add_listener(listener)
    try:
        replacement = MockedAgentFactory(jid=str(first.jid))
        listener.assert_called_once_with(replacement, True)
    finally:
        container.remove_listener(listener)
        container.unregister(first.jid)


def test_listeners_of_the_agents_of_the_container():
    container = Container()
    container.reset()
    seen = []

    def listener(agent, registered):
        seen.append((str(agent.jid), registered))

    def broken(agent, registered):
        raise RuntimeError("a listener must not break the container")

    container.add_listener(listener)
    container.add_listener(listener)  # once
    container.add_listener(broken)
    try:
        agent = MockedAgentFactory(jid="listened@server")
        assert agent in container.agents
        container.unregister(agent.jid)
        container.unregister(agent.jid)  # not registered: no notice
        assert seen == [("listened@server", True), ("listened@server", False)]
    finally:
        container.remove_listener(listener)
        container.remove_listener(broken)
        container.remove_listener(broken)


def test_web_options_of_run():
    from spade.container import _web_options

    assert _web_options(None) is None
    assert _web_options(False) is None
    assert _web_options(True) == {}
    assert _web_options(9000) == {"port": 9000}
    assert _web_options({"port": 1, "token": True}) == {"port": 1, "token": True}
    with pytest.raises(TypeError):
        _web_options("9000")


def test_run_with_the_system_view(tmp_path):
    """spade.run(main(), web=port) serves the view of the process while main runs."""
    import socket
    import subprocess
    import textwrap

    with socket.socket() as s:
        s.bind(("localhost", 0))
        port = s.getsockname()[1]
    script = tmp_path / "main.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import aiohttp
            import spade
            from spade.agent import Agent

            async def main():
                Agent("viewed@localhost", "x")  # registered, not started
                async with aiohttp.ClientSession() as session:
                    url = "http://localhost:{port}/api/system"
                    async with session.get(url) as response:
                        data = await response.json()
                print("agents", [a["jid"] for a in data["agents"]])
                print("server", data["server"])

            spade.run(main(), web={{"port": {port}}})
            print("after")
            """
        )
    )
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert "agents ['viewed@localhost']" in result.stdout
    assert "server None" in result.stdout
    assert result.stdout.strip().endswith("after")


def test_run_with_the_embedded_server_and_the_system_view(tmp_path):
    """The view of the process shows the embedded XMPP server and its clients."""
    import socket
    import subprocess
    import textwrap

    ports = []
    for _ in range(3):
        with socket.socket() as s:
            s.bind(("localhost", 0))
            ports.append(s.getsockname()[1])
    web_port, client_port, server_port = ports
    script = tmp_path / "main.py"
    script.write_text(
        textwrap.dedent(
            f"""
            import aiohttp
            import spade

            async def main():
                async with aiohttp.ClientSession() as session:
                    url = "http://localhost:{web_port}/api/system"
                    async with session.get(url) as response:
                        data = await response.json()
                print("server", data["server"]["client_port"])

            if __name__ == "__main__":
                spade.run(
                    main(),
                    embedded_xmpp_server=True,
                    xmpp_server_options={{
                        "client_port": {client_port}, "server_port": {server_port}
                    }},
                    web={web_port},
                )
            """
        )
    )
    result = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=60
    )
    assert result.returncode == 0, result.stderr
    assert f"server {client_port}" in result.stdout


@pytest.mark.parametrize("config", [None, "no pool"])
def test_a_server_without_processes_needs_no_quiet_pool(monkeypatch, config):
    from types import SimpleNamespace

    from spade import container

    app_config = None if config is None else SimpleNamespace(process_pool_exe=None)
    monkeypatch.setattr(container.pyjabber_config, "app_config", app_config)
    assert container._quiet_server_processes() is None
