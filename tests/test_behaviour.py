import asyncio
import datetime
import io
import math
import time
from unittest.mock import AsyncMock, Mock, MagicMock

import pytest
import slixmpp.stanza

from slixmpp import JID

from spade.agent import Agent
from spade.behaviour import (
    Behaviour,
    OneShotBehaviour,
    CyclicBehaviour,
    PeriodicBehaviour,
    TimeoutBehaviour,
    FSMBehaviour,
    State,
    NotValidState,
    NotValidTransition,
    BehaviourNotFinishedException,
)
from slixmpp.plugins.xep_0363.http_upload import (
    FileTooBig,
    HTTPError,
    UploadServiceNotFound,
)

from spade.message import Message, SPADE_X_METADATA
from spade.template import Template
from .conftest import wait_for_behaviour_is_killed
from .factories import MockedAgentFactory, MockedSecondAgentFactory

STATE_ONE = "STATE_ONE"
STATE_TWO = "STATE_TWO"
STATE_THREE = "STATE_THREE"


class StateOne(State):
    async def run(self):
        self.agent.state = STATE_ONE
        self.set_next_state(STATE_TWO)
        self.kill()
        await self.agent.sync1_behaviour.wait()


class StateTwo(State):
    async def run(self):
        self.agent.state = STATE_TWO
        self.set_next_state(STATE_THREE)
        self.kill()
        await self.agent.sync2_behaviour.wait()


class StateThree(State):
    async def run(self):
        self.agent.state = STATE_THREE
        self.kill()


@pytest.fixture
def fsm():
    fsm_ = FSMBehaviour()
    state_one = StateOne()
    state_two = StateTwo()
    state_three = StateThree()
    fsm_.add_state(STATE_ONE, state_one, initial=True)
    fsm_.add_state(STATE_TWO, state_two)
    fsm_.add_state(STATE_THREE, state_three)
    fsm_.add_transition(STATE_ONE, STATE_TWO)
    fsm_.add_transition(STATE_TWO, STATE_THREE)

    return fsm_


async def test_on_start_on_end():
    class TestOneShotBehaviour(OneShotBehaviour):
        async def on_start(self):
            self.agent.on_start_flag = True

        async def run(self):
            pass

        async def on_end(self):
            self.agent.on_end_flag = True
            self.kill()

    agent = MockedAgentFactory()
    agent.on_start_flag = False
    agent.on_end_flag = False
    behaviour = TestOneShotBehaviour()
    agent.add_behaviour(behaviour)

    assert agent.on_start_flag is False
    assert agent.on_end_flag is False

    await agent.start(auto_register=False)

    await behaviour.join()

    assert agent.on_start_flag is True
    assert agent.on_end_flag is True
    await agent.stop()


async def test_on_start_exception():
    class TestOneShotBehaviour(OneShotBehaviour):
        async def on_start(self):
            1 / 0
            self.agent.flag = True

        async def run(self):
            pass

    agent = MockedAgentFactory()
    agent.flag = False
    behaviour = TestOneShotBehaviour()
    agent.add_behaviour(behaviour)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert isinstance(behaviour.exit_code, ZeroDivisionError)
    assert not agent.flag
    await agent.stop()


async def test_on_run_exception():
    class TestOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            1 / 0
            self.agent.flag = True

    agent = MockedAgentFactory()
    agent.flag = False
    behaviour = TestOneShotBehaviour()
    agent.add_behaviour(behaviour)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert isinstance(behaviour.exit_code, ZeroDivisionError)
    assert not agent.flag
    await agent.stop()


async def test_on_end_exception():
    class TestOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            pass

        async def on_end(self):
            1 / 0
            self.agent.flag = True

    agent = MockedAgentFactory()
    agent.flag = False
    behaviour = TestOneShotBehaviour()
    agent.add_behaviour(behaviour)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert isinstance(behaviour.exit_code, ZeroDivisionError)
    assert not agent.flag
    await agent.stop()


async def test_add_behaviour():
    class EmptyOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            self.kill()

    agent = MockedAgentFactory()
    behaviour = EmptyOneShotBehaviour()
    agent.add_behaviour(behaviour)

    assert agent.has_behaviour(behaviour)

    await agent.start(auto_register=False)

    assert behaviour.agent == agent
    assert behaviour.template is None
    assert behaviour.presence == agent.presence
    assert behaviour.web == agent.web
    assert behaviour.queue.empty()

    await behaviour.join()

    assert behaviour.is_done()
    await agent.stop()


def test_remove_behaviour():
    class EmptyBehaviour(CyclicBehaviour):
        async def run(self):
            pass

    agent = MockedAgentFactory()
    behaviour = EmptyBehaviour()
    agent.add_behaviour(behaviour)
    assert agent.has_behaviour(behaviour)

    agent.remove_behaviour(behaviour)

    assert not agent.has_behaviour(behaviour)


def test_remove_behaviour_not_added():
    class EmptyBehaviour(CyclicBehaviour):
        async def run(self):
            pass

    agent = MockedAgentFactory()
    behaviour = EmptyBehaviour()

    with pytest.raises(ValueError):
        agent.remove_behaviour(behaviour)


class CountingBehaviour(CyclicBehaviour):
    def __init__(self, period=0.01):
        super().__init__()
        self.period = period
        self.runs = 0
        self.ends = 0

    async def run(self):
        self.runs += 1
        await asyncio.sleep(self.period)

    async def on_end(self):
        self.ends += 1


async def test_remove_running_behaviour_ends_cleanly():
    agent = MockedAgentFactory()
    await agent.start()
    behaviour = CountingBehaviour()
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    task = behaviour._task

    agent.remove_behaviour(behaviour)
    await task  # used to fail with "ValueError: This behaviour is not registered"

    assert not agent.has_behaviour(behaviour)
    assert not behaviour.is_running
    assert behaviour.ends == 1
    await agent.stop()


async def test_removed_behaviour_can_be_added_again():
    agent = MockedAgentFactory()
    await agent.start()
    behaviour = CountingBehaviour()
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    agent.remove_behaviour(behaviour)
    await behaviour._task
    runs = behaviour.runs

    agent.add_behaviour(behaviour)  # used to be born killed
    await asyncio.sleep(0.05)

    assert behaviour.runs > runs
    assert agent.has_behaviour(behaviour) and behaviour.is_running
    await agent.stop()
    await behaviour._task
    assert behaviour.ends == 2


async def test_behaviour_added_again_while_its_previous_run_ends():
    agent = MockedAgentFactory()
    await agent.start()
    behaviour = CountingBehaviour(period=0.1)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.02)  # the first run is inside run()
    old_task = behaviour._task

    agent.remove_behaviour(behaviour)
    agent.add_behaviour(behaviour)
    await old_task
    assert behaviour.ends == 1  # the previous run ended once...
    assert agent.has_behaviour(behaviour)  # ...without unregistering the new one

    await asyncio.sleep(0.15)
    assert behaviour.is_running and behaviour.runs >= 2
    await agent.stop()
    await behaviour._task
    assert behaviour.ends == 2 and not agent.has_behaviour(behaviour)


async def test_behaviour_killed_before_its_task_starts():
    agent = MockedAgentFactory()
    await agent.start()
    behaviour = CountingBehaviour()
    agent.add_behaviour(behaviour)
    behaviour.kill(exit_code=7)
    await behaviour._task

    assert behaviour.runs == 0
    assert behaviour.exit_code == 7
    assert not agent.has_behaviour(behaviour)
    await agent.stop()


async def test_wait_for_agent_start():
    class EmptyOneShotBehaviour(OneShotBehaviour):
        async def on_start(self):
            self.agent.started = True
            self.kill()

        async def run(self):
            pass

    agent = MockedAgentFactory()
    behaviour = EmptyOneShotBehaviour()
    agent.add_behaviour(behaviour)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert agent.started

    await agent.stop()


def test_behaviour_match():
    class TestBehaviour(OneShotBehaviour):
        async def run(self):
            pass

    template = Template()
    template.sender = "sender1@host"
    template.to = "recv1@host"
    template.body = "Hello World"
    template.thread = "thread-id"
    template.metadata = {"performative": "query"}

    behaviour = TestBehaviour()
    behaviour.set_template(template)

    msg = Message()
    msg.sender = "sender1@host"
    msg.to = "recv1@host"
    msg.body = "Hello World"
    msg.thread = "thread-id"
    msg.set_metadata("performative", "query")

    assert behaviour.match(msg)


