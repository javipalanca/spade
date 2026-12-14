import asyncio
import functools
import logging
import ssl
from typing import Any

from packaging import version

from slixmpp import JID, ClientXMPP, __version__
from slixmpp.exceptions import IqError, IqTimeout
from slixmpp.xmlstream import StanzaBase

from .message import SPADE_X_METADATA

_MESSAGE_TAG = "{jabber:client}message"
_FORM_TAG = "{jabber:x:data}x"
_TITLE_TAG = "{jabber:x:data}title"


class RegistrationException(Exception):
    pass


@functools.cache
def shared_ssl_context(verify: bool) -> ssl.SSLContext:
    """The TLS context of the XMPP clients of the process.

    Every client used to build its own context, which reads the certificates of
    the system CAs twice (about 4 ms each): most of the time to create an agent.
    A context holds only configuration, so all the connections can share it: one
    that verifies the server certificate and one that does not.

    Do not change it for one client: give that client its own context instead.
    """
    context = ssl.create_default_context()  # it loads the system CAs
    if not verify:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    return context


# the accounts registered (or found) by the clients of this process, and their
# passwords: a client that starts again only logs in
_registered: dict[str, str] = {}

# parsed once, not for every client
_DIRECT_TLS_OPTION = version.parse(__version__) >= version.Version("1.10.0")


class XMPPClient(ClientXMPP):
    # set by the agent when it connects
    connected_event: asyncio.Event
    disconnected_event: asyncio.Event
    failed_auth_event: asyncio.Event

    def __init__(
        self,
        jid: JID | str,
        password: str,
        verify_security: bool,
        auto_register: bool,
    ) -> None:
        ClientXMPP.__init__(
            self, jid, password, ssl_context=shared_ssl_context(verify_security)
        )

        self.logger = logging.getLogger("spade.Agent")

        if _DIRECT_TLS_OPTION:
            self.enable_direct_tls = False

        self.add_event_handler("session_start", self.session_start)

        # XMPP Ping
        self.register_plugin("xep_0199")

        # In-band-registration
        if auto_register:
            self.add_event_handler("register", self.register)
            self.register_plugin("xep_0077")
            # the plugin asks the server for the registration form first (a round
            # trip more on every start): SPADE only sends the username and password
            order = self.plugin["xep_0077"].order
            self.unregister_feature("register", order)
            self.register_feature(
                "register", self._register_feature, restart=False, order=order
            )

        # Ping / Keepalive connection
        self.plugin["xep_0199"].enable_keepalive(interval=55)

        # HTTP File Upload
        self.register_plugin("xep_0363")

        # The metadata of every SPADE message travels in a data form (XEP-0004),
        # and this handler built the form of each one to fire "message_xform",
        # which nobody listens to: half the cost of receiving a message.
        self.remove_handler("Data Form")

    def _build_stanza(self, xml: Any, default_ns: str | None = None) -> StanzaBase:
        """Builds the stanza of a received element.

        slixmpp wraps every known child of a message in stanza objects: the data
        form with the metadata of a SPADE message became a Form and a FormField per
        metadata, which nobody reads (Message.from_node reads the XML). The form is
        set aside while the stanza is built, and then put back in its place.
        """
        form = None
        if xml.tag == _MESSAGE_TAG:
            for index, child in enumerate(xml):
                if (
                    child.tag == _FORM_TAG
                    and child.findtext(_TITLE_TAG) == SPADE_X_METADATA
                ):
                    form = child
                    xml.remove(child)
                    break
        try:
            return super()._build_stanza(xml, default_ns)
        finally:
            if form is not None:
                xml.insert(index, form)

    def session_start(self, event: Any) -> None:
        self.send_presence()
        self.get_roster()

    async def _register_feature(self, features: Any) -> bool:
        """The server offers in-band registration (before logging in)."""
        if "mechanisms" in self.features:
            return False  # already logged in
        if _registered.get(self.boundjid.bare) == self.password:
            return False  # registered from this process: it only logs in
        await self.event_async("register", None)
        return True

    async def register(self, event: Any) -> None:
        resp = self.Iq()
        resp["type"] = "set"
        resp["register"]["username"] = self.boundjid.user
        resp["register"]["password"] = self.password

        try:
            await resp.send()
        except IqError as e:
            if e.iq["error"]["condition"] == "conflict":
                self.logger.debug("Account already exists. Trying to login")
        except IqTimeout:
            raise RegistrationException("Timeout error during the register process.")
        # the account exists now (or the server answered why not): the next starts
        # of this agent in this process do not register it again
        _registered[self.boundjid.bare] = self.password
