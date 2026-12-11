"""
The optional access token of a web interface. With a token, the pages of SPADE need
it: in the web interface of an agent, every request under ``/spade`` (pages, API and
extensions); in the view of the whole process, every request. The pages of the
application of the agent (its own routes, outside ``/spade``) stay public: a
controller that wants the token too checks it with ``agent.web.auth.allowed(request)``.

The browser sends it in a cookie, set by the login page (or by opening the address
with ``?token=...``, which the server prints when it starts). Other programs send it
in the header ``Authorization: Bearer <token>``.
"""

import hmac
import os
import secrets
from collections.abc import Awaitable, Callable
from html import escape
from urllib.parse import urlencode

from aiohttp import web as aioweb

# the variable of the environment with the token of the web interfaces
TOKEN_ENV = "SPADE_WEB_TOKEN"

LOGIN_PATH = "/spade/login"

Handler = Callable[[aioweb.Request], Awaitable[aioweb.StreamResponse]]


def resolve_token(token: str | bool | None) -> str | None:
    """
    The token of a web interface: ``token`` itself, a new random one if it is True,
    none if it is False, or the variable ``SPADE_WEB_TOKEN`` if it is None.
    """
    if token is True:
        return secrets.token_urlsafe(18)
    if token is False:
        return None
    if token is None:
        token = os.environ.get(TOKEN_ENV) or None
    if token is not None and not str(token).strip():
        raise ValueError("The token of the web interface cannot be empty")
    return str(token) if token is not None else None


def cookie_name(port: int | None) -> str:
    # the cookies of a host are shared by its ports: each server has its own
    return f"spade_token_{port}" if port else "spade_token"


def _matches(given: str | None, token: str) -> bool:
    return given is not None and hmac.compare_digest(given.encode(), token.encode())


def _wants_html(request: aioweb.Request) -> bool:
    if request.method != "GET":
        return False
    if request.path.startswith(("/spade/api/", "/api/")):
        return False
    return "text/html" in request.headers.get("Accept", "")


def _safe_next(value: str | None, home: str = "/spade/") -> str:
    # only a path of this server (not //other.site/)
    if not value or not value.startswith("/") or value.startswith("//"):
        return home
    return value


LOGIN_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>SPADE — sign in</title>
<link rel="icon" href="/spade/static/favicon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/spade/static/spade.css">
<script>
document.documentElement.dataset.theme = localStorage.getItem("spade-theme") ||
  (matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
</script>
</head>
<body class="login-page">
<form class="card login" method="post" action="{action}">
  <div class="card-body">
    <div class="brand"><svg class="logo" aria-hidden="true"><use href="/spade/static/icons.svg#logo"/></svg><span>SPADE</span></div>
    <p class="muted">{title} needs its access token.</p>
    {error}
    <input type="hidden" name="next" value="{next}">
    <label class="field"><span>Token</span>
      <input class="input" type="password" name="token" autocomplete="current-password" autofocus required>
    </label>
    <button class="btn primary block" type="submit">Sign in</button>
  </div>
</form>
</body>
</html>
"""


class TokenAuth:
    """
    The middleware that checks the token of a web interface (if it has one), and its
    login page (``/spade/login``).

    With ``prefix`` (e.g. ``"/spade"``), only the paths under it need the token; without
    it, every path.
    """

    __slots__ = ("token", "port", "title", "generated", "home", "prefix")

    def __init__(
        self, title: str = "This web interface", prefix: str | None = None
    ) -> None:
        self.token: str | None = None
        self.port: int | None = None
        self.title = title
        self.generated = False  # whether the token is a random one
        self.home = "/spade/"  # the page shown after signing in
        self.prefix = prefix.rstrip("/") if prefix else None

    def protects(self, path: str) -> bool:
        """Whether the requests to ``path`` need the token (if there is one)."""
        prefix = self.prefix
        return prefix is None or path == prefix or path.startswith(prefix + "/")

    def configure(self, token: str | bool | None, port: int | None) -> None:
        """Sets the token (see ``resolve_token()``) of the server listening on ``port``."""
        self.token = resolve_token(token)
        self.generated = token is True
        self.port = port

    @property
    def cookie(self) -> str:
        return cookie_name(self.port)

    def allowed(self, request: aioweb.Request) -> bool:
        """Whether a request has the token (or no token is needed)."""
        token = self.token
        if token is None:
            return True
        header = request.headers.get("Authorization", "")
        if header.lower().startswith("bearer ") and _matches(header[7:].strip(), token):
            return True
        return _matches(request.cookies.get(self.cookie), token)

    def _set_cookie(self, response: aioweb.StreamResponse) -> None:
        assert self.token is not None
        response.set_cookie(
            self.cookie, self.token, httponly=True, samesite="Strict", path="/"
        )

    @aioweb.middleware
    async def middleware(
        self, request: aioweb.Request, handler: Handler
    ) -> aioweb.StreamResponse:
        if self.token is None or not self.protects(request.path):
            return await handler(request)
        if request.path == LOGIN_PATH:
            return await self.login(request)
        if request.path.startswith("/spade/static/"):
            return await handler(request)  # the styles of the login page
        given = request.query.get("token")
        if given is not None and request.method == "GET":
            # an address with the token (e.g. the one printed): it is kept in a
            # cookie, and removed from the address (and from the history)
            query = {k: v for k, v in request.query.items() if k != "token"}
            location = request.path + ("?" + urlencode(query) if query else "")
            if not _matches(given, self.token):
                return self.login_page(
                    request, error=True, status=401, next_page=location
                )
            response = aioweb.HTTPFound(location)
            self._set_cookie(response)
            raise response
        if self.allowed(request):
            return await handler(request)
        if _wants_html(request):
            return self.login_page(request, status=401)
        return aioweb.json_response(
            {"error": "The token of the web interface is required"},
            status=401,
            headers={"WWW-Authenticate": 'Bearer realm="SPADE"'},
        )

    def login_page(
        self,
        request: aioweb.Request,
        error: bool = False,
        status: int = 200,
        next_page: str | None = None,
    ) -> aioweb.Response:
        if next_page is None:
            next_page = (
                request.query.get("next")
                if request.path == LOGIN_PATH
                else request.path_qs
            )
        text = LOGIN_PAGE.format(
            action=LOGIN_PATH,
            title=escape(self.title),
            next=escape(_safe_next(next_page, self.home)),
            error='<p class="login-error">Wrong token.</p>' if error else "",
        )
        return aioweb.Response(text=text, content_type="text/html", status=status)

    async def login(self, request: aioweb.Request) -> aioweb.StreamResponse:
        if request.method != "POST":
            return self.login_page(request)
        form = await request.post()
        next_page = _safe_next(str(form.get("next") or ""), self.home)
        assert self.token is not None
        if not _matches(str(form.get("token") or ""), self.token):
            return self.login_page(request, error=True, status=401, next_page=next_page)
        response = aioweb.HTTPFound(next_page)
        self._set_cookie(response)
        raise response


def is_local(hostname: str | None) -> bool:
    """Whether a web server listening on ``hostname`` is only reachable from this host."""
    return hostname in (None, "", "localhost", "127.0.0.1", "::1")