def test_behaviour_match_without_template():
    class TestBehaviour(OneShotBehaviour):
        async def run(self):
            pass

    behaviour = TestBehaviour()

    msg = Message()
    msg.sender = "sender1@host"
    msg.to = "recv1@host"
    msg.body = "Hello World"
    msg.thread = "thread-id"
    msg.set_metadata("performative", "query")

    assert behaviour.match(msg)


async def test_send_message(message):
    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            await self.send(message)
            self.kill()

    agent = MockedAgentFactory(jid="sender@localhost")
    await agent.start(auto_register=False)

    agent2 = MockedAgentFactory(jid="to@localhost")
    await agent2.start(auto_register=False)

    agent2.dispatch = Mock()

    behaviour = SendBehaviour()
    agent.add_behaviour(behaviour)

    await behaviour.join()

    assert agent2.dispatch.assert_called
    msg_arg = agent2.dispatch.call_args[0][0]
    assert msg_arg.body == "message body"
    assert msg_arg.to == JID("to@localhost")
    assert msg_arg.thread == "thread-id"

    await agent.stop()
    await agent2.stop()


async def test_send_message_to_external_agent():
    message = Message(
        to="to@external.xmpp.com",
        sender="sender@localhost",
        body="message body",
        thread="thread-id",
        metadata={"metadata1": "value1", "metadata2": "value2"},
    )

    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            await self.send(message)
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    behaviour = SendBehaviour()
    behaviour._xmpp_send = AsyncMock()
    agent.add_behaviour(behaviour)

    await behaviour.join()

    assert behaviour._xmpp_send.await_count == 1
    msg_arg = behaviour._xmpp_send.await_args_list[0].kwargs["msg"]

    mock_client = MagicMock()
    mock_client.Message.return_value = slixmpp.stanza.Message()
    msg_arg = msg_arg.prepare(mock_client)
    assert msg_arg["body"] == "message body"
    assert msg_arg["to"] == JID("to@external.xmpp.com")
    thread_found = False
    for data in [pl for pl in msg_arg.get_payload() if pl.tag == "{jabber:x:data}x"]:
        if data.find("{jabber:x:data}title").text == SPADE_X_METADATA:
            for field in data.findall("{jabber:x:data}field"):
                if field.attrib["var"] == "_thread_node":
                    assert field.find("{jabber:x:data}value").text == "thread-id"
                    thread_found = True
    assert thread_found

    await agent.stop()


async def test_send_message_without_sender():
    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            msg = Message()
            await self.send(msg)
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    behaviour = SendBehaviour()
    behaviour._xmpp_send = AsyncMock()
    agent.add_behaviour(behaviour)

    await behaviour.join()

    msg_arg = behaviour._xmpp_send.call_args_list[0].kwargs["msg"]

    mock_client = MagicMock()
    mock_client.Message.return_value = slixmpp.stanza.Message()
    msg_arg = msg_arg.prepare(mock_client)
    assert msg_arg["from"] == JID("fake@jid")

    await agent.stop()


async def test_send_file(tmp_path):
    mock_input_file = io.BytesIO(b"Testing!")

    class UploadBehaviour(OneShotBehaviour):
        async def run(self):
            url = await self.upload_file(
                filename="test.txt", input_file=mock_input_file
            )
            await self.send_file(to=self.agent.jid_to_send, url=url)
            self.kill(exit_code=url)

    class DownloadBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(10)
            if msg:
                self.agent.url = msg.get_metadata("url")
            self.kill()

    uploader: Agent = MockedAgentFactory()
    up_beh = UploadBehaviour()
    up_beh.upload_file = AsyncMock(return_value="http://fake-url.net/fiile")
    uploader.add_behaviour(up_beh)
    uploader.jid_to_send = "fake2@jid"

    downloader: Agent = MockedSecondAgentFactory()
    down_beh = DownloadBehaviour()
    downloader.add_behaviour(down_beh)

    await asyncio.gather(*[uploader.start(), downloader.start()])
    assert uploader.is_alive() and downloader.is_alive()

    await asyncio.gather(*[up_beh.join(), down_beh.join()])

    assert downloader.url is not None
    assert up_beh.exit_code == downloader.url


async def test_send_file_unique_method(tmp_path):
    mock_input_file = io.BytesIO(b"Testing!")

    class UploadBehaviour(OneShotBehaviour):
        async def run(self):
            url = await self.upload_and_send_file(
                to=self.agent.jid_to_send,
                filename="test.txt",
                input_file=mock_input_file,
            )
            self.kill(exit_code=url)

    class DownloadBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(10)
            if msg:
                self.agent.url = msg.get_metadata("url")
            self.kill()

    uploader: Agent = MockedAgentFactory()
    up_beh = UploadBehaviour()
    up_beh.upload_file = AsyncMock(return_value="http://fake-url.net/fiile")
    uploader.add_behaviour(up_beh)
    uploader.jid_to_send = "fake2@jid"

    downloader: Agent = MockedSecondAgentFactory()
    down_beh = DownloadBehaviour()
    downloader.add_behaviour(down_beh)

    await asyncio.gather(*[uploader.start(), downloader.start()])
    assert uploader.is_alive() and downloader.is_alive()

    await asyncio.gather(*[up_beh.join(), down_beh.join()])

    assert downloader.url is not None
    assert up_beh.exit_code == downloader.url


async def test_send_file_template(tmp_path):
    mock_input_file = io.BytesIO(b"Testing!")

    class UploadBehaviour(OneShotBehaviour):
        async def run(self):
            url = await self.upload_and_send_file(
                to=self.agent.jid_to_send,
                filename="test.txt",
                input_file=mock_input_file,
            )
            self.kill(exit_code=url)

    class DownloadBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(10)
            if msg:
                self.agent.url = msg.get_metadata("url")
            self.kill()

    uploader: Agent = MockedAgentFactory()
    up_beh = UploadBehaviour()
    up_beh.upload_file = AsyncMock(return_value="http://fake-url.net/fiile")
    uploader.add_behaviour(up_beh)
    uploader.jid_to_send = "fake2@jid"

    downloader: Agent = MockedSecondAgentFactory()
    down_beh = DownloadBehaviour()

    down_template = Template()
    down_template.set_metadata("performative", "0363")

    downloader.add_behaviour(down_beh)

    await asyncio.gather(*[uploader.start(), downloader.start()])
    assert uploader.is_alive() and downloader.is_alive()

    await asyncio.gather(*[up_beh.join(), down_beh.join()])

    assert downloader.url is not None
    assert up_beh.exit_code == downloader.url


async def test_send_file_not_template(tmp_path):
    mock_input_file = io.BytesIO(b"Testing!")

    class UploadBehaviour(OneShotBehaviour):
        async def run(self):
            url = await self.upload_and_send_file(
                to=self.agent.jid_to_send,
                filename="test.txt",
                input_file=mock_input_file,
            )
            self.kill(exit_code=url)

    class DownloadBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(3)
            exit_code = "None"
            if msg:
                exit_code = msg.get_metadata("url")
            self.kill(exit_code=exit_code)

    uploader: Agent = MockedAgentFactory()
    up_beh = UploadBehaviour()
    up_beh.upload_file = AsyncMock(return_value="http://fake-url.net/fiile")
    uploader.add_behaviour(up_beh)
    uploader.jid_to_send = "fake2@jid"

    downloader: Agent = MockedSecondAgentFactory()
    down_beh = DownloadBehaviour()

    down_template = Template()
    down_template.set_metadata("performative", "not_0363")

    downloader.add_behaviour(down_beh, down_template)

    await asyncio.gather(*[uploader.start(), downloader.start()])
    assert uploader.is_alive() and downloader.is_alive()

    await asyncio.gather(*[up_beh.join(), down_beh.join()])

    assert down_beh.exit_code == "None"
    assert up_beh.exit_code == "http://fake-url.net/fiile"


async def test_receive():
    class RecvBehaviour(OneShotBehaviour):
        async def run(self):
            msg = Message(body="received body")
            await asyncio.wait_for(self.queue.put(msg), 5.0)
            self.agent.recv_msg = await self.receive()
            self.kill()

    agent = MockedAgentFactory()

    behaviour = RecvBehaviour()
    agent.add_behaviour(behaviour)
    assert behaviour.mailbox_size() == 0

    await agent.start(auto_register=False)

    assert agent.is_alive()

    await behaviour.join()

    assert agent.recv_msg.body == "received body"

    await agent.stop()


