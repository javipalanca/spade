import asyncio
import logging
import ssl
from typing import Any

from packaging import version

from slixmpp import JID, ClientXMPP, __version__
from slixmpp.exceptions import IqError, IqTimeout


class RegistrationException(Exception):
    pass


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
        ClientXMPP.__init__(self, jid, password)

        self.logger = logging.getLogger("spade.Agent")

        if version.parse(__version__) >= version.Version("1.10.0"):
            self.enable_direct_tls = False

        if not verify_security:
            self.ssl_context.check_hostname = False
            self.ssl_context.verify_mode = ssl.CERT_NONE

        self.add_event_handler("session_start", self.session_start)

        # XMPP Ping
        self.register_plugin("xep_0199")

        # In-band-registration
        if auto_register:
            self.add_event_handler("register", self.register)
            self.register_plugin("xep_0077")

        # Ping / Keepalive connection
        self.register_plugin("xep_0199")
        self.plugin["xep_0199"].enable_keepalive(interval=55)

        # HTTP File Upload
        self.register_plugin("xep_0363")

    def session_start(self, event: Any) -> None:
        self.send_presence()
        self.get_roster()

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
            pass
        except IqTimeout:
            raise RegistrationException("Timeout error during the register process.")
