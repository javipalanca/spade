import asyncio
import io
from unittest.mock import patch
from uuid import uuid4

import pytest

import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.message import Message
from spade.presence import Contact
from spade.template import Template


async def test_connection():
    jid = f"{str(uuid4())}@localhost"

    class DummyAgent(Agent):
        def __init__(self, jid, password):
            super().__init__(jid, password)
            self.res = ""

        class DummyBehav(OneShotBehaviour):
            async def run(self):
                self.agent.res += f"Hello World! I'm agent {jid}"
                await self.agent.stop()

        async def setup(self):
            self.add_behaviour(self.DummyBehav())

    dummy = DummyAgent(jid, "1234")

    await dummy.start()
    await spade.wait_until_finished([dummy])

    assert dummy.res == f"Hello World! I'm agent {jid}"


async def test_msg_via_container():
    jid = f"{str(uuid4())}@localhost"

    msg = Message(to=f"{jid}/1")
    msg.set_metadata("performative", "inform")
    msg.body = f"Hello World {jid}/1"

    class SenderAgent(Agent):
        class InformBehav(OneShotBehaviour):
            async def run(self):
                await self.send(msg)
                self.kill(exit_code=0)

            async def on_end(self):
                await self.agent.stop()

        async def setup(self):
            b = self.InformBehav()
            self.add_behaviour(b)

    class ReceiverAgent(Agent):
        def __init__(self, jid, password):
            super().__init__(jid, password)
            self.res = ""

        class RecvBehav(OneShotBehaviour):
            async def run(self):
                msg_res = await self.receive(timeout=5)
                if msg_res:
                    self.agent.res = msg_res.body

                self.kill(exit_code=0)

            async def on_end(self):
                await self.agent.stop()

        async def setup(self):
            b = self.RecvBehav()
            template = Template()
            template.set_metadata("performative", "inform")
            self.add_behaviour(b, template)

    receiver = ReceiverAgent(f"{jid}/1", "1234")
    sender = SenderAgent(f"{jid}/2", "1234")

    await receiver.start()
    await sender.start()
    await spade.wait_until_finished(receiver)
    await sender.stop()

    assert receiver.res == msg.body


async def test_msg_via_xmpp():
    jid = f"{str(uuid4())}@localhost"
    jid2 = f"{str(uuid4())}@localhost"

    msg = Message(to=f"{jid}")
    msg.set_metadata("performative", "inform")
    msg.body = f"Hello World {jid}"

    class SenderAgent(Agent):
        class SendBehav(OneShotBehaviour):
            async def run(self):
                await self.send(msg)

        async def setup(self):
            b = self.SendBehav()
            self.add_behaviour(b)

    class ReceiverAgent(Agent):
        def __init__(self, jid, password):
            super().__init__(jid, password)
            self.res = ""

        class RecvBehav(OneShotBehaviour):
            async def run(self):
                msg_res = await self.receive(timeout=10)
                if msg_res:
                    self.agent.res = msg.body
                await self.agent.stop()

        async def setup(self):
            b = self.RecvBehav()
            template = Template()
            template.set_metadata("performative", "inform")
            self.add_behaviour(b, template)

    receiver = ReceiverAgent(f"{jid}", "1234")
    sender = SenderAgent(f"{jid2}", "1234")

    with patch("spade.container.Container.send") as mock_send:

        async def send(*args):
            await args[1]._xmpp_send(msg=args[0])

        mock_send.side_effect = send

        await spade.start_agents([receiver])
        await spade.start_agents([sender])
        await spade.wait_until_finished(receiver)
        await sender.stop()

    assert receiver.res == msg.body