async def test_receive_with_timeout():
    class RecvBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.recv_msg = await self.receive(15.0)
            self.kill()

    agent = MockedAgentFactory()

    msg = Message(body="received body")
    template = Template(body="received body")
    behaviour = RecvBehaviour()
    agent.add_behaviour(behaviour, template)
    assert behaviour.mailbox_size() == 0

    await agent.start(auto_register=False)

    assert agent.is_alive()
    assert agent.has_behaviour(behaviour)

    mock_client = MagicMock()
    mock_client.Message.return_value = slixmpp.stanza.Message()
    agent._message_received(msg.prepare(mock_client))

    await behaviour.join()

    assert agent.recv_msg.body == "received body"
    assert agent.recv_msg == msg

    await agent.stop()


async def test_receive_with_timeout_error():
    class RecvBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.recv_msg = await self.receive(0.01)
            self.kill()

    agent = MockedAgentFactory()

    template = Template(body="received body")
    behaviour = RecvBehaviour()
    agent.add_behaviour(behaviour, template)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert behaviour.mailbox_size() == 0
    assert agent.recv_msg is None
    await agent.stop()


async def test_receive_with_empty_queue():
    class RecvBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.recv_msg = await self.receive()
            self.kill()

    agent = MockedAgentFactory()

    template = Template(body="received body")
    behaviour = RecvBehaviour()
    agent.add_behaviour(behaviour, template)

    await agent.start(auto_register=False)

    await behaviour.join()

    assert behaviour.mailbox_size() == 0
    assert agent.recv_msg is None
    await agent.stop()


async def test_set_get():
    class SendBehaviour(OneShotBehaviour):
        async def run(self):
            self.set("key", "value")
            assert self.get("key") == "value"
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    behaviour = SendBehaviour()
    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert agent.get("key") == "value"

    await agent.stop()


async def test_multiple_templates():
    class Template1Behaviour(OneShotBehaviour):
        async def run(self):
            self.agent.msg1 = await self.receive(timeout=2)

    class Template2Behaviour(OneShotBehaviour):
        async def run(self):
            self.agent.msg2 = await self.receive(timeout=2)

    class Template3Behaviour(OneShotBehaviour):
        async def run(self):
            self.agent.msg3 = await self.receive(timeout=2)
            self.kill()

    agent = MockedAgentFactory()

    template1 = Template()
    template1.set_metadata("performative", "template1")
    agent.add_behaviour(Template1Behaviour(), template1)

    template2 = Template()
    template2.set_metadata("performative", "template2")
    agent.add_behaviour(Template2Behaviour(), template2)

    template3 = Template()
    template3.set_metadata("performative", "template3")
    behaviour = Template3Behaviour()
    agent.add_behaviour(behaviour, template3)

    mock_client1 = MagicMock()
    mock_client1.Message.return_value = slixmpp.stanza.Message()

    mock_client2 = MagicMock()
    mock_client2.Message.return_value = slixmpp.stanza.Message()

    mock_client3 = MagicMock()
    mock_client3.Message.return_value = slixmpp.stanza.Message()

    msg1 = Message(metadata={"performative": "template1"}).prepare(mock_client1)
    msg2 = Message(metadata={"performative": "template2"}).prepare(mock_client2)
    msg3 = Message(metadata={"performative": "template3"}).prepare(mock_client3)

    await agent.start(auto_register=False)

    agent._message_received(msg1)
    agent._message_received(msg2)
    agent._message_received(msg3)

    await behaviour.join()

    assert agent.msg1.get_metadata("performative") == "template1"
    assert agent.msg2.get_metadata("performative") == "template2"
    assert agent.msg3.get_metadata("performative") == "template3"
    await agent.stop()


async def test_kill_behaviour():
    class TestCyclicBehaviour(CyclicBehaviour):
        async def run(self):
            self.kill()

    agent = MockedAgentFactory()
    behaviour = TestCyclicBehaviour()
    await agent.start(auto_register=False)

    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert behaviour.is_killed()
    assert behaviour.exit_code == 0

    await agent.stop()


async def test_exit_code_from_kill_behaviour():
    class TestCyclicBehaviour(CyclicBehaviour):
        async def run(self):
            self.kill(42)

    agent = MockedAgentFactory()
    behaviour = TestCyclicBehaviour()
    await agent.start(auto_register=False)

    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert behaviour.is_killed()
    assert behaviour.exit_code == 42

    await agent.stop()


async def test_set_exit_code_behaviour():
    class TestCyclicBehaviour(CyclicBehaviour):
        async def run(self):
            self.exit_code = 1024
            await agent.event.wait()
            self.kill()

    agent = MockedAgentFactory()
    behaviour = TestCyclicBehaviour()
    agent.event = asyncio.Event()
    await agent.start(auto_register=False)

    agent.add_behaviour(behaviour)

    with pytest.raises(BehaviourNotFinishedException):
        assert behaviour.exit_code

    agent.event.set()
    await behaviour.join()

    await agent.stop()

    assert behaviour.exit_code == 1024

    assert not agent.is_alive()


async def test_notfinishedexception_behaviour():
    class TestBehaviour(OneShotBehaviour):
        async def run(self):
            await self.agent.event.wait()

    agent = MockedAgentFactory()
    agent.event = asyncio.Event()
    behaviour = TestBehaviour()
    await agent.start(auto_register=False)

    agent.add_behaviour(behaviour)

    with pytest.raises(BehaviourNotFinishedException):
        assert behaviour.exit_code

    agent.event.set()

    assert behaviour.exit_code == 0

    await agent.stop()

    assert not agent.is_alive()


async def test_cyclic_behaviour():
    class TestCyclicBehaviour(CyclicBehaviour):
        async def run(self):
            self.agent.cycles += 1
            if self.agent.cycles > 2:
                self.kill()

    agent = MockedAgentFactory()
    agent.cycles = 0
    behaviour = TestCyclicBehaviour()
    await agent.start(auto_register=False)

    assert agent.cycles == 0

    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert agent.cycles == 3
    assert behaviour.is_killed()

    await agent.stop()


async def test_oneshot_behaviour():
    class TestOneShotBehaviour(OneShotBehaviour):
        async def run(self):
            self.agent.one_shot_behaviour_executed = True
            self.kill()

    agent = MockedAgentFactory()
    agent.one_shot_behaviour_executed = False
    behaviour = TestOneShotBehaviour()
    agent.add_behaviour(behaviour)

    assert agent.one_shot_behaviour_executed is False

    await agent.start(auto_register=False)

    await behaviour.join()

    assert agent.one_shot_behaviour_executed is True
    await agent.stop()


async def test_periodic_behaviour():
    class TestPeriodicBehaviour(PeriodicBehaviour):
        async def run(self):
            self.agent.periodic_behaviour_execution_counter += 1
            self.kill()

    agent = MockedAgentFactory()
    agent.periodic_behaviour_execution_counter = 0
    behaviour = TestPeriodicBehaviour(0.01)
    agent.add_behaviour(behaviour)

    assert agent.periodic_behaviour_execution_counter == 0

    await agent.start(auto_register=False)

    await behaviour.join()

    assert agent.periodic_behaviour_execution_counter == 1
    await agent.stop()


async def test_periodic_behaviour_period_zero():
    class TestPeriodicBehaviour(PeriodicBehaviour):
        async def run(self):
            self.agent.periodic_behaviour_execution_counter += 1
            self.kill()

    agent = MockedAgentFactory()
    agent.periodic_behaviour_execution_counter = 0
    behaviour = TestPeriodicBehaviour(0)
    agent.add_behaviour(behaviour)

    assert agent.periodic_behaviour_execution_counter == 0

    await agent.start(auto_register=False)

    await behaviour.join()

    assert agent.periodic_behaviour_execution_counter == 1
    await agent.stop()


def test_periodic_behaviour_negative_period():
    class TestPeriodicBehaviour(PeriodicBehaviour):
        async def run(self):
            pass

    with pytest.raises(ValueError):
        TestPeriodicBehaviour(-1)


def test_set_period():
    class TestPeriodicBehaviour(PeriodicBehaviour):
        async def run(self):
            pass

    behaviour = TestPeriodicBehaviour(1)
    assert behaviour.period == datetime.timedelta(seconds=1)

    behaviour.period = 2
    assert behaviour.period == datetime.timedelta(seconds=2)


async def test_periodic_start_at():
    class TestPeriodicBehaviour(PeriodicBehaviour):
        async def run(self):
            self.agent.delay = datetime.datetime.now()
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    start_at = datetime.datetime.now() + datetime.timedelta(seconds=0.01)
    behaviour = TestPeriodicBehaviour(period=0.01, start_at=start_at)

    assert behaviour._next_activation == start_at

    agent.add_behaviour(behaviour)

    await behaviour.join()

    assert agent.delay >= start_at

    await agent.stop()


