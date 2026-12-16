"""What the web interface shows of an agent and its behaviours."""

import asyncio
import datetime

from spade.behaviour import (
    CyclicBehaviour,
    OneShotBehaviour,
    PeriodicBehaviour,
    TimeoutBehaviour,
)
from spade.template import BaseTemplate, Template
from spade.web.introspection import (
    AgentInspector,
    behaviour_info,
    behaviour_kind,
    template_summary,
)

from .factories import MockedAgentFactory


class Hello(OneShotBehaviour):
    """Says hello once."""

    async def run(self):
        pass


class Ticking(PeriodicBehaviour):
    async def run(self):
        pass


class Alarm(TimeoutBehaviour):
    async def run(self):
        pass


class Forever(CyclicBehaviour):
    async def run(self):
        await asyncio.sleep(0.05)


async def wait_for(condition, timeout=2.0):
    for _ in range(int(timeout / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the condition was never met")


def test_template_summary_shows_every_check():
    template = Template(
        to="me@server",
        sender="you@server",
        body="ping",
        metadata={"performative": "request"},
    )

    assert template_summary(template) == (
        "to=me@server AND sender=you@server AND body='ping' AND performative=request"
    )


def test_template_summary_of_a_custom_template():
    class Anything(BaseTemplate):
        def match(self, message):
            return True

        def __str__(self):
            return "anything at all"

    assert template_summary(Anything()) == "anything at all"


def test_the_kind_of_a_behaviour():
    assert behaviour_kind(Hello()) == "OneShotBehaviour"
    assert behaviour_kind(Ticking(period=1)) == "PeriodicBehaviour"
    assert behaviour_kind(Forever()) == "CyclicBehaviour"


async def test_periodic_and_timeout_behaviours_show_when_they_run():
    agent = MockedAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    later = datetime.datetime.now() + datetime.timedelta(hours=1)
    ticking, alarm = Ticking(period=2.5), Alarm(start_at=later)
    agent.add_behaviour(ticking)
    agent.add_behaviour(alarm)

    ticking_info = behaviour_info(ticking)
    assert ticking_info["period"] == 2.5
    assert ticking_info["next_activation"] is not None
    alarm_info = behaviour_info(alarm)
    assert alarm_info["status"] == "running"
    assert datetime.datetime.fromisoformat(alarm_info["timeout"]) == (
        later.astimezone().replace(microsecond=later.microsecond // 1000 * 1000)
    )
    await agent.stop()


async def test_behaviours_that_ended_before_the_inspector_existed():
    """The agent forgets the behaviours that end; its events still name them."""
    agent = MockedAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    hello = Hello()
    agent.add_behaviour(hello)
    await wait_for(lambda: hello not in agent.behaviours)

    inspector = AgentInspector(agent)  # it did not see the behaviour end

    [info] = inspector.behaviours()
    assert (info["id"], info["class"]) == (hello.id, "Hello")
    assert (info["kind"], info["status"]) == ("OneShotBehaviour", "done")
    assert inspector.behaviour(hello.id) == info
    assert inspector.behaviour(123456) is None
    await agent.stop()


async def test_the_inspector_remembers_the_last_behaviours_that_ended():
    agent = MockedAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    inspector = AgentInspector(agent, max_ended=2)
    inspector.listen()
    inspector.listen()  # only once

    forever = Forever()
    agent.add_behaviour(forever)
    hellos = [Hello() for _ in range(3)]
    for hello in hellos:
        agent.add_behaviour(hello)
    await wait_for(lambda: not any(h in agent.behaviours for h in hellos))

    # the living one first, then the last that ended (at most max_ended remembered)
    assert list(inspector.ended) == [hellos[1].id, hellos[2].id]
    infos = inspector.behaviours()
    assert infos[0]["id"] == forever.id and infos[0]["status"] == "running"
    assert {i["id"] for i in infos[1:]} == {h.id for h in hellos}
    assert inspector.behaviour(hellos[2].id)["doc"] == "Says hello once."
    await agent.stop()


def test_the_kind_of_a_behaviour_of_no_known_kind():
    from spade.behaviour import Behaviour

    class Own(Behaviour):
        async def run(self):
            pass

    assert behaviour_kind(Own()) == "Behaviour"


def test_an_agent_not_started_has_no_contacts():
    agent = MockedAgentFactory()
    assert agent.presence is None
    assert AgentInspector(agent).contacts() == []


async def test_the_end_of_a_behaviour_the_agent_does_not_know():
    from spade.events import EventKind

    agent = MockedAgentFactory()
    inspector = AgentInspector(agent)
    inspector.listen()
    agent.events.publish(
        EventKind.BEHAVIOUR_ENDED, behaviour={"id": 12345, "name": "x", "class": "X"}
    )
    assert inspector.ended == {}
