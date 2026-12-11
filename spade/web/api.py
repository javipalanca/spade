"""
The JSON API of the web interface of an agent (under /spade/api), which its pages
use, and a stream of its events as they happen (Server-Sent Events).
"""

import asyncio
import functools
import json
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from aiohttp import web as aioweb
from slixmpp import JID

from ..events import Event, Subscription
from ..message import Message
from ..presence import PresenceShow, PresenceType
from .introspection import AgentInspector

if TYPE_CHECKING:
    from ..agent import Agent

logger = logging.getLogger("spade.Web")

# events sent when a page asks for them without a limit
DEFAULT_LIMIT = 500
# seconds between the keep-alive comments of an idle stream of events
HEARTBEAT = 15.0

Controller = Callable[[Any, aioweb.Request], Awaitable[aioweb.StreamResponse]]


def _dumps(value: Any) -> str:
    # an application may publish events with any value: what is not JSON is a string
    return json.dumps(value, default=str)


def json_response(data: Any, status: int = 200) -> aioweb.Response:
    """A JSON response (any value that is not JSON is written as a string)."""
    return aioweb.json_response(data, status=status, dumps=_dumps)


def json_error(status: type[aioweb.HTTPException], text: str) -> aioweb.HTTPException:
    """An HTTP error whose body is ``{"error": text}``, to raise from a controller."""
    return status(text=_dumps({"error": text}), content_type="application/json")


def action(controller: Controller) -> Controller:
    """
    Decorates a controller that changes the agent: it only accepts JSON requests from
    pages of the same site. A page of another site cannot send a JSON request without
    the permission of the server (CORS), which it does not give.
    """

    @functools.wraps(controller)
    async def wrapper(self: Any, request: aioweb.Request) -> aioweb.StreamResponse:
        if request.content_type != "application/json":
            raise json_error(aioweb.HTTPUnsupportedMediaType, "JSON expected")
        origin = request.headers.get("Origin")
        if origin and urlsplit(origin).netloc != request.host:
            raise json_error(aioweb.HTTPForbidden, "Request from another site")
        return await controller(self, request)

    return wrapper


def require_alive(agent: "Agent") -> None:
    """Raises an error 409 (as JSON) if the agent is not started."""
    if not agent.is_alive() or agent.presence is None:
        raise json_error(aioweb.HTTPConflict, "The agent is not started")


async def json_body(request: aioweb.Request) -> dict[str, Any]:
    """The JSON object of the body of a request (an error 400 if it is not one)."""
    try:
        data = await request.json()
    except ValueError:
        raise json_error(aioweb.HTTPBadRequest, "Invalid JSON") from None
    if not isinstance(data, dict):
        raise json_error(aioweb.HTTPBadRequest, "A JSON object is expected")
    return data


def _int(value: str | None, name: str) -> int | None:
    if value in (None, ""):
        return None
    try:
        return int(value)  # type: ignore[arg-type,unused-ignore]
    except ValueError:
        raise json_error(aioweb.HTTPBadRequest, f"{name} must be a number") from None


def _kinds(value: str | None) -> list[str] | None:
    if not value:
        return None
    return [kind.strip() for kind in value.split(",") if kind.strip()]


def _message_with(event: Event, jid: JID) -> bool:
    msg = event.message
    if msg is None:
        return False
    return (not msg.empty_to() and msg.to.bare == jid.bare) or (
        not msg.empty_sender() and msg.sender.bare == jid.bare
    )


def _message_of_behaviour(event: Event, behaviour_id: int) -> bool:
    data = event.data
    behaviour = data.get("behaviour")
    if behaviour and behaviour.get("id") == behaviour_id:
        return True
    return any(b.get("id") == behaviour_id for b in data.get("behaviours", ()))


def _of_behaviour(event: Event, behaviour_id: int) -> bool:
    behaviour = event.data.get("behaviour")
    if isinstance(behaviour, dict) and behaviour.get("id") == behaviour_id:
        return True
    return _message_of_behaviour(event, behaviour_id)