async def test_timeout_behaviour():
    class TestTimeoutBehaviour(TimeoutBehaviour):
        async def run(self):
            self.agent.delay = datetime.datetime.now()
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    start_at = datetime.datetime.now() + datetime.timedelta(seconds=0.02)
    behaviour = TestTimeoutBehaviour(start_at=start_at)

    assert behaviour._timeout == start_at
    assert not behaviour._timeout_triggered

    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert agent.delay >= start_at
    assert behaviour._timeout_triggered
    assert behaviour.is_done()

    await agent.stop()


async def test_timeout_behaviour_zero():
    class TestTimeoutBehaviour(TimeoutBehaviour):
        async def run(self):
            self.agent.delay = datetime.datetime.now()
            self.kill()

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    start_at = datetime.datetime.now() + datetime.timedelta(seconds=0)
    behaviour = TestTimeoutBehaviour(start_at=start_at)

    assert behaviour._timeout == start_at

    assert not behaviour._timeout_triggered

    agent.add_behaviour(behaviour)
    await behaviour.join()

    assert agent.delay >= start_at
    assert behaviour._timeout_triggered
    assert behaviour.is_done()

    await agent.stop()


async def test_fsm_behaviour(fsm):
    agent = MockedAgentFactory()
    agent.sync1_behaviour = asyncio.Event()
    agent.sync2_behaviour = asyncio.Event()
    await agent.start(auto_register=False)

    agent.state = None

    assert len(fsm._transitions) == 2
    assert fsm.current_state == STATE_ONE

    agent.add_behaviour(fsm)
    assert fsm.current_state == STATE_ONE
    assert not fsm._states[STATE_ONE].is_done()
    await wait_for_behaviour_is_killed(fsm._states[STATE_ONE])
    assert agent.state == STATE_ONE
    agent.sync1_behaviour.set()
    await fsm._states[STATE_ONE].join()

    assert fsm.current_state == STATE_TWO
    assert not fsm._states[STATE_TWO].is_done()
    await wait_for_behaviour_is_killed(fsm._states[STATE_TWO])
    assert agent.state == STATE_TWO
    agent.sync2_behaviour.set()
    await fsm._states[STATE_TWO].join()

    assert fsm.current_state == STATE_THREE
    await wait_for_behaviour_is_killed(fsm._states[STATE_THREE])
    assert agent.state == STATE_THREE
    await fsm._states[STATE_THREE].join()

    await agent.stop()


def test_fsm_add_bad_state(fsm):
    with pytest.raises(AttributeError):
        fsm.add_state("BAD_STATE", object())


def test_fsm_is_valid_transition(fsm):
    fsm.is_valid_transition(STATE_ONE, STATE_TWO)


def test_fsm_not_valid_transition(fsm):
    with pytest.raises(NotValidTransition):
        fsm.is_valid_transition(STATE_ONE, STATE_THREE)


def test_fsm_not_valid_state(fsm):
    with pytest.raises(NotValidState):
        fsm.is_valid_transition(STATE_ONE, "BAD_STATE")

    with pytest.raises(NotValidState):
        fsm.is_valid_transition("BAD_STATE", STATE_TWO)


async def test_fsm_bad_state():
    class StateOne(State):
        async def run(self):
            self.set_next_state("BAD_STATE")
            self.kill()

    class StateTwo(State):
        async def run(self):
            pass

    class BadFSMBehaviour(FSMBehaviour):
        async def on_end(self):
            self.kill()

    fsm_ = BadFSMBehaviour()
    state_one = StateOne()
    state_two = StateTwo()
    fsm_.add_state(STATE_ONE, state_one, initial=True)
    fsm_.add_state(STATE_TWO, state_two)
    fsm_.add_transition(STATE_ONE, STATE_TWO)

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    assert fsm_.current_state == STATE_ONE

    agent.add_behaviour(fsm_)

    await state_one.join()
    assert fsm_.current_state == STATE_ONE

    await fsm_.join()
    assert fsm_.is_killed()

    await agent.stop()


async def test_fsm_without_initial_state():
    class StateOne(State):
        async def run(self):
            pass

    fsm_ = FSMBehaviour()
    fsm_.add_state(STATE_ONE, StateOne())  # no initial state

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    agent.add_behaviour(fsm_)

    await fsm_.join()
    assert fsm_.is_killed()
    assert isinstance(fsm_.exit_code, NotValidState)
    assert "no initial state" in str(fsm_.exit_code)

    await agent.stop()


async def test_fsm_bad_transition():
    class StateOne(State):
        async def run(self):
            self.set_next_state(STATE_THREE)
            self.kill()

    class StateTwo(State):
        async def run(self):
            pass

    class StateThree(State):
        async def run(self):
            pass

    class BadFSMBehaviour(FSMBehaviour):
        async def on_end(self):
            self.kill()

    fsm_ = BadFSMBehaviour()
    state_one = StateOne()
    state_two = StateTwo()
    state_three = StateThree()
    fsm_.add_state(STATE_ONE, state_one, initial=True)
    fsm_.add_state(STATE_TWO, state_two)
    fsm_.add_state(STATE_THREE, state_three)
    fsm_.add_transition(STATE_ONE, STATE_TWO)
    fsm_.add_transition(STATE_TWO, STATE_THREE)

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    assert fsm_.current_state == STATE_ONE

    agent.add_behaviour(fsm_)

    await state_one.join()
    assert fsm_.current_state == STATE_ONE

    await fsm_.join()
    assert fsm_.is_killed()

    await agent.stop()


def test_fsm_two_initials():
    class StateOne(State):
        async def run(self):
            self.set_next_state(STATE_THREE)
            self.kill()

    class StateTwo(State):
        async def run(self):
            pass

    class TestFSMBehaviour(FSMBehaviour):
        async def on_end(self):
            self.kill()

    fsm_ = TestFSMBehaviour()
    state_one = StateOne()
    state_two = StateTwo()
    fsm_.add_state(STATE_ONE, state_one, initial=True)
    fsm_.add_state(STATE_TWO, state_two, initial=True)

    assert fsm_.current_state == STATE_TWO


async def test_fsm_fail_on_start():
    class StateOne(State):
        async def on_start(self):
            raise Exception

        async def run(self):
            pass

    fsm_ = FSMBehaviour()
    state_one = StateOne()
    fsm_.add_state(STATE_ONE, state_one, initial=True)

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    agent.add_behaviour(fsm_)

    await fsm_.join()

    assert fsm_.is_killed()

    assert isinstance(fsm_.exit_code, Exception)

    await agent.stop()


async def test_fsm_fail_on_run():
    class StateOne(State):
        async def run(self):
            raise Exception

    fsm_ = FSMBehaviour()
    state_one = StateOne()
    fsm_.add_state(STATE_ONE, state_one, initial=True)

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    agent.add_behaviour(fsm_)

    await fsm_.join()

    assert fsm_.is_killed()

    assert isinstance(fsm_.exit_code, Exception)

    await agent.stop()


async def test_fsm_fail_on_end():
    class StateOne(State):
        async def run(self):
            pass

        async def on_end(self):
            raise Exception

    fsm_ = FSMBehaviour()
    state_one = StateOne()
    fsm_.add_state(STATE_ONE, state_one, initial=True)

    agent = MockedAgentFactory()
    await agent.start(auto_register=False)

    agent.add_behaviour(fsm_)

    await fsm_.join()

    assert fsm_.is_killed()

    assert isinstance(fsm_.exit_code, Exception)

    await agent.stop()


def test_to_graphviz(fsm):
    assert (
        fsm.to_graphviz()
        == "digraph finite_state_machine { rankdir=LR; node [fixedsize=true];STATE_ONE -> STATE_TWO;STATE_TWO -> STATE_THREE;}"
    )


async def test_join():
    class WaitBehav(OneShotBehaviour):
        async def run(self):
            for i in range(100):
                self.agent.i = i
                await asyncio.sleep(0)

    agent = MockedAgentFactory()
    agent.i = None
    behaviour = WaitBehav()

    agent.add_behaviour(behaviour)
    await agent.start(auto_register=False)

    await behaviour.join(timeout=None)

    assert behaviour.is_done()
    assert agent.i == 99

    await agent.stop()


