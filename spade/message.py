import logging
from typing import Self
from xml.etree.ElementTree import SubElement

from slixmpp import ClientXMPP
from slixmpp import JID
from slixmpp.stanza import Message as SlixmppMessage

SPADE_X_METADATA = "spade:x:metadata"

# The XML of a message is written and read directly with ElementTree: the stanza
# interface of slixmpp (msg["body"], Form.add_field...) costs ~70 µs to build a
# message with metadata, ten times more than the XML itself.
_DATA = "jabber:x:data"
_X = f"{{{_DATA}}}x"
_FIELD = f"{{{_DATA}}}field"
_VALUE = f"{{{_DATA}}}value"
_TITLE = f"{{{_DATA}}}title"
_LANG = "{http://www.w3.org/XML/1998/namespace}lang"

logger = logging.getLogger("spade.Message")


class MessageBase(object):
    """Base class for message handling in SPADE."""

    __slots__ = ("sent", "_to", "_sender", "_body", "_thread", "_metadata")

    def __init__(
        self,
        to: str | JID | None = None,
        sender: str | JID | None = None,
        body: str | None = None,
        thread: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> None:
        self.sent = False
        self.to = to
        self.sender = sender
        self.body = body
        self.thread = thread

        self.metadata = metadata

    @property
    def metadata(self) -> dict[str, str]:
        """
        Gets the metadata of the message.

        Returns:
          dict: the metadata (names and values are strings)

        """
        return self._metadata

    @metadata.setter
    def metadata(self, metadata: dict[str, str] | None) -> None:
        """
        Sets the metadata of the message (a copy of the given dict is stored).

        Args:
          metadata (dict): names and values of the metadata, all strings

        """
        if metadata is None:
            self._metadata = {}
            return
        for key, value in metadata.items():
            if not isinstance(key, str) or not isinstance(value, str):
                raise TypeError("Key and Value of metadata MUST be strings")
        self._metadata = dict(metadata)

    @property
    def to(self) -> JID:
        """
        Gets the jid of the receiver.

        Returns:
          slixmpp.JID: jid of the receiver

        """
        return self._to

    @to.setter
    def to(self, jid: str | JID | None) -> None:
        """
        Set jid of the receiver.

        Args:
          jid (str): the jid of the receiver.

        """
        if jid is None:
            self._to = JID()
        elif isinstance(jid, str):
            self._to = JID(jid)
        elif isinstance(jid, JID):
            self._to = jid
        else:
            raise TypeError("'to' MUST be a valid JID, str or None")

    @property
    def sender(self) -> JID:
        """
        Get jid of the sender

        Returns:
          slixmpp.JID: jid of the sender

        """
        return self._sender

    @sender.setter
    def sender(self, jid: str | JID | None) -> None:
        """
        Set jid of the sender

        Args:
          jid (str): jid of the sender

        """
        if jid is None:
            self._sender = JID()
        elif isinstance(jid, str):
            self._sender = JID(jid)
        elif isinstance(jid, JID):
            self._sender = jid
        else:
            raise TypeError("'sender' MUST be a valid JID, str or None")

    @property
    def body(self) -> str:
        """
        Get body of the message
        Returns:
            str: the body of the message ("" if it has no body)
        """
        return self._body

    @body.setter
    def body(self, body: str | None) -> None:
        """
        Set body of the message
        Args:
            body (str): The body of the message (None is stored as "")
        """
        if body is None:
            body = ""
        elif not isinstance(body, str):
            raise TypeError("'body' MUST be a string")
        self._body = body

    @property
    def thread(self) -> str | None:
        """
        Get Thread of the message

        Returns:
            str: thread id
        """
        return self._thread

    @thread.setter
    def thread(self, value: str | None) -> None:
        """
        Set thread id of the message

        Args:
            value (str): the thread id

        """
        if value is not None and not isinstance(value, str):
            raise TypeError("'thread' MUST be a string")
        self._thread = value

    @classmethod
    def from_node(cls, node: SlixmppMessage) -> Self:
        """
        Creates a new spade.message.Message from a slixmpp.stanza.Message

        Args:
          node (slixmpp.stanza.Message): a slixmpp Message

        Returns:
          spade.message.Message: a new spade Message

        """
        if not isinstance(node, SlixmppMessage):
            raise AttributeError("node must be a slixmpp.stanza.Message instance")
        xml = node.xml
        ns = node.namespace
        msg = cls()
        msg.to = xml.get("to", "")
        msg.sender = xml.get("from", "")

        # the body in the language of the message (the one without xml:lang)
        bodies = xml.findall(f"{{{ns}}}body")
        body = next((b for b in bodies if b.get(_LANG) is None), None)
        if body is None and bodies:
            body = bodies[0]
        text = body.text if body is not None else None
        if isinstance(text, dict):  # msg["body"] = {lang: text} on a local stanza
            text = next(iter(text.values()), None)
        msg.body = text or ""

        thread = xml.find(f"{{{ns}}}thread")
        if thread is not None and thread.text:
            msg.thread = thread.text

        for data in xml.iterfind(_X):
            title = data.find(_TITLE)
            if title is None or title.text != SPADE_X_METADATA:
                continue
            for field in data.iterfind(_FIELD):
                var = field.get("var")
                value = field.find(_VALUE)
                if var is None or value is None:
                    continue
                text = value.text or ""  # <value/>: an empty string
                if var != "_thread_node":
                    msg._metadata[var] = text
                elif text and msg.thread is None:
                    # SPADE < 4.2 sends the thread only in this field
                    msg.thread = text

        return msg

    def set_metadata(self, key: str, value: str) -> None:
        """
        Add a new metadata to the message

        Args:
          key (str): name of the metadata
          value (str): value of the metadata

        """
        if not isinstance(key, str) or not isinstance(value, str):
            raise TypeError("'key' and 'value' of metadata MUST be strings")
        self._metadata[key] = value

    def get_metadata(self, key: str) -> str | None:
        """
        Get the value of a metadata. Returns None if metadata does not exist.

        Args:
          key (str): name of the metadata

        Returns:
          str: the value of the metadata (or None)

        """
        return self._metadata[key] if key in self._metadata else None

    @staticmethod
    def empty_jid(jid: JID) -> bool:
        return not jid.bare and not jid.domain and not jid.resource

    def empty_to(self) -> bool:
        return self.empty_jid(self.to)

    def empty_sender(self) -> bool:
        return self.empty_jid(self.sender)

    def match(self, message: "MessageBase") -> bool:
        """
        Returns wether a message matches with this message or not.
        The message can be a Message object or a Template object.

        Args:
          message (spade.message.Message): the message to match to

        Returns:
          bool: wether the message matches or not

        """
        if not self.empty_to() and not message.to.__eq__(self.to):
            return False

        if not self.empty_sender() and not message.sender.__eq__(self.sender):
            return False

        if self.body and message.body != self.body:
            return False

        if self.thread and (message.thread is None or message.thread != self.thread):
            return False

        for key, value in self._metadata.items():
            if message.get_metadata(key) != value:
                return False

        logger.debug("message matched %s == %s", self, message)
        return True

    @property
    def id(self) -> int:
        """ """
        return id(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Message):
            return False
        return self.match(other) and other.match(self)


class Message(MessageBase):
    """ """

    def _copy(self) -> "Message":
        """A copy of the message for its receiver (as if it had arrived through XMPP)."""
        msg = type(self).__new__(type(self))
        msg.__dict__.update(self.__dict__)  # attributes of subclasses
        msg.sent = False
        msg._to = self._to
        msg._sender = self._sender
        msg._body = self._body
        msg._thread = self._thread
        msg._metadata = dict(self._metadata)
        return msg

    def make_reply(self) -> "Message":
        """
        Creates a copy of the message, exchanging sender and receiver

        Returns:
          spade.message.Message: a new message with exchanged sender and receiver

        """
        return Message(
            to=self.sender,
            sender=self.to,
            body=self.body,
            thread=self.thread,
            metadata=self._metadata.copy(),
        )

    def prepare(self, client: ClientXMPP) -> SlixmppMessage:
        """
        Returns a slixmpp.stanza.Message built from the Message and prepared to be sent.

        Args:
            client (ClientXMPP): An XMPP client, whose stream will be used to send the message

        Returns:
            slixmpp.stanza.Message: the message prepared to be sent

        """
        msg = client.Message()  # with its id and xml:lang
        xml = msg.xml
        ns = msg.namespace
        to, sender = str(self.to), str(self.sender)
        if to:
            xml.set("to", to)
        if sender:
            xml.set("from", sender)
        xml.set("type", "chat")
        if self.body:
            SubElement(xml, f"{{{ns}}}body").text = self.body
        if self.thread:
            SubElement(xml, f"{{{ns}}}thread").text = self.thread

        # Send metadata using xep-0004: Data Forms (https://xmpp.org/extensions/xep-0004.html)
        if self._metadata:
            form = SubElement(xml, _X, type="form")
            fields = list(self._metadata.items())
            if self.thread:  # also here, for the receivers with SPADE < 4.2
                fields.append(("_thread_node", self.thread))
            for name, value in fields:
                field = SubElement(form, _FIELD, var=name, type="text-single")
                SubElement(field, _VALUE).text = value
            SubElement(form, _TITLE).text = SPADE_X_METADATA

        return msg

    def __str__(self) -> str:
        s = f'<message to="{self.to}" from="{self.sender}" thread="{self.thread}" metadata={self._metadata}>'
        if self.body:
            s += "\n" + self.body + "\n"
        s += "</message>"
        return s
