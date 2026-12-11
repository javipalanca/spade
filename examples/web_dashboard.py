"""
A small multi-agent system to explore the web interface of SPADE.

A buyer agent (``buyer``) negotiates with two sellers using a finite-state machine:
it sends a call for proposals (cfp), collects the proposals, accepts the cheapest one
and starts again. Meanwhile it answers the questions of a client, sends a periodic
heartbeat, publishes its own events (``negotiation.*``) and receives some messages
that none of its behaviours accepts. The sellers change their presence now and then,
and another agent asks to subscribe to the presence of the buyer (approve it or
reject it from the Presence page). The agents log what they do (see the Logs pages).

Run it and open http://localhost:9000/ (the view of every agent of the process, with
the XMPP server), http://localhost:10000/spade (the buyer) or
http://localhost:10001/spade (a seller):

    python examples/web_dashboard.py
"""

import asyncio
import json
import logging
import random
import uuid

import click

import spade
from spade.agent import Agent
from spade.behaviour import (
    CyclicBehaviour,
    FSMBehaviour,
    OneShotBehaviour,
    PeriodicBehaviour,
    State,
)
from spade.message import Message
from spade.presence import PresenceShow
from spade.template import Template

DOMAIN = "localhost"
SELLERS = [f"seller1@{DOMAIN}", f"seller2@{DOMAIN}"]
PRODUCTS = ["apples", "pears", "oranges", "plums"]

logger = logging.getLogger("market")


class Negotiation(FSMBehaviour):
    """Buys a product from the cheapest seller (contract net protocol)."""

    async def on_start(self):
        self.agent.set("round", 0)


class Start(State):
    """Chooses what to buy."""

    async def run(self):
        await asyncio.sleep(2)
        self.agent.set("round", self.agent.get("round") + 1)
        self.agent.set("product", random.choice(PRODUCTS))
        self.agent.set("thread", str(uuid.uuid4()))
        logger.info(
            "Round %s: buying %s", self.agent.get("round"), self.agent.get("product")
        )
        self.set_next_state("CFP")


class CallForProposals(State):
    """Asks every seller for a price."""

    async def run(self):
        for seller in SELLERS:
            msg = Message(to=seller, thread=self.agent.get("thread"))
            msg.set_metadata("performative", "cfp")
            msg.set_metadata("ontology", "market")
            msg.body = json.dumps(
                {
                    "product": self.agent.get("product"),
                    "quantity": random.randint(1, 20),
                }
            )
            await self.send(msg)
        self.set_next_state("COLLECT")


class Collect(State):
    """Waits for the proposals of the sellers."""

    async def run(self):
        proposals = {}
        for _ in SELLERS:
            msg = await self.receive(timeout=5)
            if msg is None:
                logger.warning("A seller did not answer in time")
                break
            proposals[str(msg.sender.bare)] = json.loads(msg.body)["price"]
        self.agent.set("proposals", proposals)
        self.set_next_state("DECIDE" if proposals else "START")


class Decide(State):
    """Accepts the cheapest proposal and rejects the others."""

    async def run(self):
        proposals = self.agent.get("proposals")
        best = min(proposals, key=proposals.get)
        logger.info("Accepting %s from %s", proposals[best], best)
        for seller, price in proposals.items():
            msg = Message(
                to=seller,
                thread=self.agent.get("thread"),
                body=json.dumps({"price": price}),
            )
            msg.set_metadata(
                "performative",
                "accept-proposal" if seller == best else "reject-proposal",
            )
            await self.send(msg)
        self.agent.events.publish(
            "negotiation.decision",
            round=self.agent.get("round"),
            product=self.agent.get("product"),
            seller=best,
            price=proposals[best],
            proposals=proposals,
        )
        self.set_next_state("START")


class Answer(CyclicBehaviour):
    """Answers the questions of the clients (query-ref)."""

    async def run(self):
        msg = await self.receive(timeout=10)
        if msg:
            reply = msg.make_reply()
            reply.set_metadata("performative", "inform")
            reply.body = f"I have bought {self.agent.get('round') or 0} times. Last product: {self.agent.get('product')}"
            await self.send(reply)


class Heartbeat(PeriodicBehaviour):
    """Tells the first seller that the buyer is alive."""

    async def run(self):
        msg = Message(to=SELLERS[0], body="ping")
        msg.set_metadata("performative", "inform")
        msg.set_metadata("ontology", "heartbeat")
        await self.send(msg)


class Hello(OneShotBehaviour):
    """Says hello to the sellers once."""

    async def run(self):
        for seller in SELLERS:
            await self.send(Message(to=seller, body="Hello! I am the buyer."))