async def test_join_with_timeout():
    class WaitBehav(OneShotBehaviour):
        async def run(self):
            await asyncio.sleep(100)

    agent = MockedAgentFactory()
    agent.i = None
    behaviour = WaitBehav()

    agent.add_behaviour(behaviour)
    await agent.start(auto_register=False)

    with pytest.raises(TimeoutError):
        await behaviour.join(timeout=0.01)

    assert not behaviour.is_done()

    # the behaviour sleeps 100 s: cancel it now instead of waiting for it 5 s
    await agent.stop(timeout=0)


async def test_join_with_long_timeout():
    class WaitBehav(OneShotBehaviour):
        async def run(self):
            await asyncio.sleep(0)

    agent = MockedAgentFactory()
    agent.i = None
    behaviour = WaitBehav()

    agent.add_behaviour(behaviour)
    await agent.start(auto_register=False)

    await behaviour.join(timeout=100)

    assert behaviour.is_done()

    await agent.stop()


async def test_join_inside_behaviour():
    class Behav1(OneShotBehaviour):
        async def run(self):
            class Behav2(OneShotBehaviour):
                async def run(self):
                    self.agent.behav2 = True

            behav2 = Behav2()
            self.agent.add_behaviour(behav2)
            await behav2.join()
            self.agent.behav1 = True

    agent = MockedAgentFactory()
    agent.behav1 = False
    agent.behav2 = False

    behav1 = Behav1()
    agent.add_behaviour(behav1)

    await agent.start(auto_register=False)

    await behav1.join()

    assert agent.behav1
    assert agent.behav2

    await agent.stop()


async def test_join_inside_behaviour_with_timeout():
    class Behav1(OneShotBehaviour):
        async def run(self):
            class Behav2(OneShotBehaviour):
                async def run(self):
                    await asyncio.sleep(1)

            behav2 = Behav2()
            self.agent.add_behaviour(behav2)
            with pytest.raises(TimeoutError):
                await behav2.join(timeout=0.001)
            self.agent.behav1 = True

    agent = MockedAgentFactory()
    agent.behav1 = False

    behav1 = Behav1()
    agent.add_behaviour(behav1)

    await agent.start(auto_register=False)

    await behav1.join()

    assert agent.behav1

    await agent.stop()


async def test_behaviour_at_end():
    class FinalBehav(OneShotBehaviour):
        async def run(self):
            self.agent.value = 2000

    class StopAgent(Agent):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._async_connect = AsyncMock()
            self._async_register = AsyncMock()
            self.conn_coro = Mock()
            self.conn_coro.__aexit__ = AsyncMock()
            self.stream = Mock()
            self.value = 1000

        async def stop(self):
            behav = FinalBehav()
            self.add_behaviour(behav)
            await behav.join()
            return await super().stop()

    agent = StopAgent("fakejid@fakeserver", "fakepassword")

    await agent.start(auto_register=False)

    assert agent.value == 1000
    await agent.stop()

    assert agent.value == 2000


async def test_two_behaviours_at_end():
    class FinalBehav2(OneShotBehaviour):
        async def run(self):
            self.agent.value = 2000

    class FinalBehav1(OneShotBehaviour):
        async def run(self):
            behav = FinalBehav2()
            self.agent.add_behaviour(behav)
            await behav.join()

    class StopAgent(Agent):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._async_connect = AsyncMock()
            self._async_register = AsyncMock()
            self.conn_coro = Mock()
            self.conn_coro.__aexit__ = AsyncMock()
            self.stream = Mock()
            self.value = 1000

        async def stop(self):
            behav = FinalBehav1()
            self.add_behaviour(behav)
            await behav.join()
            return await super().stop()

    agent = StopAgent("fakejid@fakeserver", "fakepassword")

    await agent.start(auto_register=False)

    assert agent.value == 1000
    await agent.stop()

    assert agent.value == 2000


def test_get_state(fsm):
    assert isinstance(fsm.get_state(STATE_ONE), StateOne)
    assert isinstance(fsm.get_state(STATE_TWO), StateTwo)
    assert isinstance(fsm.get_state(STATE_THREE), StateThree)


# --- receive() modes, busy-loop warning, kill()/stop() interrupting waits ---------


async def started_agent():
    agent = MockedAgentFactory()
    await agent.start(auto_register=False)
    return agent


def deliver_later(agent, delay, body="hi"):
    msg = Message(to=str(agent.jid), body=body)
    asyncio.get_running_loop().call_later(delay, agent.dispatch, msg)


class Recorder(OneShotBehaviour):
    """Waits for a message with the given timeout and records what happens."""

    def __init__(self, timeout):
        super().__init__()
        self.timeout = timeout
        self.events = []

    async def run(self):
        try:
            msg = await self.receive(timeout=self.timeout)
            self.events.append(("received", msg.body if msg else None))
        finally:
            self.events.append("finally")

    async def on_end(self):
        self.events.append("on_end")


async def test_receive_without_limit_waits_for_the_message():
    agent = await started_agent()
    behaviour = Recorder(timeout=math.inf)
    agent.add_behaviour(behaviour)
    deliver_later(agent, 0.3)
    await asyncio.wait_for(behaviour.join(), 2)
    assert behaviour.events == [("received", "hi"), "finally", "on_end"]
    await agent.stop()


@pytest.mark.parametrize("timeout", [None, 0, -1])
async def test_receive_without_wait_returns_none_at_once(timeout):
    agent = await started_agent()
    behaviour = Recorder(timeout=timeout)
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)
    assert behaviour.events == [("received", None), "finally", "on_end"]
    await agent.stop()


async def test_receive_with_timeout_returns_none_after_it():
    agent = await started_agent()
    behaviour = Recorder(timeout=0.2)
    agent.add_behaviour(behaviour)
    start = time.monotonic()
    await asyncio.wait_for(behaviour.join(), 2)
    assert 0.15 < time.monotonic() - start < 1
    assert behaviour.events == [("received", None), "finally", "on_end"]
    await agent.stop()


@pytest.mark.parametrize("timeout", [math.inf, 1000])
async def test_kill_interrupts_receive(timeout):
    agent = await started_agent()
    behaviour = Recorder(timeout=timeout)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    behaviour.kill(exit_code=3)
    await asyncio.wait_for(behaviour.join(), 1)

    # run() ends at the receive: the code after it is not run, finally is
    assert behaviour.events == ["finally", "on_end"]
    assert behaviour.exit_code == 3
    assert not agent.has_behaviour(behaviour)
    await agent.stop()


async def test_remove_behaviour_interrupts_receive():
    agent = await started_agent()
    behaviour = Recorder(timeout=math.inf)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)
    agent.remove_behaviour(behaviour)
    await asyncio.wait_for(behaviour._task, 1)
    assert behaviour.events == ["finally", "on_end"]
    await agent.stop()


async def test_killed_behaviour_does_not_wait_in_receive():
    class Ending(OneShotBehaviour):
        async def run(self):
            self.kill()

        async def on_end(self):
            self.msg = await self.receive(timeout=10)

    agent = await started_agent()
    behaviour = Ending()
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)
    assert behaviour.msg is None
    await agent.stop()


async def test_kill_interrupts_the_sleep_of_a_periodic_behaviour():
    class Periodic(PeriodicBehaviour):
        async def run(self):
            self.runs = getattr(self, "runs", 0) + 1

        async def on_end(self):
            self.ended = True

    agent = await started_agent()
    behaviour = Periodic(period=60)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)  # first run done, now sleeping 60 s

    behaviour.kill()
    await asyncio.wait_for(behaviour.join(), 1)
    assert behaviour.runs == 1 and behaviour.ended
    await agent.stop()


async def test_killed_timeout_behaviour_is_not_run():
    class Later(TimeoutBehaviour):
        async def run(self):
            self.run_called = True

    agent = await started_agent()
    behaviour = Later(start_at=datetime.datetime.now() + datetime.timedelta(seconds=60))
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    behaviour.kill()
    await asyncio.wait_for(behaviour.join(), 1)
    assert not hasattr(behaviour, "run_called")
    await agent.stop()


async def test_stop_ends_the_behaviours_while_the_agent_is_alive():
    class Waiting(CyclicBehaviour):
        async def run(self):
            await self.receive(timeout=math.inf)

        async def on_end(self):
            self.alive_on_end = self.agent.is_alive()

    agent = await started_agent()
    behaviours = [Waiting(), Waiting()]
    for behaviour in behaviours:
        agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    start = time.monotonic()
    await agent.stop()

    assert time.monotonic() - start < 1
    assert all(b.alive_on_end for b in behaviours)  # e.g. to send a last message
    assert all(b._task.done() for b in behaviours)
    assert not agent.is_alive()


