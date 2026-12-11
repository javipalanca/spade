"""The web server of an agent: the facade of the web interface of SPADE."""

import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, cast

import jinja2
from aiohttp import web as aioweb
from aiohttp.web_runner import AppRunner

from ..behaviour import Behaviour
from .auth import TokenAuth, is_local
from .dashboard import AgentDashboard
from .extensions import WebExtension
from .rendering import WEBAPP_KEY, Handler, TemplateRenderer, with_json, with_template

if TYPE_CHECKING:
    from ..agent import Agent

logger = logging.getLogger("spade.Web")


def unused_port(hostname: str) -> int:
    """Return a port that is unused on the current host."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind((hostname, 0))
        return s.getsockname()[1]


class WebApp(object):
    """
    The web interface of an agent: its web server (``start()``, ``stop()``), its
    pages (``dashboard``), its templates (``renderer``) and the routes added by the
    developer (``add_get()``, ``add_post()``).
    """

    __slots__ = (
        "agent",
        "app",
        "renderer",
        "dashboard",
        "server",
        "hostname",
        "port",
        "runner",
        "auth",
        "_start_task",
    )

    def __init__(self, agent: "Agent") -> None:
        self.agent = agent
        self.auth = TokenAuth(f"The agent {agent.jid.bare}", prefix="/spade")
        self.app = aioweb.Application(middlewares=[self.auth.middleware])
        self.app[WEBAPP_KEY] = self
        self.renderer = TemplateRenderer(globals={"app": self.app})
        self.dashboard = AgentDashboard(agent)
        self.server: aioweb.TCPSite | None = None
        self.hostname: str | None = None
        self.port: int | None = None
        self.runner: AppRunner | None = None
        self._start_task: asyncio.Task[None] | None = None

    @property
    def env(self) -> jinja2.Environment:
        """The Jinja2 environment of the templates."""
        return self.renderer.env

    # Server

    def start(
        self,
        hostname: str | None = None,
        port: int | None = None,
        templates_path: str | None = None,
        token: str | bool | None = None,
        log_level: int | str | None = None,
        trace_url: str | None = None,
    ) -> asyncio.Task[None]:
        """
        Starts the web interface.

        Args:
          hostname (str, optional): host name to listen from. (Default value = None)
          port (int, optional): port to listen from. (Default value = None)
          templates_path (str, optional): path to look for templates. (Default value = None)
          token (str or bool, optional): the access token of the pages of the agent,
            under ``/spade`` (``True``: a random one, printed in the log with the
            address of the web interface). The routes of the application of the agent
            (outside ``/spade``) stay public. By default, the variable of the
            environment ``SPADE_WEB_TOKEN``, or none.
          log_level (int or str, optional): the lowest level of the logs shown live
            (see ``spade.logs.install()``).
          trace_url (str, optional): the address of a trace in the tool that shows
            them (Jaeger, Tempo, Langfuse...), with ``{trace_id}``, e.g.
            ``"http://localhost:16686/trace/{trace_id}"``: the messages with a trace
            (see ``spade.otel``) link to it. By default, the variable of the
            environment ``SPADE_TRACE_URL``.

        """
        from .. import logs

        self.hostname = hostname if hostname else "localhost"
        if port:
            self.port = port
        elif not self.port:
            self.port = unused_port(self.hostname)
        if templates_path:
            self.add_template_path(templates_path)
        self.auth.configure(token, self.port)
        if trace_url is not None:
            self.dashboard.trace_url = trace_url
        if self.auth.token is None and not is_local(self.hostname):
            logger.warning(
                "The web interface of %s listens on %s without a token: anyone who "
                "can reach it can control the agent (use token=...)",
                self.agent.jid,
                self.hostname,
            )
        logs.install(log_level)
        self.setup_routes()
        self.runner = aioweb.AppRunner(self.app)
        self._start_task = self.agent.submit(
            self._listen(self.runner, self.hostname, self.port)
        )
        return self._start_task

    async def _listen(self, runner: AppRunner, hostname: str, port: int) -> None:
        """Listens to the http requests and sends them to the aiohttp application."""
        await runner.setup()
        self.server = aioweb.TCPSite(runner, hostname, port)
        await self.server.start()
        if self.auth.generated:
            # nobody else knows the random token: it is printed (as a warning)
            logger.warning(
                "Web interface of %s: http://%s:%s/spade/?token=%s",
                self.agent.jid.bare,
                hostname,
                port,
                self.auth.token,
            )
        else:
            logger.info("Serving on http://%s:%s/", hostname, port)

    async def stop(self) -> None:
        """Stops the web server (if it was started), after its current requests."""
        runner = self.runner
        if runner is None:
            return
        # stopped right after start(): the server must not start later
        await self._wait_started()
        # the streams of events would keep their requests open
        self.dashboard.api.close_streams()
        await runner.cleanup()

    async def _wait_started(self, timeout: float = 5.0) -> None:
        """Waits for the server to finish starting, so that it can be stopped."""
        task = self._start_task
        if task is not None and not task.done():
            await asyncio.wait([task], timeout=timeout)

    def is_started(self) -> bool:
        return self.runner is not None

    def setup_routes(self) -> None:
        """Adds the routes of the pages of the agent (under /spade)."""
        self.dashboard.register(self.app.router)

    # Templates and pages

    def add_template_path(self, templates_path: str) -> None:
        """Adds a directory of templates, which is looked up before the others."""
        self.renderer.add_path(templates_path)

    def add_menu_entry(self, name: str, url: str, icon: str = "fa fa-circle") -> None:
        """
        Adds a new entry to the menu.

        Args:
          name (str): name of the entry
          url (str): url to be redirected to
          icon (str): icon to be displayed (Default value = "fa fa-circle")

        """
        self.dashboard.add_menu_entry(name, url, icon)

    def add_extension(self, extension: WebExtension) -> None:
        """
        Adds an extension (e.g. of a plugin) to the web interface: its page, its menu
        entry, its JSON API and its panels. Add it before starting the web server.
        """
        self.dashboard.add_extension(extension)

    def find_behaviour(self, behaviour_str: str) -> Behaviour | None:
        """The behaviour of the agent whose ``str()`` is ``behaviour_str`` (if any)."""
        return self.dashboard.find_behaviour(behaviour_str)

    async def render(
        self, template_name: str, request: aioweb.Request, context: Mapping[str, Any]
    ) -> aioweb.Response:
        """
        Renders a template with the context of a controller, which is added to the
        context of every page (the agent, its menu and its last messages, the request).
        """
        try:
            page = self.renderer.get_template(template_name)
        except jinja2.TemplateNotFound as e:
            text = f"Template '{template_name}' not found"
            raise aioweb.HTTPInternalServerError(reason=text, text=text) from e
        if not isinstance(context, Mapping):
            text = f"The controller must return a dict, not {type(context).__name__}"
            raise aioweb.HTTPInternalServerError(reason=text, text=text)
        full_context = {
            **(await self.dashboard.page_context(request)),
            "request": request,
            **context,
        }
        text = page.render(full_context)
        return aioweb.Response(text=text, content_type="text/html")

    # Routes of the developer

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
        self.app.router.add_get(
            path, self._prepare_controller(controller, template, raw)
        )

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
        self.app.router.add_post(
            path, self._prepare_controller(controller, template, raw)
        )

    def add_static(self, prefix: str, path: "str | os.PathLike[str]") -> None:
        """
        Serves the files of a directory (styles, scripts, images...) under a path.

        ``add_static("/static", "static")`` serves ``static/app.css`` at
        ``/static/app.css``. Like the routes, add it before starting the web server.

        Args:
          prefix (str): the path where the files are served (not under ``/spade``)
          path (str or os.PathLike): the directory of the files

        """
        prefix = prefix.rstrip("/")
        if not prefix:
            # it would take every path, the pages of the application and of the agent
            raise ValueError('Serve the files under a path, e.g. "/static"')
        if prefix == "/spade" or prefix.startswith("/spade/"):
            raise ValueError("/spade is the path of the pages of the agent")
        self.app.router.add_static(prefix, path)

    @staticmethod
    def _prepare_controller(
        controller: Callable[[aioweb.Request], Awaitable[Any]],
        template: str | None,
        raw: bool,
    ) -> Handler:
        """
        The handler of a controller: the controller itself (if it returns the
        response, ``raw``), or the controller whose result is rendered with a
        template or sent as JSON (if ``template`` is None).
        """
        if raw:
            return cast(Handler, controller)
        if template:
            return with_template(template)(controller)
        return with_json(controller)
