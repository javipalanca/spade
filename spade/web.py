import asyncio
import datetime
import functools
import logging
import socket
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, NoReturn, ParamSpec, cast

import jinja2
import timeago
from aiohttp import web as aioweb
from aiohttp.web_runner import AppRunner
from slixmpp import JID

from .behaviour import CyclicBehaviour
from .message import Message
from .presence import PresenceShow, ContactNotFound, PresenceNotFound

if TYPE_CHECKING:
    from .agent import Agent

logger = logging.getLogger("spade.Web")

P = ParamSpec("P")
# a request handler of aiohttp
Handler = Callable[[aioweb.Request], Awaitable[aioweb.StreamResponse]]

# the WebApp of an aiohttp application, to render the templates of its controllers
WEBAPP_KEY: aioweb.AppKey["WebApp"] = aioweb.AppKey("spade_webapp")


def with_template(
    template_name: str,
) -> Callable[
    [Callable[P, Awaitable[Any]]], Callable[P, Awaitable[aioweb.StreamResponse]]
]:
    """
    Decorates a controller of the web interface: the dict it returns is rendered
    with the template ``template_name`` (an aiohttp response is returned as is).
    """

    def decorator(
        controller: Callable[P, Awaitable[Any]],
    ) -> Callable[P, Awaitable[aioweb.StreamResponse]]:
        @functools.wraps(controller)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> aioweb.StreamResponse:
            # controller(request) or method(self, request)
            request = cast(aioweb.Request, args[-1])
            context = await controller(*args, **kwargs)
            if isinstance(context, aioweb.StreamResponse):
                return context
            webapp = request.config_dict[WEBAPP_KEY]
            return await webapp.render(template_name, request, context)

        return wrapper

    return decorator