async def test_stop_cancels_the_behaviours_after_its_timeout(caplog):
    class Sleeping(OneShotBehaviour):
        async def run(self):
            await asyncio.sleep(60)  # not a wait of SPADE: kill() cannot end it
            self.after_sleep = True

        async def on_end(self):
            self.ended = True

    agent = await started_agent()
    behaviour = Sleeping()
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    start = time.monotonic()
    await agent.stop(timeout=0.2)

    assert 0.15 < time.monotonic() - start < 1
    assert behaviour._task.done()
    assert behaviour.ended and not hasattr(behaviour, "after_sleep")
    assert "Cancelling 1 behaviour" in caplog.text


async def test_behaviour_stopping_its_own_agent():
    class Stopper(OneShotBehaviour):
        async def run(self):
            await self.agent.stop()
            self.after_stop = True

    agent = await started_agent()
    behaviour = Stopper()
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)  # used to wait for itself
    assert behaviour.after_stop
    assert not agent.is_alive()


@pytest.mark.parametrize("how", ["gather", "create_task", "submit"])
async def test_behaviour_stopping_its_own_agent_from_another_task(how, caplog):
    # e.g. an agent whose stop() is ``await asyncio.gather(super().stop(), ...)``:
    # stop() runs in a new task, but the behaviour is still waiting for it
    class Stopper(OneShotBehaviour):
        async def run(self):
            if how == "gather":
                await asyncio.gather(self.agent.stop(), other.stop())
            elif how == "create_task":
                await asyncio.create_task(self.agent.stop())
            else:
                await self.agent.submit(self.agent.stop())
            self.after_stop = True

    class Waiting(CyclicBehaviour):
        async def run(self):
            await self.receive(timeout=math.inf)

        async def on_end(self):
            self.alive_on_end = self.agent.is_alive()

    agent = await started_agent()
    other = await started_agent()
    behaviour, waiting = Stopper(), Waiting()
    agent.add_behaviour(waiting)
    agent.add_behaviour(behaviour)

    start = time.monotonic()
    await asyncio.wait_for(behaviour.join(), 1)

    assert time.monotonic() - start < 1  # it used to wait 5 s for itself
    assert behaviour.after_stop
    assert waiting.alive_on_end and waiting._task.done()  # the others are waited for
    assert not agent.is_alive()
    assert "Cancelling" not in caplog.text
    await other.stop()


async def test_cancelled_behaviour_ends_instead_of_looping():
    agent = await started_agent()
    behaviour = CountingBehaviour(period=0.05)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    behaviour._task.cancel()
    await asyncio.wait_for(behaviour._task, 1)
    runs = behaviour.runs
    await asyncio.sleep(0.1)

    assert behaviour.runs == runs  # it used to swallow the cancellation and go on
    assert behaviour.ends == 1 and behaviour.is_killed()
    assert not agent.has_behaviour(behaviour)
    await agent.stop()


async def test_submit_keeps_a_reference_to_the_task():
    agent = await started_agent()
    event = asyncio.Event()
    task = agent.submit(event.wait())
    assert task in agent._tasks
    event.set()
    await task
    assert task not in agent._tasks
    await agent.stop()


class Poller(CyclicBehaviour):
    def __init__(self, timeout=None, pause=0):
        super().__init__()
        self.timeout = timeout
        self.pause = pause

    async def run(self):
        await self.receive(timeout=self.timeout)
        if self.pause:
            await asyncio.sleep(self.pause)


@pytest.fixture
def busy_loop(monkeypatch, caplog):
    import spade.behaviour as behaviour_module

    monkeypatch.setattr(behaviour_module, "BUSY_LOOP_POLLS", 20)
    monkeypatch.setattr(behaviour_module, "_busy_loop_warned", set())

    async def run(*behaviours, seconds=0.3):
        agent = await started_agent()
        for behaviour in behaviours:
            agent.add_behaviour(behaviour)
        await asyncio.sleep(seconds)
        await agent.stop()
        return [r for r in caplog.records if "busy waiting" in r.getMessage()]

    return run


async def test_receive_without_timeout_in_a_loop_warns_once_per_class(busy_loop):
    warnings = await busy_loop(Poller(), Poller())
    assert len(warnings) == 1
    assert warnings[0].levelname == "WARNING"
    assert "Poller" in warnings[0].getMessage()


async def test_polling_on_purpose_does_not_warn(busy_loop):
    assert await busy_loop(Poller(timeout=0)) == []


async def test_slow_polling_does_not_warn(busy_loop, monkeypatch):
    import spade.behaviour as behaviour_module

    monkeypatch.setattr(behaviour_module, "BUSY_LOOP_WINDOW", 0.1)
    # 20 polls take 20 * 0.02 s > 0.1 s
    assert await busy_loop(Poller(pause=0.02), seconds=0.6) == []


async def test_waiting_for_messages_does_not_warn(busy_loop):
    assert await busy_loop(Poller(timeout=0.01)) == []


# --- message delivery to the mailboxes -------------------------------------------


async def test_dispatch_puts_the_message_in_the_mailbox_without_tasks():
    agent = await started_agent()
    behaviours = [Recorder(timeout=math.inf), CountingBehaviour()]
    for behaviour in behaviours:
        agent.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    tasks_before = set(agent._tasks)

    queued = agent.dispatch(Message(to=str(agent.jid), body="x"))

    assert len(queued) == 2 and all(f.done() for f in queued)
    assert set(agent._tasks) == tasks_before
    assert behaviours[1].mailbox_size() == 1  # at once, no await needed
    await asyncio.gather(*queued)  # still awaitable, as before
    await agent.stop()


async def test_dispatch_keeps_the_order_of_the_messages():
    class Collector(CyclicBehaviour):
        bodies = []

        async def run(self):
            msg = await self.receive(timeout=math.inf)
            self.bodies.append(msg.body)

    agent = await started_agent()
    agent.add_behaviour(Collector())
    for i in range(200):
        agent.dispatch(Message(to=str(agent.jid), body=str(i)))
    await asyncio.sleep(0.1)
    assert Collector.bodies == [str(i) for i in range(200)]
    await agent.stop()


async def test_overridden_enqueue_is_still_called():
    class Waking(CyclicBehaviour):
        """As spade_bdi and pygomas: told of every message."""

        seen = []

        async def enqueue(self, message):
            await super().enqueue(message)
            # the message is already in the mailbox when the hook runs
            self.seen.append((message.body, self.mailbox_size()))

        async def run(self):
            await asyncio.sleep(0.01)

    agent = await started_agent()
    agent.add_behaviour(Waking())
    queued = agent.dispatch(Message(to=str(agent.jid), body="x"))
    await asyncio.gather(*queued)
    assert Waking.seen == [("x", 1)]
    await agent.stop()


async def test_dispatch_without_matching_behaviour():
    agent = await started_agent()
    template = Template(metadata={"performative": "never"})
    agent.add_behaviour(CountingBehaviour(), template)
    assert agent.dispatch(Message(to=str(agent.jid), body="x")) == []
    await agent.stop()


async def test_mailbox_is_still_an_asyncio_queue():
    agent = await started_agent()
    behaviour = Recorder(timeout=math.inf)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    assert isinstance(behaviour.queue, asyncio.Queue)

    # a message put straight into the queue wakes up the receive
    behaviour.queue.put_nowait(Message(to=str(agent.jid), body="direct"))
    await asyncio.wait_for(behaviour.join(), 1)
    assert behaviour.events[0] == ("received", "direct")
    await agent.stop()


async def test_concurrent_receives_of_a_behaviour():
    class Two(OneShotBehaviour):
        async def run(self):
            self.got = await asyncio.gather(
                self.receive(timeout=math.inf), self.receive(timeout=math.inf)
            )

    agent = await started_agent()
    behaviour = Two()
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.05)
    deliver_later(agent, 0.05, "a")
    deliver_later(agent, 0.1, "b")
    await asyncio.wait_for(behaviour.join(), 1)
    assert sorted(m.body for m in behaviour.got) == ["a", "b"]
    await agent.stop()


async def test_receive_timeout_is_not_extended_by_other_receivers():
    class Two(OneShotBehaviour):
        async def run(self):
            start = time.monotonic()
            self.got = await asyncio.gather(
                self.receive(timeout=0.3), self.receive(timeout=0.3)
            )
            self.elapsed = time.monotonic() - start

    agent = await started_agent()
    behaviour = Two()
    agent.add_behaviour(behaviour)
    deliver_later(agent, 0.1, "a")  # one message for two receivers
    await asyncio.wait_for(behaviour.join(), 2)
    assert sorted(str(m and m.body) for m in behaviour.got) == ["None", "a"]
    assert behaviour.elapsed < 0.5
    await agent.stop()


