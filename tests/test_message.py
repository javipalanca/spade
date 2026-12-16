#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `message` package."""

import copy
import xml.etree.ElementTree as ET
from unittest.mock import MagicMock

import slixmpp.stanza
from slixmpp.plugins.xep_0004 import Form
from slixmpp import JID
from slixmpp import Message as slixmppMessage
import pytest

from spade.message import Message, SPADE_X_METADATA


def test_prepare(message):
    mock_client = MagicMock()
    mock_client.Message.return_value = slixmpp.stanza.Message()
    aiomsg = message.prepare(mock_client)
    assert aiomsg["to"] == JID("to@localhost")
    assert aiomsg["from"] == JID("sender@localhost")
    assert aiomsg["body"] == "message body"

    for form in [pl for pl in aiomsg.xml.findall("{jabber:x:data}x")]:
        if form.find("{jabber:x:data}title").text == SPADE_X_METADATA:
            for field in form.findall("{jabber:x:data}field"):
                if field.attrib["var"] == "_thread_node":
                    assert field.find("{jabber:x:data}value").text == "thread-id"
                else:
                    assert (
                        message.get_metadata(field.attrib["var"])
                        == field.find("{jabber:x:data}value").text
                    )


def test_message_to_string(message):
    assert message.__str__() == (
        '<message to="to@localhost" from="sender@localhost" thread="thread-id" metadata={'
        "'metadata1': 'value1', 'metadata2': 'value2'}>\nmessage body\n</message>"
    )


def test_make_reply(message):
    reply = message.make_reply()
    assert reply.to == JID("sender@localhost")
    assert reply.sender == JID("to@localhost")
    assert reply.body == "message body"
    assert reply.thread == "thread-id"
    assert reply.get_metadata("metadata1") == "value1"
    assert reply.get_metadata("metadata2") == "value2"


def test_message_from_node_attribute_error():
    with pytest.raises(AttributeError):
        Message.from_node(Message())


def test_body_with_languages():
    msg = slixmppMessage()
    msg.chat()
    msg["body"] = {"en": "Hello World", "es": "Hola Mundo"}

    new_msg = Message.from_node(msg)
    assert new_msg.body == "Hello World"

    msg = slixmppMessage()
    msg.chat()


def test_message_from_node():
    slimsg = slixmppMessage()
    slimsg.chat()

    data = Form()
    data["type"] = "form"

    data.add_field(var="performative", ftype="text-single", value="request")

    data.add_field(var="_thread_node", ftype="text-single", value="thread-id")

    data["title"] = SPADE_X_METADATA
    slimsg.append(data)

    msg = Message.from_node(slimsg)

    assert msg.thread == "thread-id"
    assert msg.get_metadata("performative") == "request"
    assert msg._metadata == {"performative": "request"}


def test_thread_empty():
    msg = Message(thread=None)

    assert msg.thread is None
    assert msg._metadata == {}

    mock_client = MagicMock()
    mock_client.Message.return_value = slixmpp.stanza.Message()
    slimsg = msg.prepare(mock_client)
    for data in [pl for pl in slimsg.get_payload() if pl.tag == "{jabber:x:data}x"]:
        if data.findall("{jabber:x:data}title").text == SPADE_X_METADATA:
            for field in data.findall("{jabber:x:data}field"):
                assert field.attrib["var"] != "_thread_node"


def test_equal(message):
    assert message == copy.copy(message)


def test_not_equal(message, message2):
    assert message != message2


def test_id(message):
    assert isinstance(message.id, int)


def test_metadata_is_string():
    Message(metadata={"key": "value"})


def test_metadata_is_not_string():
    with pytest.raises(TypeError):
        Message(metadata={"key": 1000})


def test_metadata_set_string():
    msg = Message()
    msg.set_metadata("key", "value")


def test_metadata_set_not_string():
    msg = Message()
    with pytest.raises(TypeError):
        msg.set_metadata(1000, "value")


def test_body_is_string():
    Message(body="body")


def test_body_is_none():
    assert Message(body=None).body == ""
    assert Message().body == ""


def test_body_is_not_string():
    with pytest.raises(TypeError):
        Message(body={})


def test_body_set_string():
    msg = Message()
    msg.body = "body"


def test_body_set_not_string():
    msg = Message()
    with pytest.raises(TypeError):
        msg.body = 1000


def test_body_set_none():
    msg = Message(body="body")
    msg.body = None
    assert msg.body == ""


def test_to_is_string():
    Message(to="agent@fakeserver")


def test_to_is_not_string():
    with pytest.raises(TypeError):
        Message(to={})


def test_to_set_string():
    msg = Message()
    msg.to = "agent@fakeserver"


def test_to_set_jid():
    msg = Message()
    msg.to = JID("agent@fakeserver")


def test_to_set_not_string():
    msg = Message()
    with pytest.raises(TypeError):
        msg.to = 1000


def test_to_set_none():
    msg = Message()
    msg.to = None


def test_sender_is_string():
    Message(sender="agent@fakeserver")


def test_sender_is_jid():
    Message(sender=JID("agent@fakeserver"))


def test_sender_is_not_string():
    with pytest.raises(TypeError):
        Message(sender={})


def test_sender_set_string():
    msg = Message()
    msg.sender = "agent@fakeserver"


def test_sender_set_not_string():
    msg = Message()
    with pytest.raises(TypeError):
        msg.sender = 1000


def test_sender_set_none():
    msg = Message()
    msg.sender = None


def test_thread_is_string():
    Message(thread="thread_id_001")


