import asyncio
import functools
import logging
import ssl
from typing import Any

from packaging import version

from slixmpp import JID, ClientXMPP, __version__
from slixmpp.exceptions import IqError, IqTimeout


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