class Idle(OneShotBehaviour):
    async def run(self):
        pass


async def test_upload_and_send_file_does_not_upload_twice_when_it_fails():
    agent = await started_agent()
    behaviour = Idle()
    behaviour.set_agent(agent)
    behaviour.upload_file = AsyncMock(return_value=None)
    behaviour.send_file = AsyncMock()

    url = await behaviour.upload_and_send_file("to@jid", "f.txt", io.BytesIO(b"x"))

    assert url is None
    behaviour.upload_file.assert_awaited_once()  # it was tried twice
    behaviour.send_file.assert_not_awaited()
    await agent.stop()


async def test_download_file(aiohttp_server, tmp_path):
    from aiohttp import web

    async def data(request):
        return web.Response(body=b"x" * 200000)

    async def missing(request):
        return web.Response(status=404)

    app = web.Application()
    app.router.add_get("/files/data.bin", data)
    app.router.add_get("/files/missing.bin", missing)
    server = await aiohttp_server(app)
    agent = await started_agent()
    behaviour = Idle()
    behaviour.set_agent(agent)

    path = await behaviour.download_file(
        str(server.make_url("/files/data.bin")), tmp_path
    )
    assert path == tmp_path / "data.bin" and path.read_bytes() == b"x" * 200000

    # an HTTP error is not saved as if it were the file
    url = str(server.make_url("/files/missing.bin"))
    assert await behaviour.download_file(url, tmp_path) is None
    assert not (tmp_path / "missing.bin").exists()
    await agent.stop()


@pytest.mark.parametrize(
    "error, logged",
    [
        (UploadServiceNotFound(), "HTTP Upload service not found"),
        (FileTooBig(10, 5), "exceed the size limits"),
        (HTTPError(500, "boom"), "HTTP Error during the upload"),
        (RuntimeError("other"), "Service unavailable"),
    ],
)
async def test_upload_file_errors_return_none(error, logged, caplog):
    agent = await started_agent()
    behaviour = Idle()
    behaviour.set_agent(agent)
    agent.client.plugin["xep_0363"].upload_file = AsyncMock(side_effect=error)

    url = await behaviour.upload_file("f.txt", io.BytesIO(b"x"))

    assert url is None
    assert logged in caplog.text
    await agent.stop()


async def test_upload_file_returns_the_url_of_the_server():
    agent = await started_agent()
    behaviour = Idle()
    behaviour.set_agent(agent)
    upload = AsyncMock(return_value="http://server/slot/f.txt")
    agent.client.plugin["xep_0363"].upload_file = upload
    stream = io.BytesIO(b"x")

    assert await behaviour.upload_file("f.txt", stream) == "http://server/slot/f.txt"
    upload.assert_awaited_once_with(filename="f.txt", input_file=stream)
    await agent.stop()


async def test_download_file_to_the_current_dir_and_errors(
    aiohttp_server, tmp_path, monkeypatch
):
    from aiohttp import web

    async def data(request):
        return web.Response(body=b"data")

    app = web.Application()
    app.router.add_get("/files/data.bin", data)
    server = await aiohttp_server(app)
    agent = await started_agent()
    behaviour = Idle()
    behaviour.set_agent(agent)

    monkeypatch.chdir(tmp_path)  # no dest_path: the current directory
    path = await behaviour.download_file(str(server.make_url("/files/data.bin")), None)
    assert path == tmp_path / "data.bin" and path.read_bytes() == b"data"

    # dest_path must be an existing directory
    for wrong in (tmp_path / "file.txt", tmp_path / "missing_dir"):
        with pytest.raises(ValueError):
            await behaviour.download_file(
                str(server.make_url("/files/data.bin")), wrong
            )

    # a connection error is logged and leaves no file
    url = str(server.make_url("/files/data.bin"))
    await server.close()
    sub = tmp_path / "sub"
    sub.mkdir()
    assert await behaviour.download_file(url, sub) is None
    assert not (sub / "data.bin").exists()
    await agent.stop()


async def test_exceptions_of_a_behaviour_are_logged_with_traceback(caplog):
    class Failing(OneShotBehaviour):
        async def on_start(self):
            raise ValueError("in on_start")

        async def run(self):
            raise ValueError("in run")

        async def on_end(self):
            raise ValueError("in on_end")

    agent = await started_agent()
    behaviour = Failing()
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)

    failures = [r for r in caplog.records if r.exc_info]
    messages = [str(r.exc_info[1]) for r in failures]
    assert "in on_start" in messages and "in on_end" in messages
    await agent.stop()


async def test_exceptions_of_a_state_are_logged_with_traceback(caplog):
    class Broken(State):
        async def run(self):
            raise ValueError("in the state")

        async def on_end(self):
            raise KeyError("in on_end")

    fsm = FSMBehaviour()
    fsm.add_state("BROKEN", Broken(), initial=True)
    agent = await started_agent()
    agent.add_behaviour(fsm)
    await asyncio.wait_for(fsm.join(), 1)

    failures = {
        str(r.exc_info[1]): r.getMessage() for r in caplog.records if r.exc_info
    }
    assert "in the state" in failures
    assert "on_end in state BROKEN" in failures["'in on_end'"]  # it said on_start
    await agent.stop()


# --- join() and wait_until_finished() without polling, timezones, monotonic clock --


async def test_join_wakes_up_when_the_behaviour_ends():
    class Waiting(OneShotBehaviour):
        async def run(self):
            await self.agent.go.wait()

    agent = await started_agent()
    agent.go = asyncio.Event()
    behaviour = Waiting()
    agent.add_behaviour(behaviour)
    join = asyncio.ensure_future(behaviour.join())
    await asyncio.sleep(0.05)
    assert not join.done()

    agent.go.set()
    await asyncio.wait_for(join, 0.5)
    assert behaviour.is_done()
    await behaviour.join()  # a done behaviour returns at once
    await agent.stop()


async def test_join_timeout_raises_the_builtin_timeout_error():
    class Waiting(OneShotBehaviour):
        async def run(self):
            await asyncio.sleep(10)

    agent = await started_agent()
    behaviour = Waiting()
    agent.add_behaviour(behaviour)
    with pytest.raises(TimeoutError) as error:
        await behaviour.join(timeout=0.01)
    assert type(error.value) is TimeoutError  # asyncio's one in Python 3.10
    await agent.stop(timeout=0)


async def test_wait_until_finished_returns_when_the_agents_stop():
    import spade

    agents = [await started_agent(), await started_agent()]
    loop = asyncio.get_running_loop()
    for delay, agent in zip((0.05, 0.1), agents):
        loop.call_later(delay, agent.submit, agent.stop())

    start = time.monotonic()
    await asyncio.wait_for(spade.wait_until_finished(agents), 2)
    assert time.monotonic() - start < 0.5  # it polled every second
    assert not any(agent.is_alive() for agent in agents)


async def test_wait_until_finished_returns_at_once_with_stopped_agents():
    import spade

    agent = MockedAgentFactory()
    await asyncio.wait_for(spade.wait_until_finished(agent), 0.5)


async def test_wait_until_finished_cancelled_stops_the_agents():
    """E.g. Ctrl+C in asyncio.run(): the main task is cancelled."""
    import spade

    agents = [await started_agent(), await started_agent()]
    waiting = asyncio.ensure_future(spade.wait_until_finished(agents))
    await asyncio.sleep(0.05)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting

    assert not any(agent.is_alive() for agent in agents)


async def test_periodic_behaviour_with_a_timezone_aware_start_at():
    class Periodic(PeriodicBehaviour):
        async def run(self):
            self.runs = getattr(self, "runs", 0) + 1

    start_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
        seconds=0.05
    )
    agent = await started_agent()
    behaviour = Periodic(period=0.05, start_at=start_at)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.3)

    # comparing it with a naive datetime failed and killed it
    assert not behaviour.is_killed()
    assert behaviour.runs >= 2
    assert behaviour._next_activation.tzinfo is datetime.timezone.utc
    await agent.stop()


async def test_timeout_behaviour_with_a_timezone_aware_start_at():
    class Later(TimeoutBehaviour):
        async def run(self):
            self.run_called = True

    start_at = datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(
        seconds=0.05
    )
    agent = await started_agent()
    behaviour = Later(start_at=start_at)
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)

    assert behaviour.exit_code == 0
    assert behaviour.run_called
    await agent.stop()


