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
