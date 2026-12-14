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


def _client(auto_register=True, jid="agent@localhost"):
    return XMPPClient(jid, "secret", verify_security=False, auto_register=auto_register)


def test_the_data_forms_of_the_messages_are_not_handled():
    # the metadata of every message is a data form: nobody listens to message_xform
    assert "Data Form" not in _client()._XMLStream__handlers


def test_a_received_message_keeps_its_metadata_form_unwrapped():
    from xml.etree import ElementTree as ET

    from spade.message import Message

    client = _client()
    sent = Message(
        to="agent@localhost",
        sender="b@localhost",
        body="hi",
        metadata={"performative": "inform"},
    )
    xml = ET.fromstring(
        str(sent.prepare(client)).replace(
            "<message ", '<message xmlns="jabber:client" ', 1
        )
    )
    children = [child.tag for child in xml]

    stanza = client._build_stanza(xml)

    # the form is in its place, but no Form stanza object was built for it
    assert [child.tag for child in stanza.xml] == children
    assert not any(attrib == "form" for attrib, _ in stanza.plugins)
    assert Message.from_node(stanza).metadata == {"performative": "inform"}
    # another data form is wrapped as before
    other = ET.fromstring(
        '<message xmlns="jabber:client"><x xmlns="jabber:x:data" type="form">'
        "<title>other</title></x></message>"
    )
    assert any(attrib == "form" for attrib, _ in client._build_stanza(other).plugins)


async def test_the_registration_sends_the_account_without_asking_the_form():
    from spade import xmpp_client

    client = _client(jid="new@localhost")
    xmpp_client._registered.pop("new@localhost", None)
    request = client.Iq()
    request.send = AsyncMock()
    client.Iq = lambda: request
    client.plugin["xep_0077"].get_registration = AsyncMock()

    assert await client._register_feature(None) is True

    client.plugin["xep_0077"].get_registration.assert_not_called()
    request.send.assert_awaited_once()
    assert request["type"] == "set"
    assert request["register"]["username"] == "new"
    # it starts again in this process: it only logs in
    request.send.reset_mock()
    assert await _client(jid="new@localhost")._register_feature(None) is False
    request.send.assert_not_called()
    # with another password, it registers again
    other = XMPPClient("new@localhost", "other", False, True)
    other.event_async = AsyncMock()
    assert await other._register_feature(None) is True
    xmpp_client._registered.pop("new@localhost", None)


async def test_no_registration_once_logged_in():
    client = _client(jid="logged@localhost")
    client.features.add("mechanisms")
    client.event_async = AsyncMock()
    assert await client._register_feature(None) is False
    client.event_async.assert_not_called()
