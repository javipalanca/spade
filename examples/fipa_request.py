"""
FIPA Request protocol with FIPAMessageBuilder and FIPAMessageParser.

The ClientAgent (initiator) asks the WeatherAgent (participant) for the temperature
of two cities. The participant answers each request with "agree" (or "refuse"), and
then with "inform" (the temperature) or "failure". Each request is a conversation,
waited for by its own behaviour, whose template matches its conversation-id.

It runs the SPADE XMPP server itself: python examples/fipa_request.py
See the "FIPA-ACL messages" page of the documentation.
"""

import math

import spade
from spade.agent import Agent
from spade.behaviour import CyclicBehaviour, OneShotBehaviour
from spade.fipa_message import FIPAMessageBuilder, FIPAMessageParser
from spade.template import Template


class WeatherAgent(Agent):
    """Participant: it answers the requests for the temperature of a city."""

    TEMPERATURES = {"valencia": 24, "madrid": 18}

    class AnswerRequests(CyclicBehaviour):
        async def reply(self, request, performative, content):
            reply = FIPAMessageBuilder.create_response_message(
                original_msg=request, content=content, performative=performative
            )
            await self.send(reply)

        async def run(self):
            request = await self.receive(timeout=math.inf)
            content = FIPAMessageParser(request).parse_body()
            if content.get("action") != "get-temperature":
                await self.reply(request, "refuse", {"reason": "unknown action"})
                return

            await self.reply(request, "agree", {})  # the request is accepted
            city = content["parameters"]["city"]
            temperature = self.agent.TEMPERATURES.get(city.lower())
            if temperature is None:
                await self.reply(request, "failure", {"reason": f"no data of {city}"})
            else:
                await self.reply(
                    request, "inform", {"city": city, "temperature": temperature}
                )

    async def setup(self):
        # only the requests of the fipa-request protocol
        template = Template(
            metadata={"performative": "request", "protocol": "fipa-request"}
        )
        self.add_behaviour(self.AnswerRequests(), template)


class ClientAgent(Agent):
    """Initiator: it asks for the temperature of some cities."""

    class AskTemperature(OneShotBehaviour):
        def __init__(self, request):
            super().__init__()
            self.request = request

        async def run(self):
            await self.send(self.request)
            city = FIPAMessageParser(self.request).parse_body()["parameters"]["city"]

            reply = await self.receive(timeout=10)
            if reply is not None and reply.get_metadata("performative") == "agree":
                reply = await self.receive(timeout=10)  # the result comes next
            if reply is None:
                print(f"{city}: no answer")
                return

            parser = FIPAMessageParser(reply)
            print(f"{city}: {parser.get_performative()} {parser.parse_body()}")

    async def setup(self):
        for city in ("Valencia", "Paris"):
            request = FIPAMessageBuilder.create_request_message(
                sender=str(self.jid),
                receiver="weather@localhost",
                action="get-temperature",
                parameters={"city": city},
            )
            # the behaviour receives the replies of its conversation only
            conversation = Template(
                metadata={"conversation-id": request.get_metadata("conversation-id")}
            )
            self.add_behaviour(self.AskTemperature(request), conversation)


async def main():
    weather = WeatherAgent("weather@localhost", "secret")
    await weather.start()
    client = ClientAgent("client@localhost", "secret")
    await client.start()

    for behaviour in list(client.behaviours):
        await behaviour.join()
    await client.stop()
    await weather.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
