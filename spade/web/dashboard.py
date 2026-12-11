"""The web interface of SPADE: the pages of an agent under /spade."""

import datetime
import logging
import os
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import timeago
from aiohttp import web as aioweb
from slixmpp import JID

from ..behaviour import Behaviour
from ..message import Message
from .api import AgentAPI
from .extensions import WebExtension
from .introspection import AgentInspector
from .rendering import with_template

if TYPE_CHECKING:
    from ..agent import Agent

logger = logging.getLogger("spade.Web")

STATIC_PATH = Path(__file__).resolve().parent.parent / "static"
STATIC_URL = "/spade/static"

# the address of a trace in Jaeger, Tempo, Langfuse... ({trace_id} is replaced)
TRACE_URL_ENV = "SPADE_TRACE_URL"

# the icons of the menu that are not Font Awesome classes are names of SPADE icons
DEFAULT_MENU_ICON = "fa fa-circle"


class AgentDashboard:
    """
    The pages of the web interface of an agent (its behaviours, messages and
    presence), its JSON API, its menu, and the context of every page
    (``page_context()``).
    """

    __slots__ = (
        "agent",
        "menu_entries",
        "inspector",
        "api",
        "extensions",
        "trace_url",
        "_routed",
    )

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.menu_entries: dict[str, tuple[str, str]] = {}  # name: (url, icon)
        self.inspector = AgentInspector(agent)
        self.api = AgentAPI(agent, self.inspector)
        self.extensions: dict[str, WebExtension] = {}
        # the address of a trace ({trace_id}), to link the messages to their traces
        self.trace_url: str | None = None
        self._routed = False

    def register(self, router: aioweb.UrlDispatcher) -> None:
        """Adds the routes of the pages of the agent to an aiohttp router."""
        self.inspector.listen()
        router.add_static(STATIC_URL, STATIC_PATH, name="spade_static")
        router.add_get("/spade", self.index)
        router.add_get("/spade/", self.index)
        router.add_get("/spade/messages/", self.get_messages)
        router.add_get("/spade/presence/", self.get_presence)
        router.add_get("/spade/logs/", self.get_logs)
        router.add_get("/spade/behaviours/{id:\\d+}/", self.get_behaviour)
        router.add_get(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/",
            self.get_behaviour_by_name,
        )
        router.add_get("/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/", self.get_agent)
        router.add_get("/spade/ext/{name}/", self.get_extension)
        self.api.register(router)
        for extension in self.extensions.values():
            self._register_extension(router, extension)
        self._routed = True
        # the actions that change the agent are POST requests: a link, a crawler
        # or a page of another site cannot run them with a GET
        router.add_post("/spade/stop", self.stop_agent)
        router.add_post("/spade/stop/now/", self.stop_now)
        router.add_post(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/kill/",
            self.kill_behaviour,
        )
        router.add_post(
            "/spade/agent/unsubscribe/{agentjid:[^/]+(?:/[^/]+)?}/",
            self.unsubscribe_agent,
        )
        router.add_post(
            "/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/send/", self.send_agent
        )

    def add_extension(self, extension: WebExtension) -> None:
        """
        Adds an extension (e.g. of a plugin) to the pages of the agent. Add it before
        the web server starts.
        """
        if self._routed:
            raise RuntimeError(
                f"Add the extension {extension.name!r} before starting the web server"
            )
        if extension.name in self.extensions:
            raise ValueError(f"There is already an extension named {extension.name!r}")
        extension.attach(self.agent)
        self.extensions[extension.name] = extension

    @staticmethod
    def _register_extension(
        router: aioweb.UrlDispatcher, extension: WebExtension
    ) -> None:
        if extension.static_path is not None:
            router.add_static(
                extension.static_url,
                extension.static_path,
                name=f"spade_ext_{extension.name.replace('-', '_')}",
            )
        extension.routes(router)

    def add_menu_entry(
        self, name: str, url: str, icon: str = DEFAULT_MENU_ICON
    ) -> None:
        """
        Adds a new entry to the menu (or changes the one with that name).

        The icon is the name of an icon of SPADE (e.g. ``"star"``) or a Font Awesome
        class (e.g. ``"fa fa-user"``, which needs Internet to be shown).
        """
        self.menu_entries[name] = (url, icon)

    @staticmethod
    def timeago(date: datetime.datetime) -> str:
        return timeago.format(date, datetime.datetime.now())

    def _menu(self) -> list[dict[str, Any]]:
        menu = []
        for name, (url, icon) in self.menu_entries.items():
            fontawesome = icon != DEFAULT_MENU_ICON and (
                icon.startswith("fa") or " fa-" in icon
            )
            menu.append(
                {
                    "name": name,
                    "url": url,
                    "icon": icon,
                    "fontawesome": fontawesome,
                    "sprite": "dot" if icon == DEFAULT_MENU_ICON else icon,
                }
            )
        return menu

    async def page_context(self, request: aioweb.Request) -> dict[str, Any]:
        """
        The variables of every page: the agent, its menu and its last messages, and
        what the base template needs.
        """
        from .. import __version__  # spade is still being imported at import time

        messages = [
            (self.timeago(m[0]), m[1]) for m in self.agent.traces.received(limit=5)
        ]
        menu = self._menu()
        return {
            "agent": self.agent,
            "messages": messages,
            "menu": self.menu_entries,
            "menu_items": menu,
            "fontawesome": any(entry["fontawesome"] for entry in menu),
            "active": request.path,
            "static": STATIC_URL,
            "spade_version": __version__,
            "agent_summary": self.inspector.summary(),
            "trace_url": self.trace_url or os.environ.get(TRACE_URL_ENV) or None,
            "extensions": [
                extension.describe() for extension in self.extensions.values()
            ],
        }

    def find_behaviour(self, behaviour_str: str) -> Behaviour | None:
        """The behaviour of the agent whose ``str()`` is ``behaviour_str`` (if any)."""
        for behaviour in self.agent.behaviours:
            if str(behaviour) == behaviour_str:
                return behaviour
        return None

    def _get_behaviour(self, behaviour_str: str) -> Behaviour:
        behaviour = self.find_behaviour(behaviour_str)
        if behaviour is None:
            raise aioweb.HTTPNotFound(text=f"Behaviour {behaviour_str} not found")
        return behaviour

    # Pages: each one is rendered in the browser with the data of the API

    @with_template("internal_tpl_extension.html")
    async def get_extension(self, request: aioweb.Request) -> dict[str, Any]:
        extension = self.extensions.get(request.match_info["name"])
        if extension is None or not extension.page:
            raise aioweb.HTTPNotFound(text="Extension not found")
        return {
            "page": "extension",
            "extension": extension,
            "boot": {"extension": extension.name},
        }

    @with_template("internal_tpl_index.html")
    async def index(self, request: aioweb.Request) -> dict[str, Any]:
        return {"page": "index", "boot": {}}

    @with_template("internal_tpl_messages.html")
    async def get_messages(self, request: aioweb.Request) -> dict[str, Any]:
        return {"page": "messages", "boot": {}}

    @with_template("internal_tpl_presence.html")
    async def get_presence(self, request: aioweb.Request) -> dict[str, Any]:
        return {"page": "presence", "boot": {}}

    @with_template("internal_tpl_logs.html")
    async def get_logs(self, request: aioweb.Request) -> dict[str, Any]:
        return {"page": "logs", "boot": {}}

    @with_template("internal_tpl_behaviour.html")
    async def get_behaviour(self, request: aioweb.Request) -> dict[str, Any]:
        behaviour_id = int(request.match_info["id"])
        info = self.inspector.behaviour(behaviour_id)
        if info is None:
            raise aioweb.HTTPNotFound(text=f"Behaviour {behaviour_id} not found")
        return {"page": "behaviour", "boot": {"id": behaviour_id}, "behaviour": info}

    async def get_behaviour_by_name(self, request: aioweb.Request) -> NoReturn:
        """The old address of the page of a behaviour (its kind and class)."""
        behaviour_str = f"{request.match_info['behaviour_type']}/{request.match_info['behaviour_class']}"
        behaviour = self._get_behaviour(behaviour_str)
        raise aioweb.HTTPFound(f"/spade/behaviours/{behaviour.id}/")

    @with_template("internal_tpl_agent.html")
    async def get_agent(self, request: aioweb.Request) -> dict[str, Any]:
        agent_jid = str(JID(request.match_info["agentjid"]).bare)
        if "@" not in agent_jid:  # agents have a name: e.g. a GET of an action
            raise aioweb.HTTPNotFound(text=f"Agent {agent_jid} not found")
        return {"page": "contact", "boot": {"jid": agent_jid}, "ajid": agent_jid}

    # Actions of the forms (the pages use the API)

    @with_template("internal_tpl_index.html")
    async def stop_agent(self, request: aioweb.Request) -> dict[str, Any]:
        return {"page": "index", "boot": {"stopping": True}, "stopping": True}

    async def stop_now(self, request: aioweb.Request) -> aioweb.Response:
        logger.warning("Stopping agent from web interface.")
        # stop() waits for the web server to finish its requests (this one too):
        # it is run apart, after answering
        self.agent.submit(self.agent.stop())
        return aioweb.json_response({})

    async def kill_behaviour(self, request: aioweb.Request) -> NoReturn:
        behaviour_str = f"{request.match_info['behaviour_type']}/{request.match_info['behaviour_class']}"
        behaviour = self._get_behaviour(behaviour_str)
        behaviour.kill()
        raise aioweb.HTTPFound("/spade")

    async def unsubscribe_agent(self, request: aioweb.Request) -> NoReturn:
        try:
            agent_jid = request.match_info["agentjid"]
            self.agent.presence.unsubscribe(str(JID(agent_jid).bare))
        except Exception as e:
            logger.error(e)
        raise aioweb.HTTPFound("/spade")

    async def send_agent(self, request: aioweb.Request) -> NoReturn:
        agent_jid = request.match_info["agentjid"]
        form = await request.post()
        body = str(form["message"])
        logger.info("Sending message to {}: {}".format(agent_jid, body))
        msg = Message(to=agent_jid, sender=str(self.agent.jid), body=body)
        await self.agent.send(msg)
        raise aioweb.HTTPFound("/spade/agent/{agentjid}/".format(agentjid=agent_jid))
