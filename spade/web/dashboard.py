"""The web interface of SPADE: the pages of an agent under /spade."""

import datetime
import logging
from typing import TYPE_CHECKING, Any, NoReturn

import timeago
from aiohttp import web as aioweb
from slixmpp import JID

from ..behaviour import Behaviour
from ..message import Message
from ..presence import ContactNotFound, PresenceNotFound, PresenceShow
from .rendering import with_template

if TYPE_CHECKING:
    from ..agent import Agent

logger = logging.getLogger("spade.Web")


class AgentDashboard:
    """
    The pages of the web interface of an agent (its contacts, behaviours and
    messages), its menu, and the context of every page (``page_context()``).
    """

    __slots__ = ("agent", "menu_entries")

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.menu_entries: dict[str, tuple[str, str]] = {}  # name: (url, icon)

    def register(self, router: aioweb.UrlDispatcher) -> None:
        """Adds the routes of the pages of the agent to an aiohttp router."""
        router.add_get("/spade", self.index)
        router.add_get("/spade/", self.index)
        # the actions that change the agent are POST requests: a link, a crawler
        # or a page of another site cannot run them with a GET
        router.add_post("/spade/stop", self.stop_agent)
        router.add_post("/spade/stop/now/", self.stop_now)
        router.add_get("/spade/messages/", self.get_messages)
        router.add_get(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/", self.get_behaviour
        )
        router.add_post(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/kill/",
            self.kill_behaviour,
        )
        router.add_get("/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/", self.get_agent)
        router.add_post(
            "/spade/agent/unsubscribe/{agentjid:[^/]+(?:/[^/]+)?}/",
            self.unsubscribe_agent,
        )
        router.add_post(
            "/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/send/", self.send_agent
        )

    def add_menu_entry(self, name: str, url: str, icon: str = "fa fa-circle") -> None:
        """Adds a new entry to the menu (or changes the one with that name)."""
        self.menu_entries[name] = (url, icon)

    @staticmethod
    def timeago(date: datetime.datetime) -> str:
        return timeago.format(date, datetime.datetime.now())

    async def page_context(self, request: aioweb.Request) -> dict[str, Any]:
        """The variables of every page: the agent, its menu and its last messages."""
        messages = [
            (self.timeago(m[0]), m[1]) for m in self.agent.traces.received(limit=5)
        ]
        return {
            "agent": self.agent,
            "messages": messages,
            "menu": self.menu_entries,
            "active": request.path,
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

    # Controllers

    @with_template("internal_tpl_index.html")
    async def index(self, request: aioweb.Request) -> dict[str, Any]:
        contacts: list[dict[str, Any]] = []
        for jid, c in self.agent.presence.get_contacts().items():
            # a contact may have sent no presence yet (e.g. it is offline)
            presence = c.current_presence
            first = next(iter(c.resources.values()), None)
            contacts.append(
                {
                    "jid": jid,
                    "avatar": self.agent.build_avatar_url(jid),
                    "available": c.is_available(),
                    "show": presence.show if presence else PresenceShow.NONE,
                    "resources": c.resources,
                    "resource0": (
                        (first.show, first.status, first.priority)
                        if first
                        else (PresenceShow.NONE, None, 0)
                    ),
                }
            )
        return {"contacts": contacts}

    @with_template("internal_tpl_index.html")
    async def stop_agent(self, request: aioweb.Request) -> dict[str, Any]:
        return {"stopping": True}

    async def stop_now(self, request: aioweb.Request) -> aioweb.Response:
        logger.warning("Stopping agent from web interface.")
        # stop() waits for the web server to finish its requests (this one too):
        # it is run apart, after answering
        self.agent.submit(self.agent.stop())
        return aioweb.json_response({})

    @with_template("internal_tpl_messages.html")
    async def get_messages(self, request: aioweb.Request) -> dict[str, Any]:
        messages = [(self.timeago(m[0]), m[1]) for m in self.agent.traces.received()]
        return {"messages": messages}

    @with_template("internal_tpl_behaviour.html")
    async def get_behaviour(self, request: aioweb.Request) -> dict[str, Any]:
        behaviour_str = f"{request.match_info['behaviour_type']}/{request.match_info['behaviour_class']}"
        behaviour = self._get_behaviour(behaviour_str)
        messages = [
            (self.timeago(m[0]), m[1])
            for m in self.agent.traces.filter(category=behaviour_str)
        ]
        return {"behaviour": behaviour, "bmessages": messages}

    async def kill_behaviour(self, request: aioweb.Request) -> NoReturn:
        behaviour_str = f"{request.match_info['behaviour_type']}/{request.match_info['behaviour_class']}"
        behaviour = self._get_behaviour(behaviour_str)
        behaviour.kill()
        raise aioweb.HTTPFound("/spade")

    @with_template("internal_tpl_agent.html")
    async def get_agent(self, request: aioweb.Request) -> dict[str, Any]:
        agent_jid = request.match_info["agentjid"]
        agent_messages = [
            (self.timeago(m[0]), m[1]) for m in self.agent.traces.filter(to=agent_jid)
        ]
        try:
            c = self.agent.presence.get_contact(JID(agent_jid))
            if c.get_presence().show is not None:
                contact = {"show": c.get_presence().show.value}
            else:
                contact = {"show": PresenceShow.NONE.value}
        except ContactNotFound:
            # raise 404
            raise aioweb.HTTPNotFound()
        except PresenceNotFound:
            contact = {"show": PresenceShow.NONE.value}

        except Exception as e:
            logger.error(e)
            raise e

        return {"amessages": agent_messages, "ajid": agent_jid, "contact": contact}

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
        slixmpp_msg = msg.prepare(self.agent.client)
        self.agent.client.send(slixmpp_msg)
        msg.sent = True
        self.agent.traces.append(msg)
        raise aioweb.HTTPFound("/spade/agent/{agentjid}/".format(agentjid=agent_jid))
