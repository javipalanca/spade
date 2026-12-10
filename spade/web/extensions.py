"""
Extensions of the web interface of an agent: the pages, JSON endpoints, panels and
events that a plugin (e.g. BDI or LLM agents) adds to the pages of the agent.
"""

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web as aioweb

if TYPE_CHECKING:
    from ..agent import Agent

NAME = re.compile(r"^[a-z][a-z0-9_-]*$")


class WebExtension:
    """
    An extension of the web interface of an agent, added with
    ``agent.web.add_extension(extension)`` before the web server starts.

    An extension has:

    - a ``name`` (lowercase letters, digits, ``-`` and ``_``), its ``title`` and
      ``icon`` (the name of an icon of SPADE) in the menu;
    - optionally a ``static_path``: a directory served at
      ``/spade/ext/<name>/static/``;
    - optionally a ``module``: a JavaScript module (a path in ``static_path``) that
      every page of the agent imports. It can export ``setup(spade)``, to describe its
      events and add panels to the pages of SPADE, and ``Page``, the component of its
      own page, ``/spade/ext/<name>/``, shown in the menu (with ``page=True``);
    - the routes of its JSON API, added by ``routes(router)``: override it;
    - a ``version``, which changes the URL of its module when it changes (so browsers
      do not use an old copy).

    The module imports the user interface of SPADE from ``spade/``, e.g.
    ``import { html, useResource } from "spade/lib.js"``.
    """

    def __init__(
        self,
        name: str,
        title: str,
        icon: str = "dot",
        static_path: str | Path | None = None,
        module: str | None = None,
        page: bool = True,
        version: str | None = None,
    ) -> None:
        if not NAME.match(name):
            raise ValueError(
                f"Invalid extension name {name!r}: use lowercase letters, digits, "
                "'-' and '_'"
            )
        if module is not None and static_path is None:
            raise ValueError("An extension with a module needs a static_path")
        self.name = name
        self.title = title
        self.icon = icon
        self.static_path = Path(static_path) if static_path is not None else None
        self.module = module
        self.page = page and module is not None
        self.version = version
        self.agent: "Agent | None" = None

    @property
    def url(self) -> str:
        """The path of the page of the extension."""
        return f"/spade/ext/{self.name}/"

    @property
    def static_url(self) -> str:
        """The path where the files of ``static_path`` are served."""
        return f"/spade/ext/{self.name}/static"

    def attach(self, agent: "Agent") -> None:
        """Called when the extension is added to the web interface of ``agent``."""
        self.agent = agent

    def routes(self, router: aioweb.UrlDispatcher) -> None:
        """
        Adds the routes of the extension (e.g. its JSON API, under
        ``/spade/api/<name>``). Override it.
        """

    def describe(self) -> dict[str, Any]:
        """What the pages need to know about the extension."""
        module = None
        if self.module is not None:
            module = f"{self.static_url}/{self.module}"
            if self.version:
                module += f"?v={self.version}"
        return {
            "name": self.name,
            "title": self.title,
            "icon": self.icon,
            "url": self.url if self.page else None,
            "module": module,
        }

    def __repr__(self) -> str:
        return f"<{type(self).__name__} {self.name}>"
