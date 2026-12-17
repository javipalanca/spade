"""
The view of the whole process (the container): every agent of the process, a graph
of who talks to whom, the events and logs of all of them together, the conversations
between them and, if the process runs the XMPP server, the clients connected to it.

It is one web server for the whole process, apart from the web interface of each
agent (which an agent still has if it starts it)::

    spade.run(main(), web=10000)          # or web={"port": 10000, "token": True}
    spade run --web 10000                 # the XMPP server and its clients

or, in a program that does not use ``spade.run()``::

    system = SystemWeb()
    await system.start(port=10000)
"""

import asyncio
import builtins
import datetime
import logging
import os
from collections import Counter, deque
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import web as aioweb
from aiohttp.web_runner import AppRunner
from slixmpp import JID

from ..container import Container
from ..events import Event, EventKind
from .api import HEARTBEAT, _dumps, _int, _kinds, action, json_error, json_response
from .auth import TokenAuth, is_local
from .dashboard import TRACE_URL_ENV
from .introspection import AgentInspector, _time
from .rendering import TemplateRenderer

if TYPE_CHECKING:
    from ..agent import Agent

logger = logging.getLogger("spade.Web")

STATIC_PATH = Path(__file__).resolve().parent.parent / "static"

# events of all the agents kept by the view (the agents keep their own)
DEFAULT_SIZE = 20000
DEFAULT_LIMIT = 1000
# the agents listed as those that an agent waits for at its barrier
_WAITING_FOR_SHOWN = 20
# the agents listed as those that wait at a barrier with a coordinator
_WAITING_SHOWN = 5000


def _bare(jid: Any) -> str | None:
    if not jid:
        return None
    return str(JID(str(jid)).bare) or None


class SystemEvent:
    """An event of an agent (or of the process: ``agent`` is None), numbered in the view."""

    __slots__ = ("id", "agent", "event")

    def __init__(self, id: int, agent: str | None, event: Event) -> None:
        self.id = id
        self.agent = agent
        self.event = event

    def to_dict(self) -> dict[str, Any]:
        data = self.event.to_dict()
        data["local_id"] = data["id"]
        data["id"] = self.id
        data["agent"] = self.agent
        return data


