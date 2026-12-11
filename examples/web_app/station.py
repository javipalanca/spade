"""
A web application served by an agent: a weather station.

The station measures the temperature every second (a periodic behaviour) and
serves its own web application, independent of the pages of SPADE:

- ``/``: the page of the station (a template), which updates itself every two
  seconds with the readings of ``/api/readings``;
- ``/api/readings``: the readings, as JSON (for the page, or for other programs);
- ``POST /threshold``: the form that changes the alarm threshold;
- ``/static/``: the styles and the script of the page.

When it is too hot, the station warns its owner, another agent, with a message.
The pages of SPADE, to inspect the agent, are still at ``/spade``.

Run it (with its own XMPP server) and open http://localhost:10000/::

    python examples/web_app/station.py
    python examples/web_app/station.py --no-embedded  # with "spade run" running
"""

import argparse
import datetime
import math
import random
from collections import deque
from pathlib import Path

from aiohttp import web

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, PeriodicBehaviour
from spade.message import Message

HERE = Path(__file__).parent


class Station(Agent):
    """A weather station with a web application."""

    def __init__(self, jid, password, owner, **kwargs):
        super().__init__(jid, password, **kwargs)
        self.owner = owner
        self.readings = deque(maxlen=60)  # (time, temperature), the last minute
        self.alerts = deque(maxlen=10)  # (time, text), the last warnings sent
        self.threshold = 24.0
        self.too_hot = False

    class Measure(PeriodicBehaviour):
        """Reads the thermometer, and warns the owner when it gets too hot."""

        async def run(self):
            station = self.agent
            now = datetime.datetime.now()
            # a simulated thermometer: a slow wave with some noise
            temperature = (
                22 + 3 * math.sin(now.timestamp() / 15) + random.uniform(-0.3, 0.3)
            )
            station.readings.append((now, round(temperature, 1)))

            too_hot = temperature > station.threshold
            if too_hot and not station.too_hot:  # only when it starts being too hot
                text = f"It is {temperature:.1f} °C (more than {station.threshold} °C)"
                await self.send(Message(to=station.owner, body=text))
                station.alerts.appendleft((now, text))
            station.too_hot = too_hot

    # The controllers of the web application. Each one gets the request and returns
    # the data of the page (rendered with its template) or of the JSON answer.

    async def index(self, request):
        """The page of the station (``station.html``)."""
        return self.state()

    async def readings_api(self, request):
        """The readings, as JSON."""
        return self.state()

    async def set_threshold(self, request):
        """The form of the page: it changes the threshold and goes back to the page."""
        form = await request.post()
        try:
            threshold = float(form["threshold"])
        except (KeyError, ValueError):
            raise web.HTTPBadRequest(text="The threshold must be a number") from None
        self.threshold = threshold
        raise web.HTTPFound("/")  # back to the page

    def state(self):
        last = self.readings[-1][1] if self.readings else None
        return {
            "temperature": last,
            "threshold": self.threshold,
            "too_hot": self.too_hot,
            "readings": [
                {"time": t.isoformat(timespec="seconds"), "value": v}
                for t, v in self.readings
            ],
            "alerts": [
                {"time": t.strftime("%H:%M:%S"), "text": text}
                for t, text in self.alerts
            ],
        }

    async def setup(self):
        self.add_behaviour(self.Measure(period=1))

        # the routes are added before the web server starts
        self.web.add_get("/", self.index, "station.html")
        self.web.add_get("/api/readings", self.readings_api, None)  # None: JSON
        self.web.add_post("/threshold", self.set_threshold, None)
        self.web.add_static("/static", HERE / "static")
        self.web.add_menu_entry(
            "Weather station", "/", "activity"
        )  # in the pages of SPADE


class Owner(Agent):
    """The owner of the station: it receives its warnings."""

    class Warnings(CyclicBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)
            if msg:
                print(f"{self.agent.jid} got a warning from {msg.sender}: {msg.body}")

    async def setup(self):
        self.add_behaviour(self.Warnings())


async def main(server, password, port):
    owner = Owner(f"owner@{server}", password)
    station = Station(f"station@{server}", password, owner=f"owner@{server}")
    # they begin together: the station never warns an owner that does not exist yet
    await spade.start_agents([owner, station], barrier=True)
    station.web.start(
        hostname="localhost", port=port, templates_path=HERE / "templates"
    )

    print(f"Weather station: http://localhost:{port}/")
    print(f"Inside the agent: http://localhost:{port}/spade/")
    print("Press Ctrl+C to stop")
    await spade.wait_until_finished(station)
    await owner.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--server", default="localhost", help="XMPP server")
    parser.add_argument("--password", default="secret", help="password of the agents")
    parser.add_argument(
        "--port", type=int, default=10000, help="port of the web application"
    )
    parser.add_argument(
        "--no-embedded",
        dest="embedded",
        action="store_false",
        help="use an XMPP server already running",
    )
    args = parser.parse_args()
    spade.run(
        main(args.server, args.password, args.port), embedded_xmpp_server=args.embedded
    )
