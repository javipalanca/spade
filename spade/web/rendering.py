"""Rendering of the web interface: Jinja2 templates and JSON responses."""

import functools
from collections.abc import Awaitable, Callable, Mapping
from typing import TYPE_CHECKING, Any, ParamSpec, cast

import jinja2
from aiohttp import web as aioweb

if TYPE_CHECKING:
    from .app import WebApp

P = ParamSpec("P")

# a request handler of aiohttp
Handler = Callable[[aioweb.Request], Awaitable[aioweb.StreamResponse]]

# the WebApp of an aiohttp application, to render the templates of its controllers
WEBAPP_KEY: aioweb.AppKey["WebApp"] = aioweb.AppKey("spade_webapp")


class TemplateRenderer:
    """
    The Jinja2 templates of the web interface: the templates of SPADE, the ones of the
    current directory and the ones of the paths added with ``add_path()`` (which are
    looked up first). The values are escaped (autoescape).
    """

    __slots__ = ("loaders", "env")

    def __init__(self, globals: Mapping[str, Any] | None = None) -> None:
        """
        Args:
            globals (dict, optional): variables available in every template
        """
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
        if globals:
            self.env.globals.update(globals)

    def add_path(self, templates_path: str) -> None:
        """Adds a directory of templates, which is looked up before the others."""
        self.loaders.insert(0, jinja2.FileSystemLoader(templates_path))
        self.env.loader = jinja2.ChoiceLoader(self.loaders)

    def get_template(self, template_name: str) -> jinja2.Template:
        """
        The template with that name.

        Raises:
            jinja2.TemplateNotFound: if there is no template with that name
        """
        return self.env.get_template(template_name)

    def render(self, template_name: str, context: Mapping[str, Any]) -> str:
        """
        Renders a template.

        Raises:
            jinja2.TemplateNotFound: if there is no template with that name
        """
        return self.get_template(template_name).render(context)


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


def with_json(
    controller: Callable[P, Awaitable[Any]],
) -> Callable[P, Awaitable[aioweb.Response]]:
    """Decorates a controller of the web interface: what it returns is sent as JSON."""

    @functools.wraps(controller)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> aioweb.Response:
        result = await controller(*args, **kwargs)
        return aioweb.json_response(data=result, content_type="application/json")

    return wrapper
