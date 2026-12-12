from unittest.mock import AsyncMock

import pytest
from slixmpp.exceptions import IqError, IqTimeout

from spade.xmpp_client import RegistrationException, XMPPClient


async def test_register_an_existing_account_goes_on_to_login(caplog):
    import logging

    client = XMPPClient(
        "agent@localhost", "secret", verify_security=False, auto_register=True
    )
    iq = client.Iq()
    iq["error"]["condition"] = "conflict"
    request = client.Iq()
    request.send = AsyncMock(side_effect=IqError(iq))
    client.Iq = lambda: request

    with caplog.at_level(logging.DEBUG, logger="spade.Agent"):
        await client.register(None)

    assert request["register"]["username"] == "agent"
    assert request["register"]["password"] == "secret"
    assert "Account already exists" in caplog.text


async def test_register_other_errors_are_ignored(caplog):
    client = XMPPClient(
        "agent@localhost", "secret", verify_security=False, auto_register=True
    )
    iq = client.Iq()
    iq["error"]["condition"] = "not-allowed"
    request = client.Iq()
    request.send = AsyncMock(side_effect=IqError(iq))
    client.Iq = lambda: request

    await client.register(None)

    assert "Account already exists" not in caplog.text


async def test_register_timeout_raises_a_registration_exception():
    client = XMPPClient(
        "agent@localhost", "secret", verify_security=False, auto_register=True
    )
    request = client.Iq()
    request.send = AsyncMock(side_effect=IqTimeout(request))
    client.Iq = lambda: request

    with pytest.raises(RegistrationException):
        await client.register(None)


async def test_the_clients_share_the_tls_context():
    import ssl

    def client(name, verify):
        return XMPPClient(
            f"{name}@localhost", "x", verify_security=verify, auto_register=False
        )

    a, b = client("a", True), client("b", True)
    c, d = client("c", False), client("d", False)
    assert a.ssl_context is b.ssl_context
    assert c.ssl_context is d.ssl_context
    assert a.ssl_context is not c.ssl_context
    # the context that verifies checks the certificate and the host
    assert a.ssl_context.verify_mode == ssl.CERT_REQUIRED
    assert a.ssl_context.check_hostname
    # the one that does not, checks neither
    assert c.ssl_context.verify_mode == ssl.CERT_NONE
    assert not c.ssl_context.check_hostname
    # and the TLS connection uses it
    assert a.get_ssl_context() is a.ssl_context
