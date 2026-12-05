import pytest

from spade.agent import Agent
from tests.factories import MockedConnectedAgent


async def test_add_plugin():
    class PluginMixin:
        async def _hook_plugin_before_connection(self, *args, **kwargs):
            self.before_hook = True

        async def _hook_plugin_after_connection(self, *args, **kwargs):
            self.after_hook = True

    class AgentWithPlugin(PluginMixin, MockedConnectedAgent):
        pass

    agent = AgentWithPlugin("test@localhost", "secret")

    await agent.start()

    assert agent.before_hook
    assert agent.after_hook


async def test_plugin_override():
    class PluginMixin:
        async def _hook_plugin_after_connection(self, *args, **kwargs):
            self.client = None

    class AgentWithPlugin(PluginMixin, MockedConnectedAgent):
        pass

    agent = AgentWithPlugin("test@localhost", "secret")

    await agent.start()

    assert agent.client is None


async def test_plugin_multiple_override():
    """
    The order of the mixins is important
    """

    class PluginMixin1(Agent):
        async def _hook_plugin_after_connection(self, *args, **kwargs):
            self.client = 1

    class PluginMixin2:
        async def _hook_plugin_after_connection(self, *args, **kwargs):
            self.client = 2

    class PluginMixin3:
        async def _hook_plugin_after_connection(self, *args, **kwargs):
            self.client = 3

    class AgentWithPlugin(
        PluginMixin1, PluginMixin2, PluginMixin3, MockedConnectedAgent
    ):
        pass

    agent = AgentWithPlugin("test@localhost", "secret")

    await agent.start()

    assert agent.client == 1


# --- the hooks are cooperative methods (issue #165) ------------------------------
# Every way of extending the hooks, before and after the connection.

HOOKS = ("_hook_plugin_before_connection", "_hook_plugin_after_connection")


def plugin(name, hook, calls_super=True, catches=False):
    """A mixin that logs `name` in the agent when `hook` is run."""

    async def method(self, *args, **kwargs):
        if calls_super and catches:  # as spade_pubsub 0.3.0
            try:
                await getattr(super(cls, self), hook)(*args, **kwargs)
            except AttributeError:
                self.log.append(f"{name}:undefined")
        elif calls_super:  # as documented in docs/guides/extending.md
            await getattr(super(cls, self), hook)(*args, **kwargs)
        self.log.append(name)

    cls = type(name, (), {hook: method})
    return cls


def agent_class(*bases):
    def init(self, *args, **kwargs):
        self.log = []
        MockedConnectedAgent.__init__(self, *args, **kwargs)

    return type("AgentWithPlugins", (*bases, MockedConnectedAgent), {"__init__": init})


async def started(cls):
    agent = cls("test@localhost", "secret")
    await agent.start()
    return agent


async def test_agent_without_plugins():
    agent = await started(agent_class())
    assert agent.log == []


@pytest.mark.parametrize("hook", HOOKS)
async def test_override_without_super(hook):
    agent = await started(agent_class(plugin("A", hook, calls_super=False)))
    assert agent.log == ["A"]


@pytest.mark.parametrize("hook", HOOKS)
async def test_override_calling_super(hook):
    agent = await started(agent_class(plugin("A", hook)))
    assert agent.log == ["A"]


@pytest.mark.parametrize("hook", HOOKS)
async def test_plugin_catching_attribute_error_is_not_told_undefined(hook):
    agent = await started(agent_class(plugin("pubsub", hook, catches=True)))
    assert agent.log == ["pubsub"]


@pytest.mark.parametrize("hook", HOOKS)
@pytest.mark.parametrize("catches", [False, True])
async def test_every_plugin_is_run_in_mro_order(hook, catches):
    first = plugin("first", hook, catches=catches)
    second = plugin("second", hook)
    agent = await started(agent_class(first, second))
    # each plugin calls super() before its own work
    assert agent.log == ["second", "first"]


@pytest.mark.parametrize("hook", HOOKS)
async def test_hook_assigned_to_the_instance(hook):
    agent = agent_class()("test@localhost", "secret")

    async def assigned():
        agent.log.append("assigned")

    setattr(agent, hook, assigned)
    await agent.start()
    assert agent.log == ["assigned"]


@pytest.mark.parametrize("hook", HOOKS)
async def test_overriding_the_old_default_hook_still_works(hook):
    async def default(self):
        self.log.append("default")

    old = type("Old", (), {hook.replace("_hook", "_default_hook", 1): default})
    agent = await started(agent_class(old))
    assert agent.log == ["default"]


async def test_hooks_are_not_instance_slots():
    assert not set(HOOKS) & set(Agent.__slots__)