class SystemMonitor:
    """
    Follows the events of every agent of the container (and of the process): it keeps
    the last ``size`` of them, counts the messages between each pair of agents and
    sends the new events to its subscriptions.
    """

    def __init__(
        self, container: Container | None = None, size: int = DEFAULT_SIZE
    ) -> None:
        self.container = container or Container()
        self.events: deque[SystemEvent] = deque(maxlen=size)
        self.last_id = 0
        # messages between two agents (sender, receiver): how many, the last one
        self.edges: Counter[tuple[str, str]] = Counter()
        self.edge_last: dict[tuple[str, str], str] = {}
        self.agents: dict[str, "Agent"] = {}  # every agent seen (even stopped ones)
        # every barrier seen: an agent forgets its barrier when it stops (e.g. when
        # the barrier times out), the view does not
        self._barriers: dict[int, Any] = {}
        self._listening: dict[str, Any] = {}  # jid: the listener of its events
        self._queues: set[asyncio.Queue[SystemEvent | None]] = set()
        self._process_listener = self._listener(None)
        self.started = False

    def start(self) -> None:
        if self.started:
            return
        self.started = True
        self.container.add_listener(self._on_agent)
        self.container.events.add_listener(self._process_listener)
        for agent in self.container.agents:
            self._follow(agent)

    def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        self.container.remove_listener(self._on_agent)
        if self._process_listener in self.container.events._listeners:
            self.container.events.remove_listener(self._process_listener)
        for jid, listener in self._listening.items():
            agent = self.agents.get(jid)
            if agent is not None and listener in agent.events._listeners:
                agent.events.remove_listener(listener)
        self._listening.clear()
        for queue in tuple(self._queues):
            self._close(queue)

    def _on_agent(self, agent: "Agent", registered: bool) -> None:
        if registered:
            self._follow(agent)

    def _follow(self, agent: "Agent") -> None:
        if getattr(agent, "events", None) is None:  # pragma: no cover (not built yet)
            return
        jid = str(agent.jid.bare)
        self.agents[jid] = agent
        self._remember_barrier(agent)
        if jid in self._listening:
            return
        # the events it had before (e.g. it started before the view)
        for event in agent.events.list():
            self._add(jid, event, live=False)
        listener = self._listener(jid)
        self._listening[jid] = listener
        agent.events.add_listener(listener)

    def _listener(self, jid: str | None) -> Any:
        def listener(event: Event) -> None:
            self._add(jid, event)

        return listener

    def _remember_barrier(self, agent: "Agent | None") -> None:
        barrier = getattr(agent, "_barrier", None)
        if barrier is not None:
            self._barriers.setdefault(id(barrier), barrier)

    def _add(self, jid: str | None, event: Event, live: bool = True) -> None:
        if jid is not None and event.kind.startswith("barrier."):
            self._remember_barrier(self.agents.get(jid))
        self.last_id += 1
        item = SystemEvent(self.last_id, jid, event)
        self.events.append(item)
        self._count(jid, event)
        if live:
            for queue in tuple(self._queues):
                try:
                    queue.put_nowait(item)
                except asyncio.QueueFull:
                    logger.warning("System view stream too slow: it is closed")
                    self._close(queue)

    def _count(self, jid: str | None, event: Event) -> None:
        msg = event.message
        if msg is None or jid is None:
            return
        sender = _bare(msg.sender) if not msg.empty_sender() else None
        to = _bare(msg.to) if not msg.empty_to() else None
        if event.kind == EventKind.MESSAGE_SENT:
            edge = (sender or jid, to or "?")
        elif event.kind in (EventKind.MESSAGE_RECEIVED, EventKind.MESSAGE_UNMATCHED):
            # a message of an agent of the process is counted when it is sent
            if sender in self._listening:
                return
            edge = (sender or "?", to or jid)
        else:
            return
        self.edges[edge] += 1
        self.edge_last[edge] = event.to_dict()["time"]

    def subscribe(self, maxsize: int = 2000) -> "asyncio.Queue[SystemEvent | None]":
        queue: asyncio.Queue[SystemEvent | None] = asyncio.Queue(maxsize=maxsize)
        self._queues.add(queue)
        return queue

    def unsubscribe(self, queue: "asyncio.Queue[SystemEvent | None]") -> None:
        self._queues.discard(queue)

    def _close(self, queue: "asyncio.Queue[SystemEvent | None]") -> None:
        self._queues.discard(queue)
        try:
            queue.put_nowait(None)
        except asyncio.QueueFull:
            queue.get_nowait()
            queue.put_nowait(None)

    def list(
        self,
        since: int | None = None,
        kinds: Iterable[str] | None = None,
        agent: str | None = None,
        limit: int | None = None,
        each: int | None = None,
    ) -> list[SystemEvent]:
        """The events kept, oldest first (``each``: the last ones of each family)."""
        kinds = tuple(kinds) if kinds else None
        result = [
            e
            for e in self.events
            if (not since or e.id > since)
            and (not kinds or e.event.matches(kinds))
            and (agent is None or e.agent == agent)
        ]
        if each is not None:
            counts: Counter[str] = Counter()
            kept = []
            for e in reversed(result):
                family = e.event.kind.split(".", 1)[0]
                if counts[family] < each:
                    counts[family] += 1
                    kept.append(e)
            result = kept[::-1]
        if limit is not None:
            result = result[-limit:] if limit > 0 else []
        return result

    # What the view shows

    def agent_info(self, agent: "Agent") -> dict[str, Any]:
        summary = AgentInspector(agent).summary()
        web = agent.web
        url = None
        if web.is_started() and web.port:
            host = web.hostname or "localhost"
            url = f"http://{'localhost' if host in ('0.0.0.0', '::') else host}:{web.port}/spade/"
        plugins = sorted(
            {
                cls.__module__.split(".")[0]
                for cls in type(agent).__mro__
                if cls.__module__.split(".")[0] not in ("spade", "builtins", "__main__")
            }
            | set(web.dashboard.extensions)
        )
        return {
            **summary,
            "jid": str(agent.jid.bare),
            "web": url,
            "plugins": plugins,
            "in_container": self.container.has_agent(str(agent.jid)),
        }

    def barriers(self) -> "builtins.list[dict[str, Any]]":
        """The barriers of the agents of the process, with who waits for whom."""
        for agent in self.agents.values():
            self._remember_barrier(agent)
        infos = [self._barrier_info(barrier) for barrier in self._barriers.values()]
        trees: dict[int, Any] = {}
        hosts = []
        references: dict[tuple[str, str], builtins.list[Agent]] = {}
        for agent in self.agents.values():
            hub = getattr(agent, "_barrier_hub", None)
            if hub is None:
                continue
            for tree in hub.trees.values():
                trees.setdefault(id(tree), tree)
            hosts.extend(hub.hosted.values())
            for key in hub.used:
                if key[0] not in self.agents:  # else its coordinator shows it all
                    references.setdefault(key, []).append(agent)
        for tree in trees.values():
            infos.append(self._rounds_info(tree))
        infos.extend(self._host_info(host) for host in hosts)
        infos.extend(
            self._reference_info(key, agents) for key, agents in references.items()
        )
        return infos

    def _rounds_info(self, tree: Any) -> dict[str, Any]:
        """A tree that its agents wait at (barrier.wait()): its last round."""
        number = tree.round
        info = self._barrier_info(tree._rounds[number])
        info["name"] = tree.name
        info["timeout"] = tree.timeout
        return info

    def _host_info(self, host: Any) -> dict[str, Any]:
        """A barrier by number or an open group that an agent here coordinates."""
        barrier = host.barrier
        order = list(host.waiting)
        waiting = [
            {
                "jid": jid,
                "local": jid in self.agents,
                "arrived_at": _time(host.arrived_at.get(jid)),
                "member": jid in host.members,
            }
            for jid in order[:_WAITING_SHOWN]
        ]
        members = [
            {
                "jid": jid,
                "local": jid in self.agents,
                "arrived": jid in host.waiting,
                "arrived_at": _time(host.arrived_at.get(jid)),
            }
            for jid in sorted(host.members)
        ]
        history = []
        for past in host.history:
            started, released = past["started_at"], past["released_at"]
            history.append(
                {
                    **past,
                    "started_at": _time(started),
                    "released_at": _time(released),
                    "seconds": (
                        (released - started).total_seconds() if started else None
                    ),
                }
            )
        return {
            "name": barrier.name,
            "mode": barrier.mode,
            "coordinator": barrier.coordinator,
            "parties": barrier.parties,
            "generation": host.generation,
            "needed": host.needed,
            "arrived": host.counted,
            "waiting": waiting,
            "waiting_more": max(0, len(order) - _WAITING_SHOWN),
            "members": members,
            # who joined and left the open group since its last release
            "joined": list(host._joined),
            "left": list(host._left),
            "history": history[::-1],  # the last one first
            "started_at": _time(host.started_at),
            "timeout": barrier.timeout,
        }

    def _reference_info(
        self, key: tuple[str, str], agents: "builtins.list[Agent]"
    ) -> dict[str, Any]:
        """A barrier of an agent of another process that agents here use."""
        coordinator, name = key
        parties = []
        for agent in agents:
            hub = agent._barrier_hub
            wait = hub.waits.get(key)
            last = hub.last.get(key)
            parties.append(
                {
                    "jid": hub.jid,
                    # counted by the coordinator, unknown to it, or no answer yet
                    "state": wait.state if wait is not None else "idle",
                    "since": _time(wait.since) if wait is not None else None,
                    "member": key in hub.joined,
                    "last": (
                        {"generation": last.generation, "index": last.index}
                        if last is not None
                        else None
                    ),
                }
            )
        return {
            "name": name,
            "mode": "reference",
            "coordinator": coordinator,
            "parties": parties,
        }

    def _barrier_info(self, barrier: Any) -> dict[str, Any]:
        missing = barrier.missing
        # the agents that each waiting agent waits for: the same for all, so only
        # the first ones are listed (a barrier may have thousands of agents)
        shown = sorted(missing)[: _WAITING_FOR_SHOWN + 1]
        # the agents whose part of the tree has all arrived: those known to be
        # ready and those below them (a parent comes before its children)
        complete: set[str] = set()
        parties = []
        for jid in sorted(barrier.jids):
            parent = barrier.parent(jid)
            if barrier.released or jid in barrier._ready or parent in complete:
                complete.add(jid)
            agent = self.agents.get(jid)
            participant = barrier._participants.get(jid)
            at_start = getattr(agent, "_barrier", None) is barrier
            joined = agent is not None and (at_start or participant is not None)
            if at_start and agent is not None and agent.waiting_at_barrier:
                state = "waiting"
            elif not at_start and joined and not barrier.released:
                state = "waiting"
            elif joined and barrier.released:
                state = "released"
            elif jid in barrier.arrived:
                state = "arrived"
            elif joined:
                state = "starting"  # it has not connected yet
            else:
                state = "missing"
            waiting_for: list[str] = []
            more = 0
            if state == "waiting":
                others = [other for other in shown if other != jid]
                waiting_for = others[:_WAITING_FOR_SHOWN]
                more = len(missing) - (jid in missing) - len(waiting_for)
            parties.append(
                {
                    "jid": jid,
                    "local": agent is not None,  # an agent of this process
                    "state": state,
                    "arrived_at": _time(barrier.arrived_at.get(jid)),
                    # the agents that this one is waiting for
                    "waiting_for": waiting_for,
                    "waiting_for_more": more,  # and how many more
                    # the tree of the barrier: who tells this one when to begin
                    "parent": parent,
                    # whether it and all the agents below it in the tree arrived
                    "subtree_ready": jid in complete,
                }
            )
        return {
            "name": barrier.name,
            "mode": "tree",
            "round": barrier._round,  # 0: the start of the agents
            "parties": parties,
            "arrived": len(barrier.arrived),
            "missing": sorted(missing),
            "released": barrier.released,
            "released_at": _time(barrier.released_at),
            "timed_out": barrier.timed_out,
            "timeout": barrier.timeout,
            "fanout": barrier.fanout,
        }

    def graph(self) -> dict[str, Any]:
        agents = set(self.agents)
        nodes = {jid: {"jid": jid, "local": True} for jid in sorted(agents)}
        edges = []
        for (source, dest), count in self.edges.items():
            for jid in (source, dest):
                if jid not in nodes:
                    nodes[jid] = {"jid": jid, "local": False}
            edges.append(
                {
                    "source": source,
                    "dest": dest,
                    "count": count,
                    "last": self.edge_last.get((source, dest)),
                }
            )
        return {"nodes": list(nodes.values()), "edges": edges}