async def test_periodic_behaviour_is_not_affected_by_changes_of_the_wall_clock(
    monkeypatch,
):
    class Periodic(PeriodicBehaviour):
        async def run(self):
            self.runs = getattr(self, "runs", 0) + 1

    class OneHourBack(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.datetime.now(tz) - datetime.timedelta(hours=1)

    agent = await started_agent()
    behaviour = Periodic(period=0.05)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.02)
    assert behaviour.runs == 1

    # the wall clock goes back one hour (e.g. DST): it slept one hour
    monkeypatch.setattr("spade.behaviour.datetime", OneHourBack)
    monkeypatch.setattr("spade.behaviour.now", OneHourBack.now)
    await asyncio.sleep(0.3)
    assert behaviour.runs >= 4
    await agent.stop()


# --- efficiency: names of behaviours, FSM states, kill() log level -------------------


def test_str_of_a_behaviour_is_its_class_path():
    class Mine(OneShotBehaviour):
        async def run(self):
            pass

    class Other(Mine):
        pass

    assert str(Mine()) == "OneShotBehaviour/Mine"
    assert str(Mine()) is str(Mine())  # computed once per class
    assert str(Other()) == "Mine/Other"


@pytest.mark.parametrize(
    "cls",
    [
        CyclicBehaviour,
        OneShotBehaviour,
        PeriodicBehaviour,
        TimeoutBehaviour,
        FSMBehaviour,
        State,
    ],
)
def test_every_behaviour_is_a_behaviour(cls):
    assert issubclass(cls, Behaviour)
    # they still are cyclic behaviours, as in previous versions
    assert issubclass(cls, CyclicBehaviour)


def test_behaviour_is_abstract():
    with pytest.raises(TypeError):
        Behaviour()


async def test_a_behaviour_runs_until_it_is_killed():
    class Mine(Behaviour):
        async def run(self):
            self.agent.runs += 1
            if self.agent.runs == 3:
                self.kill()

    agent = MockedAgentFactory()
    agent.runs = 0
    await agent.start(auto_register=False)
    behaviour = Mine()
    agent.add_behaviour(behaviour)
    await behaviour.join()
    assert agent.runs == 3
    assert str(behaviour) == "Behaviour/Mine"
    await agent.stop()


async def test_fsm_does_not_reset_its_states_on_each_transition():
    class Ping(State):
        async def run(self):
            self.agent.runs.append("PING")
            self.set_next_state("PONG")

    class Pong(State):
        async def run(self):
            self.agent.runs.append("PONG")
            self.set_next_state("PING" if len(self.agent.runs) < 6 else "END")

    class End(State):
        async def run(self):
            self.agent.runs.append("END")

    fsm = FSMBehaviour()
    ping, pong, end = Ping(), Pong(), End()
    fsm.add_state("PING", ping, initial=True)
    fsm.add_state("PONG", pong)
    fsm.add_state("END", end)
    fsm.add_transition("PING", "PONG")
    fsm.add_transition("PONG", "PING")
    fsm.add_transition("PONG", "END")

    agent = await started_agent()
    agent.runs = []
    linked = []
    original = State.set_agent

    def set_agent(state, a):
        linked.append(state)
        original(state, a)

    State.set_agent = set_agent
    try:
        agent.add_behaviour(fsm)
        await asyncio.wait_for(fsm.join(), 1)
    finally:
        State.set_agent = original

    assert agent.runs == ["PING", "PONG"] * 3 + ["END"]
    assert linked == [ping, pong, end]  # once per state, not once per run
    assert ping.is_done() and pong.is_done()
    await agent.stop()


async def test_kill_is_logged_at_debug_level(caplog):
    class Idle(OneShotBehaviour):
        async def run(self):
            pass

    behaviour = Idle()
    with caplog.at_level("DEBUG", logger="spade.behaviour"):
        behaviour.kill()
    killing = [r for r in caplog.records if "Killing behaviour" in r.getMessage()]
    assert [r.levelname for r in killing] == ["DEBUG"]


@pytest.mark.parametrize("added_before_start", [True, False])
async def test_a_state_receives_the_messages_of_the_fsm(added_before_start):
    class Waiting(State):
        async def run(self):
            self.agent.got = await self.receive(timeout=2)
            self.set_next_state("AGAIN")

    class Again(State):
        async def run(self):
            self.agent.again = await self.receive(timeout=2)

    agent = MockedAgentFactory()
    agent.got = agent.again = None
    fsm = FSMBehaviour()
    fsm.add_state("WAIT", Waiting(), initial=True)
    fsm.add_state("AGAIN", Again())
    fsm.add_transition("WAIT", "AGAIN")
    if added_before_start:
        agent.add_behaviour(fsm)
        await agent.start(auto_register=False)
    else:
        await agent.start(auto_register=False)
        agent.add_behaviour(fsm)
    agent.dispatch(Message(to=str(agent.jid), body="one"))
    agent.dispatch(Message(to=str(agent.jid), body="two"))
    await asyncio.wait_for(fsm.join(), 3)

    assert agent.got.body == "one" and agent.again.body == "two"
    await agent.stop()


async def test_kill_from_another_thread_interrupts_receive():
    import threading

    agent = await started_agent()
    behaviour = Recorder(timeout=10)
    agent.add_behaviour(behaviour)
    await asyncio.sleep(0.1)

    thread = threading.Thread(target=behaviour.kill, kwargs={"exit_code": 4})
    thread.start()
    thread.join()
    await asyncio.wait_for(behaviour.join(), 1)

    assert behaviour.events == ["finally", "on_end"]
    assert behaviour.exit_code == 4
    await agent.stop()


async def test_receive_woken_without_a_message_after_the_timeout():
    """Another coroutine took the message, and the time is over: no wait again."""
    agent = await started_agent()
    behaviour = Recorder(timeout=0.05)

    async def message_taken_by_another_coroutine(timeout, for_message=False):
        await asyncio.sleep(0.1)
        return True  # woken by a message... that is no longer in the mailbox

    behaviour._wait = message_taken_by_another_coroutine
    agent.add_behaviour(behaviour)
    await asyncio.wait_for(behaviour.join(), 1)

    assert behaviour.events == [("received", None), "finally", "on_end"]
    await agent.stop()


async def test_a_state_added_after_the_fsm_is_added_to_the_agent():
    class First(State):
        async def run(self):
            self.set_next_state("LATE")

    class Late(State):
        async def run(self):
            self.agent.late_ran = self.agent is not None
            self.agent.got = await self.receive(timeout=2)

    agent = await started_agent()
    agent.late_ran, agent.got = False, None
    fsm = FSMBehaviour()
    fsm.add_state("FIRST", First(), initial=True)
    agent.add_behaviour(fsm)
    # a state added once the FSM belongs to the agent
    late = Late()
    fsm.add_state("LATE", late)
    fsm.add_transition("FIRST", "LATE")
    agent.dispatch(Message(to=str(agent.jid), body="hi"))
    await asyncio.wait_for(fsm.join(), 3)

    assert late.agent is agent
    assert agent.late_ran and agent.got.body == "hi"
    await agent.stop()


async def test_a_state_that_runs_again_without_next_state_is_final():
    """The transition of the previous run was repeated forever."""

    class Counting(State):
        async def run(self):
            self.agent.runs += 1
            if self.agent.runs == 1:
                self.set_next_state("OTHER")

    class Other(State):
        async def run(self):
            self.set_next_state("COUNT")

    agent = await started_agent()
    agent.runs = 0
    fsm = FSMBehaviour()
    fsm.add_state("COUNT", Counting(), initial=True)
    fsm.add_state("OTHER", Other())
    fsm.add_transition("COUNT", "OTHER")
    fsm.add_transition("OTHER", "COUNT")
    agent.add_behaviour(fsm)
    await asyncio.wait_for(fsm.join(), 2)

    # COUNT -> OTHER -> COUNT (final: it did not call set_next_state)
    assert agent.runs == 2
    assert fsm.current_state == "COUNT"
    await agent.stop()


def test_how_an_exit_code_is_described():
    from spade.behaviour import _describe

    assert _describe(None) is None and _describe(3) == 3 and _describe("ok") == "ok"
    assert _describe(ValueError("bad")) == "ValueError: bad"
    assert _describe({"a": 1}) == "{'a': 1}"


def test_a_state_outside_an_fsm_is_named_as_any_behaviour():
    from spade.behaviour import State
    from spade.events import behaviour_ref

    class Alone(State):
        async def run(self):
            pass

    state = Alone()
    assert state._event_ref() == behaviour_ref(state)