async def wait_for(condition, timeout=5.0):
    """Waits until condition() is true; returns its last value."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while not condition() and loop.time() < deadline:
        await asyncio.sleep(0.05)
    return condition()


def subscription(agent, jid):
    contact = agent.presence.get_contacts().get(jid)
    return contact and contact.subscription


async def test_presence_subscribe():
    """agent1 subscribes to agent2, which approves it and subscribes back."""
    jid = f"{str(uuid4())}@localhost"
    jid2 = f"{str(uuid4())}@localhost"

    class Agent1(Agent):
        async def setup(self):
            self.presence.on_subscribe = self.presence.approve_subscription
            self.add_behaviour(self.Subscribe())

        class Subscribe(OneShotBehaviour):
            async def run(self):
                self.presence.subscribe(self.agent.jid2)

    class Agent2(Agent):
        async def setup(self):
            def on_subscribe(peer_jid):
                self.presence.approve_subscription(peer_jid)
                self.presence.subscribe(peer_jid)

            self.presence.on_subscribe = on_subscribe

    agent2 = Agent2(jid2, "1234")
    agent1 = Agent1(jid, "1234")
    agent1.jid2 = jid2

    await agent2.start()
    await agent1.start()
    try:
        both = await wait_for(
            lambda: subscription(agent1, jid2) == subscription(agent2, jid) == "both"
        )
        contact2: Contact = agent1.presence.get_contact(jid2)
        contact1: Contact = agent2.presence.get_contact(jid)
    finally:
        await agent1.stop()
        await agent2.stop()

    assert both, (subscription(agent1, jid2), subscription(agent2, jid))
    assert contact2.jid == jid2
    assert contact1.jid == jid


async def test_send_file(tmp_path):
    """Upload (XEP-0363), send the url and download, with the server of spade run."""
    data = b"Testing! " * 1000

    class UploadBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.url = await self.upload_and_send_file(
                to=self.agent.jid_to_send,
                filename="test.txt",
                input_file=io.BytesIO(data),
            )

    class DownloadBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.msg = await self.receive(timeout=10)
            self.agent.path = await self.download_file(
                self.agent.msg.get_metadata("url"), str(tmp_path)
            )

    uploader = Agent(f"{uuid4()}@localhost", "1234")
    downloader = Agent(f"{uuid4()}@localhost", "1234")
    uploader.jid_to_send = str(downloader.jid)
    up_beh, down_beh = UploadBehaviour(), DownloadBehaviour()
    uploader.add_behaviour(up_beh)
    downloader.add_behaviour(down_beh)

    await downloader.start()
    await uploader.start()
    try:
        await asyncio.wait_for(asyncio.gather(up_beh.join(), down_beh.join()), 20)
    finally:
        await uploader.stop()
        await downloader.stop()

    assert uploader.url.startswith("http")
    assert downloader.msg.get_metadata("performative") == "0363"
    assert downloader.msg.get_metadata("url") == uploader.url
    assert downloader.path.name == "test.txt"
    assert downloader.path.read_bytes() == data


async def test_start_without_server_fails_after_the_timeout():
    import socket
    import time

    from spade.agent import ConnectionFailure, DisconnectedException

    with socket.socket() as s:  # a port where nobody listens
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    agent = Agent(f"{uuid4()}@localhost", "x", port=port)

    start = time.monotonic()
    with pytest.raises(ConnectionFailure, match="Is the server running") as error:
        await agent.start(timeout=1)

    assert time.monotonic() - start < 3  # it used to wait forever
    assert isinstance(error.value, DisconnectedException)  # old except clauses
    assert f"localhost:{port}" in str(error.value)
    assert not agent.is_alive()
    attempt = agent.client._current_connection_attempt
    assert attempt is None or attempt.done()  # slixmpp no longer retries


async def test_stop_ends_the_sending_loop_of_the_client():
    agent = Agent(f"{uuid4()}@localhost", "1234")
    await agent.start()
    sending_loop = agent.client._run_out_filters
    assert not sending_loop.done()

    await agent.stop()

    assert sending_loop.done()  # slixmpp left it running forever


async def test_barrier_between_processes():
    """Two agents with their own Barrier (as in two processes): they meet by presence."""
    first, second = (f"{uuid4()}@localhost" for _ in range(2))
    began = {}

    class Talker(Agent):
        async def setup(self):
            class Begin(OneShotBehaviour):
                async def run(inner):
                    began[str(self.jid.bare)] = asyncio.get_running_loop().time()

            self.add_behaviour(Begin())

    a = Talker(first, "1234")
    b = Talker(second, "1234")
    barrier_a = spade.Barrier("e2e", [first, second], timeout=20, retry=0.2)
    barrier_b = spade.Barrier("e2e", [first, second], timeout=20, retry=0.2)

    await a._start_at(barrier_a)
    await asyncio.sleep(0.5)
    assert a.waiting_at_barrier and not began

    await b._start_at(barrier_b)
    await asyncio.wait_for(
        asyncio.gather(barrier_a._started(), barrier_b._started()), 20
    )
    assert await wait_for(lambda: len(began) == 2)
    assert abs(began[first] - began[second]) < 1
    await a.stop()
    await b.stop()