def xmpp_clients() -> list[dict[str, Any]] | None:
    """
    The clients connected to the XMPP server of this process (PyJabber), or None if
    it does not run one.
    """
    try:
        from pyjabber.network.ConnectionManager import ConnectionManager
    except ImportError:  # pragma: no cover (PyJabber is a dependency of SPADE)
        return None
    clients = []
    for peer, client in dict(ConnectionManager._peerList).items():
        jid = getattr(client, "jid", None)
        clients.append(
            {
                "jid": str(jid) if jid else None,
                "bare": _bare(jid) if jid else None,
                "online": bool(getattr(client, "online", False)),
                "peer": ":".join(str(p) for p in peer)
                if isinstance(peer, tuple)
                else str(peer),
            }
        )
    clients.sort(key=lambda c: (c["bare"] or "~", c["jid"] or ""))
    return clients


class SystemWeb:
    """
    The web server of the view of the whole process (see the module): pages at ``/``,
    JSON API at ``/api/``.
    """

    def __init__(
        self,
        container: Container | None = None,
        xmpp_server: dict[str, Any] | None = None,
        size: int = DEFAULT_SIZE,
    ) -> None:
        """
        Args:
            container: the container whose agents are shown (the one of the process).
            xmpp_server: if the process runs the XMPP server, its host and ports
                (``{"host": ..., "client_port": ...}``): its clients are shown.
            size: how many events of all the agents are kept.
        """
        self.monitor = SystemMonitor(container, size)
        self.xmpp_server = xmpp_server
        self.auth = TokenAuth("The SPADE system view")
        self.auth.home = "/"
        self.renderer = TemplateRenderer()
        self.app = aioweb.Application(middlewares=[self.auth.middleware])
        self.hostname: str | None = None
        self.port: int | None = None
        self.runner: AppRunner | None = None
        self.started_at = datetime.datetime.now()
        self.trace_url: str | None = None
        self._streams: set[asyncio.Queue[SystemEvent | None]] = set()
        self._routes()

    @property
    def url(self) -> str | None:
        if self.port is None:
            return None
        host = self.hostname or "localhost"
        if host in ("0.0.0.0", "::"):
            host = "localhost"
        return f"http://{host}:{self.port}/"

    def _routes(self) -> None:
        router = self.app.router
        router.add_static("/spade/static", STATIC_PATH, name="spade_static")
        router.add_get("/", self.page)
        router.add_get("/api/system", self.get_system)
        router.add_get("/api/events", self.get_events)
        router.add_get("/api/events/stream", self.stream_events)
        router.add_get("/api/events/export", self.export_events)
        router.add_get("/api/graph", self.get_graph)
        router.add_get("/api/barriers", self.get_barriers)
        router.add_get("/api/agents/{jid}", self.get_agent)
        router.add_post("/api/agents/{jid}/stop", self.stop_agent)

    async def start(
        self,
        hostname: str | None = None,
        port: int = 10000,
        token: str | bool | None = None,
        log_level: int | str | None = None,
        trace_url: str | None = None,
    ) -> None:
        """
        Starts the web server of the view (in the running event loop).

        Args:
            hostname: the host name to listen from (``localhost`` by default).
            port: the port to listen from.
            token: the access token (see ``WebApp.start()``).
            log_level: the lowest level of the logs shown (see ``spade.logs.install()``).
            trace_url: the address of a trace, with ``{trace_id}`` (see
                ``WebApp.start()``).
        """
        from .. import logs

        self.hostname = hostname or "localhost"
        self.port = port
        self.auth.configure(token, port)
        self.trace_url = trace_url
        if self.auth.token is None and not is_local(self.hostname):
            logger.warning(
                "The system view listens on %s without a token: anyone who can "
                "reach it can control the agents (use a token)",
                self.hostname,
            )
        logs.install(log_level)
        self.monitor.start()
        self.runner = aioweb.AppRunner(self.app)
        await self.runner.setup()
        site = aioweb.TCPSite(self.runner, self.hostname, self.port)
        await site.start()
        if self.auth.generated:
            logger.warning("SPADE system view: %s?token=%s", self.url, self.auth.token)
        else:
            logger.info("SPADE system view: %s", self.url)

    async def stop(self) -> None:
        self.monitor.stop()
        if self.runner is not None:
            await self.runner.cleanup()
            self.runner = None

    def is_started(self) -> bool:
        return self.runner is not None

    # Pages

    async def page(self, request: aioweb.Request) -> aioweb.Response:
        from .. import __version__

        text = self.renderer.render(
            "internal_tpl_system.html",
            {
                "static": "/spade/static",
                "spade_version": __version__,
                "trace_url": self.trace_url or os.environ.get(TRACE_URL_ENV) or None,
                "boot": {"xmpp_server": self.xmpp_server is not None},
            },
        )
        return aioweb.Response(text=text, content_type="text/html")

    # API

    def _agent(self, request: aioweb.Request) -> "Agent":
        jid = _bare(request.match_info["jid"])
        agent = self.monitor.agents.get(jid or "")
        if agent is None:
            raise json_error(aioweb.HTTPNotFound, f"Agent {jid} not found")
        return agent

    async def get_system(self, request: aioweb.Request) -> aioweb.Response:
        from .. import __version__, logs

        monitor = self.monitor
        agents = [monitor.agent_info(a) for _, a in sorted(monitor.agents.items())]
        server = None
        if self.xmpp_server is not None:
            server = {**self.xmpp_server, "clients": xmpp_clients() or []}
        return json_response(
            {
                "version": __version__,
                "started_at": self.started_at.astimezone().isoformat(
                    timespec="seconds"
                ),
                "agents": agents,
                "server": server,
                "log_level": logs.effective_level(),
                "last_id": monitor.last_id,
                "messages": sum(monitor.edges.values()),
                "barriers": len(monitor.barriers()),
            }
        )

    def _events(self, request: aioweb.Request, limit: int | None) -> list[SystemEvent]:
        query = request.query
        given = _int(query.get("limit"), "limit")
        each = _int(query.get("each"), "each")
        return self.monitor.list(
            since=_int(query.get("since"), "since"),
            kinds=_kinds(query.get("kind")),
            agent=_bare(query["agent"]) if query.get("agent") else None,
            limit=given if given is not None else (None if each else limit),
            each=each,
        )

    async def get_events(self, request: aioweb.Request) -> aioweb.Response:
        events = self._events(request, DEFAULT_LIMIT)
        return json_response(
            {
                "last_id": self.monitor.last_id,
                "events": [e.to_dict() for e in events],
            }
        )

    async def export_events(self, request: aioweb.Request) -> aioweb.Response:
        events = self._events(request, None)
        text = "".join(_dumps(e.to_dict()) + "\n" for e in events)
        return aioweb.Response(
            text=text,
            content_type="application/x-ndjson",
            headers={
                "Content-Disposition": 'attachment; filename="spade-events.jsonl"'
            },
        )

    async def stream_events(self, request: aioweb.Request) -> aioweb.StreamResponse:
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
        queue = self.monitor.subscribe()
        last = since or 0
        try:
            await response.write(b"retry: 2000\n\n")
            if since is not None:
                for old in self.monitor.list(since=since, kinds=kinds):
                    await self._write(response, old)
                    last = old.id
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), HEARTBEAT)
                except TimeoutError:
                    await response.write(b": ping\n\n")
                    continue
                if item is None:
                    break
                if item.id > last and (not kinds or item.event.matches(kinds)):
                    await self._write(response, item)
                    last = item.id
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self.monitor.unsubscribe(queue)
        return response

    @staticmethod
    async def _write(response: aioweb.StreamResponse, item: SystemEvent) -> None:
        data = _dumps(item.to_dict())
        await response.write(f"id: {item.id}\ndata: {data}\n\n".encode())

    async def get_graph(self, request: aioweb.Request) -> aioweb.Response:
        return json_response(self.monitor.graph())

    async def get_barriers(self, request: aioweb.Request) -> aioweb.Response:
        return json_response(self.monitor.barriers())

    async def get_agent(self, request: aioweb.Request) -> aioweb.Response:
        agent = self._agent(request)
        inspector = AgentInspector(agent)
        return json_response(
            {
                "agent": self.monitor.agent_info(agent),
                "behaviours": inspector.behaviours(),
                "contacts": inspector.contacts(),
            }
        )

    @action
    async def stop_agent(self, request: aioweb.Request) -> aioweb.Response:
        agent = self._agent(request)
        if not agent.is_alive():
            raise json_error(aioweb.HTTPConflict, "The agent is not started")
        logger.warning("Stopping agent %s from the system view.", agent.jid)
        agent.submit(agent.stop())
        return json_response({"stopping": True})