class AgentAPI:
    """The JSON API of an agent and the stream of its events."""

    __slots__ = ("agent", "inspector", "streams")

    def __init__(self, agent: "Agent", inspector: AgentInspector) -> None:
        self.agent = agent
        self.inspector = inspector
        self.streams: set[Subscription] = set()  # the streams of events open

    def register(self, router: aioweb.UrlDispatcher) -> None:
        jid = "{jid:[^/]+}"
        router.add_get("/spade/api/agent", self.get_agent)
        router.add_post("/spade/api/agent/stop", self.stop_agent)
        router.add_get("/spade/api/events", self.get_events)
        router.add_get("/spade/api/events/stream", self.stream_events)
        router.add_get("/spade/api/events/export", self.export_events)
        router.add_get("/spade/api/logs", self.get_logs)
        router.add_get("/spade/api/messages", self.get_messages)
        router.add_post("/spade/api/messages", self.send_message)
        router.add_get("/spade/api/behaviours", self.get_behaviours)
        router.add_get("/spade/api/behaviours/{id:\\d+}", self.get_behaviour)
        router.add_post("/spade/api/behaviours/{id:\\d+}/kill", self.kill_behaviour)
        router.add_get("/spade/api/contacts", self.get_contacts)
        router.add_get(f"/spade/api/contacts/{jid}", self.get_contact)
        router.add_post(
            f"/spade/api/contacts/{jid}/{{action:subscribe|unsubscribe|approve|reject}}",
            self.contact_action,
        )
        router.add_post("/spade/api/presence", self.set_presence)

    def close_streams(self) -> None:
        """Ends the streams of events (e.g. to stop the web server)."""
        for subscription in tuple(self.streams):
            subscription.close()

    def _require_alive(self) -> None:
        require_alive(self.agent)

    # Agent

    async def get_agent(self, request: aioweb.Request) -> aioweb.Response:
        return json_response(self.inspector.summary())

    @action
    async def stop_agent(self, request: aioweb.Request) -> aioweb.Response:
        logger.warning("Stopping agent from web interface.")
        # stop() waits for the web server to finish its requests (this one too)
        self.agent.submit(self.agent.stop())
        return json_response({"stopping": True})

    # Events

    def _events(
        self, request: aioweb.Request, default_limit: int | None
    ) -> list[Event]:
        query = request.query
        since = _int(query.get("since"), "since")
        limit = _int(query.get("limit"), "limit")
        each = _int(query.get("each"), "each")
        if each is not None and limit is None:
            default_limit = None
        return self.agent.events.list(
            since=since,
            kinds=_kinds(query.get("kind")),
            limit=limit if limit is not None else default_limit,
            each=each,
        )

    async def get_events(self, request: aioweb.Request) -> aioweb.Response:
        events = self._events(request, DEFAULT_LIMIT)
        return json_response(
            {
                "last_id": self.agent.events.last_id,
                "events": [e.to_dict() for e in events],
            }
        )

    async def export_events(self, request: aioweb.Request) -> aioweb.Response:
        """Every event kept, as JSON lines (one event per line)."""
        events = self._events(request, None)
        text = "".join(_dumps(e.to_dict()) + "\n" for e in events)
        name = f"{self.agent.name}-events.jsonl"
        return aioweb.Response(
            text=text,
            content_type="application/x-ndjson",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    async def stream_events(self, request: aioweb.Request) -> aioweb.StreamResponse:
        """
        The events as they happen (Server-Sent Events). With ``since`` (or the
        ``Last-Event-ID`` header of a browser that reconnects), the events after that
        one are sent first.
        """
        since = _int(
            request.headers.get("Last-Event-ID") or request.query.get("since"), "since"
        )
        kinds = _kinds(request.query.get("kind"))
        response = aioweb.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-cache",
                "X-Accel-Buffering": "no",
            }
        )
        await response.prepare(request)
        # subscribed before reading the old events: none is lost in between
        subscription = self.agent.events.subscribe(kinds)
        self.streams.add(subscription)
        last = since or 0
        try:
            await response.write(b"retry: 2000\n\n")
            if since is not None:
                for old in self.agent.events.list(since=since, kinds=kinds):
                    await self._write_event(response, old)
                    last = old.id
            while True:
                event = await subscription.get(timeout=HEARTBEAT)
                if event is None:
                    if subscription.closed:
                        break
                    await response.write(b": ping\n\n")
                elif event.id > last:
                    await self._write_event(response, event)
                    last = event.id
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            subscription.close()
            self.streams.discard(subscription)
        return response

    @staticmethod
    async def _write_event(response: aioweb.StreamResponse, event: Event) -> None:
        data = _dumps(event.to_dict())
        await response.write(f"id: {event.id}\ndata: {data}\n\n".encode())

    # Logs

    async def get_logs(self, request: aioweb.Request) -> aioweb.Response:
        """
        The logs of the agent (``log`` events) and the lowest level captured. Filters:
        ``level`` (a name, e.g. ``WARNING``: that level and above), ``since``,
        ``limit``.
        """
        from .. import logs

        query = request.query
        minimum = 0
        if query.get("level"):
            number = logging.getLevelName(query["level"].upper())
            if not isinstance(number, int):
                raise json_error(aioweb.HTTPBadRequest, "Unknown level")
            minimum = number
        limit = _int(query.get("limit"), "limit")
        events = self.agent.events.list(
            since=_int(query.get("since"), "since"),
            kinds=[logs.LOG],
            limit=limit if limit is not None else DEFAULT_LIMIT,
            where=(lambda e: e.data.get("levelno", 0) >= minimum) if minimum else None,
        )
        return json_response(
            {
                "level": logs.effective_level(),
                "last_id": self.agent.events.last_id,
                "events": [e.to_dict() for e in events],
            }
        )

    # Messages

    async def get_messages(self, request: aioweb.Request) -> aioweb.Response:
        """
        The messages sent and received (as events). Filters: ``with`` (a JID: the
        messages exchanged with it), ``thread``, ``behaviour`` (an id), ``since``,
        ``limit``.
        """
        query = request.query
        conditions: list[Callable[[Event], bool]] = []
        if query.get("with"):
            jid = JID(query["with"])
            conditions.append(lambda e: _message_with(e, jid))
        if query.get("thread"):
            thread = query["thread"]
            conditions.append(
                lambda e: e.message is not None and e.message.thread == thread
            )
        behaviour_id = _int(query.get("behaviour"), "behaviour")
        if behaviour_id is not None:
            conditions.append(lambda e: _message_of_behaviour(e, behaviour_id))
        limit = _int(query.get("limit"), "limit")
        events = self.agent.events.list(
            since=_int(query.get("since"), "since"),
            kinds=["message"],
            limit=limit if limit is not None else DEFAULT_LIMIT,
            where=(lambda e: all(c(e) for c in conditions)) if conditions else None,
        )
        return json_response(
            {
                "last_id": self.agent.events.last_id,
                "events": [e.to_dict() for e in events],
            }
        )

    @action
    async def send_message(self, request: aioweb.Request) -> aioweb.Response:
        """Sends a message: ``{"to", "body", "thread", "metadata"}``."""
        self._require_alive()
        data = await json_body(request)
        to = str(data.get("to") or "").strip()
        if not to or "@" not in to:
            raise json_error(
                aioweb.HTTPBadRequest, "A valid recipient (to) is required"
            )
        metadata = data.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise json_error(aioweb.HTTPBadRequest, "metadata must be an object")
        try:
            msg = Message(
                to=to,
                body=str(data.get("body") or ""),
                thread=(str(data["thread"]) if data.get("thread") else None),
                metadata={str(k): str(v) for k, v in metadata.items() if k},
            )
        except Exception as e:
            raise json_error(aioweb.HTTPBadRequest, str(e)) from None
        await self.agent.send(msg)
        return json_response({"sent": True, "event": self.agent.events.last_id})

    # Behaviours

    async def get_behaviours(self, request: aioweb.Request) -> aioweb.Response:
        return json_response({"behaviours": self.inspector.behaviours()})

    def _behaviour_id(self, request: aioweb.Request) -> int:
        return int(request.match_info["id"])

    async def get_behaviour(self, request: aioweb.Request) -> aioweb.Response:
        behaviour_id = self._behaviour_id(request)
        info = self.inspector.behaviour(behaviour_id)
        if info is None:
            raise json_error(aioweb.HTTPNotFound, f"Behaviour {behaviour_id} not found")
        events = self.agent.events.list(
            where=lambda e: _of_behaviour(e, behaviour_id), limit=DEFAULT_LIMIT
        )
        return json_response(
            {"behaviour": info, "events": [e.to_dict() for e in events]}
        )

    @action
    async def kill_behaviour(self, request: aioweb.Request) -> aioweb.Response:
        behaviour_id = self._behaviour_id(request)
        behaviour = self.inspector.find_behaviour(behaviour_id)
        if behaviour is None:
            raise json_error(aioweb.HTTPNotFound, f"Behaviour {behaviour_id} not found")
        behaviour.kill()
        return json_response({"killed": True})

    # Presence

    async def get_contacts(self, request: aioweb.Request) -> aioweb.Response:
        presence = self.agent.presence
        return json_response(
            {
                "presence": self.inspector.summary()["presence"],
                "approve_all": presence.approve_all if presence else False,
                "contacts": self.inspector.contacts(),
            }
        )

    async def get_contact(self, request: aioweb.Request) -> aioweb.Response:
        jid = JID(request.match_info["jid"]).bare
        for contact in self.inspector.contacts():
            if contact["jid"] == jid:
                return json_response({"contact": contact})
        raise json_error(aioweb.HTTPNotFound, f"Contact {jid} not found")

    @action
    async def contact_action(self, request: aioweb.Request) -> aioweb.Response:
        self._require_alive()
        jid = str(JID(request.match_info["jid"]).bare)
        if "@" not in jid:
            raise json_error(aioweb.HTTPBadRequest, f"Invalid JID: {jid}")
        presence = self.agent.presence
        actions = {
            "subscribe": presence.subscribe,
            "unsubscribe": presence.unsubscribe,
            "approve": presence.approve_subscription,
            "reject": presence.reject_subscription,
        }
        actions[request.match_info["action"]](jid)
        return json_response({"done": True})

    @action
    async def set_presence(self, request: aioweb.Request) -> aioweb.Response:
        """Changes the presence of the agent: ``{"available", "show", "status", "priority"}``."""
        self._require_alive()
        data = await json_body(request)
        try:
            available = bool(data.get("available", True))
            show = PresenceShow(data.get("show") or "chat")
            priority = int(data.get("priority") or 0)
        except ValueError as e:
            raise json_error(aioweb.HTTPBadRequest, str(e)) from None
        status = data.get("status")
        if available:
            self.agent.presence.set_presence(
                PresenceType.AVAILABLE, show, str(status) if status else None, priority
            )
        else:
            self.agent.presence.set_unavailable()
        return json_response({"presence": self.inspector.summary()["presence"]})
