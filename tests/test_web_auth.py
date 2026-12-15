import os
from unittest.mock import AsyncMock, patch

import pytest

from spade.web.auth import TOKEN_ENV, is_local, resolve_token

from .factories import MockedPresenceAgentFactory


@pytest.fixture(autouse=True)
def no_xmpp_send():
    with patch("spade.container.Container.send", new=AsyncMock()):
        yield


async def _client(aiohttp_client, token):
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    agent.web.auth.configure(token, 4321)
    agent.web.setup_routes()
    return agent, await aiohttp_client(agent.web.app)


def test_resolve_token(monkeypatch):
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    assert resolve_token(None) is None
    assert resolve_token(False) is None
    assert resolve_token("abc") == "abc"
    assert len(resolve_token(True)) >= 20
    assert resolve_token(True) != resolve_token(True)
    monkeypatch.setenv(TOKEN_ENV, "from-env")
    assert resolve_token(None) == "from-env"
    with pytest.raises(ValueError):
        resolve_token("  ")


def test_is_local():
    assert is_local("localhost") and is_local("127.0.0.1") and is_local(None)
    assert not is_local("0.0.0.0")


async def test_without_token_everything_is_open(aiohttp_client):
    agent, client = await _client(aiohttp_client, None)
    assert (await client.get("/spade/api/agent")).status == 200
    await agent.stop()


async def test_the_api_needs_the_token(aiohttp_client):
    agent, client = await _client(aiohttp_client, "secret")
    response = await client.get("/spade/api/agent")
    assert response.status == 401
    assert "token" in (await response.json())["error"]
    response = await client.get(
        "/spade/api/agent", headers={"Authorization": "Bearer wrong"}
    )
    assert response.status == 401
    response = await client.get(
        "/spade/api/agent", headers={"Authorization": "Bearer secret"}
    )
    assert response.status == 200
    # the styles of the login page are public
    assert (await client.get("/spade/static/spade.css")).status == 200
    await agent.stop()


async def test_a_page_shows_the_login_and_the_cookie_opens_it(aiohttp_client):
    agent, client = await _client(aiohttp_client, "secret")
    response = await client.get("/spade/messages/", headers={"Accept": "text/html"})
    assert response.status == 401
    text = await response.text()
    assert 'name="token"' in text and 'value="/spade/messages/"' in text

    response = await client.post(
        "/spade/login",
        data={"token": "wrong", "next": "/spade/messages/"},
        allow_redirects=False,
    )
    assert response.status == 401
    assert "Wrong token" in await response.text()

    response = await client.post(
        "/spade/login",
        data={"token": "secret", "next": "//evil.example/"},
        allow_redirects=False,
    )
    assert response.status == 302
    assert response.headers["Location"] == "/spade/"
    cookie = response.cookies["spade_token_4321"]
    assert cookie["httponly"] and cookie["samesite"] == "Strict"
    assert (await client.get("/spade/api/agent")).status == 200
    await agent.stop()


async def test_the_token_in_the_address_is_moved_to_a_cookie(aiohttp_client):
    agent, client = await _client(aiohttp_client, "secret")
    response = await client.get(
        "/spade/messages/?token=secret&view=x", allow_redirects=False
    )
    assert response.status == 302
    assert response.headers["Location"] == "/spade/messages/?view=x"
    assert (await client.get("/spade/api/agent")).status == 200

    client.session.cookie_jar.clear()
    response = await client.get("/spade/?token=nope", allow_redirects=False)
    assert response.status == 401
    await agent.stop()


async def test_start_with_a_random_token_prints_its_address(caplog):
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    with caplog.at_level("WARNING", logger="spade.Web"):
        await agent.web.start(hostname="localhost", port=None, token=True)
    assert agent.web.auth.generated
    assert f"?token={agent.web.auth.token}" in caplog.text
    await agent.stop()


async def test_listening_on_every_address_without_token_warns(caplog, monkeypatch):
    monkeypatch.delenv(TOKEN_ENV, raising=False)
    agent = MockedPresenceAgentFactory(jid="me@server")
    await agent.start(auto_register=False)
    with caplog.at_level("WARNING", logger="spade.Web"):
        await agent.web.start(hostname="0.0.0.0")
    assert "without a token" in caplog.text
    await agent.stop()
    assert os.environ.get(TOKEN_ENV) is None


def test_who_needs_the_token_and_who_gets_the_login_page():
    from aiohttp.test_utils import make_mocked_request

    from spade.web.auth import TokenAuth, _wants_html

    html = {"Accept": "text/html"}
    assert _wants_html(make_mocked_request("GET", "/spade/", headers=html))
    assert not _wants_html(make_mocked_request("POST", "/spade/", headers=html))
    assert not _wants_html(make_mocked_request("GET", "/spade/api/agent", headers=html))
    auth = TokenAuth("Test")
    auth.configure(None, 4321)
    assert auth.allowed(make_mocked_request("GET", "/spade/api/agent"))