class Buyer(Agent):
    """Buys products from the sellers, choosing the cheapest proposal."""

    async def setup(self):
        fsm = Negotiation()
        fsm.add_state("START", Start(), initial=True)
        fsm.add_state("CFP", CallForProposals())
        fsm.add_state("COLLECT", Collect())
        fsm.add_state("DECIDE", Decide())
        fsm.add_transition("START", "CFP")
        fsm.add_transition("CFP", "COLLECT")
        fsm.add_transition("COLLECT", "DECIDE")
        fsm.add_transition("COLLECT", "START")
        fsm.add_transition("DECIDE", "START")
        self.add_behaviour(fsm, Template(metadata={"performative": "propose"}))
        self.add_behaviour(Answer(), Template(metadata={"performative": "query-ref"}))
        self.add_behaviour(
            Heartbeat(period=7), Template(metadata={"ontology": "heartbeat"})
        )
        self.add_behaviour(Hello())
        for seller in SELLERS:
            self.presence.subscribe(seller)
        self.presence.set_presence(show=PresenceShow.CHAT, status="Buying fruit")


class Seller(Agent):
    """Sells fruit: it answers each call for proposals with a price."""

    class Sell(CyclicBehaviour):
        """Proposes a price for each call for proposals."""

        async def run(self):
            msg = await self.receive(timeout=10)
            if msg is None:
                return
            if msg.get_metadata("performative") == "cfp":
                await asyncio.sleep(random.uniform(0.2, 1.5))
                reply = msg.make_reply()
                reply.set_metadata("performative", "propose")
                price = round(random.uniform(1, 10), 2)
                logger.debug("Proposing %s to %s", price, msg.sender.bare)
                reply.body = json.dumps({"price": price})
                await self.send(reply)

    class Deals(CyclicBehaviour):
        """Takes note of the proposals accepted and rejected by the buyer."""

        async def run(self):
            msg = await self.receive(timeout=10)
            if msg and msg.get_metadata("performative") == "accept-proposal":
                self.agent.set("sales", (self.agent.get("sales") or 0) + 1)
                logger.info("Sold! %s sales so far", self.agent.get("sales"))

    class Mood(PeriodicBehaviour):
        """Changes its presence now and then."""

        async def run(self):
            show = random.choice(
                [
                    PresenceShow.CHAT,
                    PresenceShow.AWAY,
                    PresenceShow.DND,
                    PresenceShow.CHAT,
                ]
            )
            status = {
                PresenceShow.CHAT: "Open for business",
                PresenceShow.AWAY: "Restocking",
                PresenceShow.DND: "Busy with a customer",
            }[show]
            self.presence.set_presence(show=show, status=status)

    class Gossip(PeriodicBehaviour):
        """Sends the buyer a message that none of its behaviours accepts."""

        async def run(self):
            msg = Message(
                to=f"buyer@{DOMAIN}", body="Have you heard? Prices are going up!"
            )
            msg.set_metadata("performative", "inform")
            await self.send(msg)

    async def setup(self):
        self.presence.approve_all = True
        self.add_behaviour(self.Sell(), Template(metadata={"performative": "cfp"}))
        self.add_behaviour(
            self.Deals(),
            Template(metadata={"performative": "accept-proposal"})
            | Template(metadata={"performative": "reject-proposal"}),
        )
        self.add_behaviour(self.Mood(period=random.uniform(8, 14)))
        if self.name == "seller2":
            self.add_behaviour(self.Gossip(period=15))
        self.presence.set_presence(show=PresenceShow.CHAT, status="Open for business")


class Client(Agent):
    """Asks the buyer how it is doing, in a conversation of its own each time."""

    class Ask(PeriodicBehaviour):
        async def run(self):
            msg = Message(
                to=f"buyer@{DOMAIN}",
                body="How many times have you bought?",
                thread=str(uuid.uuid4()),
            )
            msg.set_metadata("performative", "query-ref")
            await self.send(msg)

    async def setup(self):
        self.add_behaviour(self.Ask(period=11))
        self.presence.subscribe(f"buyer@{DOMAIN}")  # the buyer must approve it


async def main(port, system_port):
    buyer = Buyer(f"buyer@{DOMAIN}", "password")
    sellers = [Seller(jid, "password") for jid in SELLERS]
    client = Client(f"client@{DOMAIN}", "password")
    # they begin together: nobody talks to an agent that does not exist yet
    await spade.start_agents([*sellers, buyer, client], barrier=True)
    buyer.web.start(hostname="localhost", port=port)
    sellers[0].web.start(hostname="localhost", port=port + 1)
    print(f"System: http://localhost:{system_port}/")
    print(f"Buyer:  http://localhost:{port}/spade")
    print(f"Seller: http://localhost:{port + 1}/spade")
    await spade.wait_until_finished(buyer)
    for agent in [client, *sellers]:
        await agent.stop()


@click.command()
@click.option(
    "--port", default=10000, help="The port of the web interface of the buyer."
)
@click.option(
    "--embedded/--no-embedded", default=True, help="Run an XMPP server in this process."
)
@click.option(
    "--system-port", default=9000, help="The port of the view of the whole process."
)
def run(port, embedded, system_port):
    logging.getLogger("market").setLevel(logging.DEBUG)
    spade.run(main(port, system_port), embedded_xmpp_server=embedded, web=system_port)


if __name__ == "__main__":
    run()