def test_thread_is_not_string():
    with pytest.raises(TypeError):
        Message(thread=1000)


def test_thread_set_string():
    msg = Message()
    msg.thread = "thread_id_001"


def test_thread_set_not_string():
    msg = Message()
    with pytest.raises(TypeError):
        msg.thread = 1000


def test_thread_set_none():
    msg = Message()
    msg.thread = None


def test_sender_empty_true():
    msg = Message()
    assert msg.empty_sender()


def xmpp_round_trip(msg: Message) -> Message:
    """Sends the message through slixmpp stanzas (what XMPP delivers)."""
    return Message.from_node(msg.prepare(slixmpp.ClientXMPP("a@localhost", "x")))


def test_thread_without_metadata_survives_xmpp():
    msg = Message(to="b@localhost", sender="a@localhost", body="hi", thread="T1")
    stanza = msg.prepare(slixmpp.ClientXMPP("a@localhost", "x"))
    assert stanza["thread"] == "T1"  # the standard <thread/> element
    assert xmpp_round_trip(msg).thread == "T1"


def test_thread_with_metadata_survives_xmpp():
    msg = Message(to="b@localhost", thread="T1", metadata={"performative": "inform"})
    received = xmpp_round_trip(msg)
    assert received.thread == "T1"
    assert received.metadata == {"performative": "inform"}


def test_thread_from_old_spade_form_field():
    # SPADE < 4.2 sent the thread only as a field of the metadata form
    node = slixmppMessage()
    form = Form()
    form["type"] = "form"
    form.add_field(var="performative", ftype="text-single", value="inform")
    form.add_field(var="_thread_node", ftype="text-single", value="T-old")
    form["title"] = SPADE_X_METADATA
    node.append(form)
    msg = Message.from_node(node)
    assert msg.thread == "T-old"
    assert msg.metadata == {"performative": "inform"}


def test_form_field_without_var_is_ignored():
    node = slixmppMessage()
    form = Form()
    form["title"] = SPADE_X_METADATA
    form.add_field(var="performative", ftype="text-single", value="inform")
    node.append(form)
    for field in node.xml.iter("{jabber:x:data}field"):
        del field.attrib["var"]
    assert Message.from_node(node).metadata == {}


def test_metadata_property():
    msg = Message(metadata={"a": "1"})
    assert msg.metadata == {"a": "1"}
    msg.metadata = {"b": "2"}
    assert msg.get_metadata("b") == "2" and msg.get_metadata("a") is None
    msg.metadata = None
    assert msg.metadata == {}
    with pytest.raises(TypeError):
        msg.metadata = {"a": 1}


def test_metadata_dict_is_copied():
    metadata = {"k": "v"}
    a, b = Message(metadata=metadata), Message(metadata=metadata)
    a.set_metadata("x", "1")
    assert b.metadata == {"k": "v"} and metadata == {"k": "v"}


def test_a_message_is_not_equal_to_other_types(message):
    assert message != "message body"
    assert not (message == object())


def _prepared(msg):
    client = MagicMock()
    client.Message.return_value = slixmpp.stanza.Message()
    return msg.prepare(client)


def test_prepare_writes_the_same_xml_as_the_stanza_interface():
    msg = Message(
        to="b@localhost/r",
        sender="a@localhost",
        body="hola <&>",
        thread="t1",
        metadata={"performative": "inform", "ontology": "x"},
    )
    assert str(_prepared(msg)) == (
        '<message xmlns="jabber:client" to="b@localhost/r" from="a@localhost" '
        'type="chat"><body>hola &lt;&amp;&gt;</body><thread>t1</thread>'
        '<x xmlns="jabber:x:data" type="form">'
        '<field var="performative" type="text-single"><value>inform</value></field>'
        '<field var="ontology" type="text-single"><value>x</value></field>'
        '<field var="_thread_node" type="text-single"><value>t1</value></field>'
        "<title>spade:x:metadata</title></x></message>"
    )
    # without receiver, sender, body, thread or metadata: none of them is written
    assert str(_prepared(Message())) == (
        '<message xmlns="jabber:client" type="chat" />'
    )


def test_the_metadata_and_the_thread_go_and_come_back():
    msg = Message(
        to="b@localhost",
        sender="a@localhost/x",
        body="ñ€ 😀",
        thread="t1",
        metadata={"performative": "inform", "empty": "", "a b": "c<d>"},
    )
    back = Message.from_node(_prepared(msg))
    assert back == msg
    assert back.metadata == {"performative": "inform", "empty": "", "a b": "c<d>"}
    assert (str(back.to), str(back.sender)) == ("b@localhost", "a@localhost/x")


def test_from_node_takes_the_body_without_language():
    node = slixmppMessage()
    node.xml.append(
        ET.fromstring('<body xmlns="jabber:client" xml:lang="es">Hola</body>')
    )
    assert Message.from_node(node).body == "Hola"  # the only one
    node["body"] = "Hello"
    assert Message.from_node(node).body == "Hello"  # the one without xml:lang
    assert Message.from_node(slixmppMessage()).body == ""


def test_from_node_reads_only_the_form_of_the_metadata():
    node = _prepared(Message(to="b@localhost", metadata={"performative": "inform"}))
    for title in ("<title>another form</title>", ""):
        node.xml.insert(
            0,
            ET.fromstring(
                f'<x xmlns="jabber:x:data" type="form">{title}'
                '<field var="performative"><value>request</value></field></x>'
            ),
        )
    assert Message.from_node(node).metadata == {"performative": "inform"}