def unused_port(hostname: str) -> int:
    """Return a port that is unused on the current host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((hostname, 0))
        return s.getsockname()[1]


async def start_server_in_loop(
    runner: AppRunner, hostname: str, port: int, agent: "Agent"
) -> None:
    """
    Listens to http requests and sends them to the webapp.

    Args:
        runner (AppRunner): AppRunner to process the http requests
        hostname (str): host name to listen from.
        port (int): port to listen from.
        agent (spade.agent.Agent): agent that owns the web app.
    """
    await runner.setup()
    agent.web.server = aioweb.TCPSite(runner, hostname, port)
    await agent.web.server.start()
    logger.info("Serving on http://%s:%s/", hostname, port)


class WebApp(object):
    """Module to handle agent's web interface"""

    __slots__ = (
        "agent",
        "server",
        "hostname",
        "port",
        "runner",
        "app",
        "loaders",
        "env",
        "menu_entries",
        "_start_task",
    )

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.server: aioweb.TCPSite | None = None
        self.hostname: str | None = None
        self.port: int | None = None
        self.runner: AppRunner | None = None
        self.app = aioweb.Application()
        self.app[WEBAPP_KEY] = self
        internal_loader = jinja2.PackageLoader(
            "spade", package_path="templates", encoding="utf-8"
        )
        cwd_loader = jinja2.FileSystemLoader(".")
        self.loaders: list[jinja2.BaseLoader] = [internal_loader, cwd_loader]
        self.env = jinja2.Environment(
            loader=jinja2.ChoiceLoader(self.loaders),
            extensions=["jinja2_time.TimeExtension"],
            autoescape=True,
        )
        self.env.globals["app"] = self.app
        self.menu_entries: dict[str, tuple[str, str]] = {}  # name: (url, icon)
        self._start_task: asyncio.Task[None] | None = None

    def start(
        self,
        hostname: str | None = None,
        port: int | None = None,
        templates_path: str | None = None,
    ) -> asyncio.Task[None]:
        """
        Starts the web interface.

        Args:
          hostname (str, optional): host name to listen from. (Default value = None)
          port (int, optional): port to listen from. (Default value = None)
          templates_path (str, optional): path to look for templates. (Default value = None)

        """
        self.hostname = hostname if hostname else "localhost"
        if port:
            self.port = port
        elif not self.port:
            self.port = unused_port(self.hostname)
        listening_port: int = self.port
        if templates_path:
            self.loaders.insert(0, jinja2.FileSystemLoader(templates_path))
            self._set_loaders()
        self.setup_routes()
        self.runner = aioweb.AppRunner(self.app)
        self._start_task = self.agent.submit(
            start_server_in_loop(self.runner, self.hostname, listening_port, self.agent)
        )
        return self._start_task

    async def _wait_started(self, timeout: float = 5.0) -> None:
        """Waits for the server to finish starting, so that it can be stopped."""
        task = self._start_task
        if task is not None and not task.done():
            await asyncio.wait([task], timeout=timeout)

    def add_template_path(self, templates_path: str) -> None:
        self.loaders.insert(0, jinja2.FileSystemLoader(templates_path))
        self._set_loaders()

    def is_started(self) -> bool:
        return self.runner is not None

    def _set_loaders(self) -> None:
        self.env.loader = jinja2.ChoiceLoader(self.loaders)

    async def render(
        self, template_name: str, request: aioweb.Request, context: Mapping[str, Any]
    ) -> aioweb.Response:
        """
        Renders a template with the context of a controller, which is added to the
        context of every page (the agent, its menu and its last messages, the request).
        """
        try:
            page = self.env.get_template(template_name)
        except jinja2.TemplateNotFound as e:
            text = f"Template '{template_name}' not found"
            raise aioweb.HTTPInternalServerError(reason=text, text=text) from e
        if not isinstance(context, Mapping):
            text = f"The controller must return a dict, not {type(context).__name__}"
            raise aioweb.HTTPInternalServerError(reason=text, text=text)
        full_context = {
            **(await self.agent_processor(request)),
            "request": request,
            **context,
        }
        return aioweb.Response(text=page.render(full_context), content_type="text/html")

    def setup_routes(self) -> None:
        self.app.router.add_get("/spade", self.index)
        self.app.router.add_get("/spade/", self.index)
        # the actions that change the agent are POST requests: a link, a crawler
        # or a page of another site cannot run them with a GET
        self.app.router.add_post("/spade/stop", self.stop_agent)
        self.app.router.add_post("/spade/stop/now/", self.stop_now)
        self.app.router.add_get("/spade/messages/", self.get_messages)
        self.app.router.add_get(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/", self.get_behaviour
        )
        self.app.router.add_post(
            "/spade/behaviour/{behaviour_type}/{behaviour_class}/kill/",
            self.kill_behaviour,
        )

        self.app.router.add_get(
            "/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/", self.get_agent
        )
        self.app.router.add_post(
            "/spade/agent/unsubscribe/{agentjid:[^/]+(?:/[^/]+)?}/",
            self.unsubscribe_agent,
        )
        self.app.router.add_post(
            "/spade/agent/{agentjid:[^/]+(?:/[^/]+)?}/send/", self.send_agent
        )

    def add_menu_entry(self, name: str, url: str, icon: str = "fa fa-circle") -> None:
        """
        Adds a new entry to the menu.

        Args:
          name (str): name of the entry
          url (str): url to be redirected to
          icon (str): icon to be displayed (Default value = "fa fa-circle")

        """
        self.menu_entries[name] = (url, icon)

    def add_get(
        self,
        path: str,
        controller: Callable[[aioweb.Request], Awaitable[Any]],
        template: str | None,
        raw: bool = False,
    ) -> None:
        """
        Setup a route of type GET

        Args:
          path (str): URL to listen to
          controller (coroutine): the coroutine to handle the request
          template (str): the template to render the response or None if it is a JSON response
          raw (bool): indicates if post-processing (jinja, json, etc) is needed or not

        """
        if raw:  # it returns the response itself
            fn = cast(Handler, controller)
        else:
            fn = self._prepare_controller(controller, template)
        self.app.router.add_get(path, fn)

    def add_post(
        self,
        path: str,
        controller: Callable[[aioweb.Request], Awaitable[Any]],
        template: str | None,
        raw: bool = False,
    ) -> None:
        """
        Setup a route of type POST

        Args:
          path (str): URL to listen to
          controller (coroutine): the coroutine to handle the request
          template (str): the template to render the response or None if it is a JSON response
          raw (bool): indicates if post-processing (jinja, json, etc) is needed or not

        """
        if raw:  # it returns the response itself
            fn = cast(Handler, controller)
        else:
            fn = self._prepare_controller(controller, template)
        self.app.router.add_post(path, fn)

    def _prepare_controller(
        self,
        controller: Callable[[aioweb.Request], Awaitable[Any]],
        template: str | None,
    ) -> Handler:
        """
        Wraps the controller wether to render a jinja template or to return a json response (if template is None)
        Args:
            controller (coroutine): the coroutine to be wrapped
            template (str): the name of the template or None

        Returns:
            coroutine: a wrapped coroutine of the controller
        """
        if template:
            return with_template(template)(controller)
        return self._parse_json_response(controller)

    @staticmethod
    def _parse_json_response(
        func: Callable[P, Awaitable[Any]],
    ) -> Callable[P, Awaitable[aioweb.Response]]:
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> aioweb.Response:
            result = await func(*args, **kwargs)
            return aioweb.json_response(data=result, content_type="application/json")

        return wrapper

    @staticmethod
    def timeago(date: datetime.datetime) -> str:
        return timeago.format(date, datetime.datetime.now())

    async def agent_processor(self, request: aioweb.Request) -> dict[str, Any]:
        messages = [
            (self.timeago(m[0]), m[1]) for m in self.agent.traces.received(limit=5)
        ]
        return {
            "agent": self.agent,
            "messages": messages,
            "menu": self.menu_entries,
            "active": request.path,
        }

    # Default controllers for agent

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

    def _get_behaviour(self, behaviour_str: str) -> CyclicBehaviour:
        behaviour = self.find_behaviour(behaviour_str)
        if behaviour is None:
            raise aioweb.HTTPNotFound(text=f"Behaviour {behaviour_str} not found")
        return behaviour

    def find_behaviour(self, behaviour_str: str) -> CyclicBehaviour | None:
        behav = None
        for behaviour in self.agent.behaviours:
            if str(behaviour) == behaviour_str:
                behav = behaviour
                break
        return behav
