# Presence notification

One of the most distinctive features of SPADE agents is their ability to keep a list of contacts (friends) and to be
notified in real time when their contacts connect, disconnect or change their status. This feature comes from instant
messaging and, thanks to XMPP, SPADE agents have it out of the box: before sending a request, an agent can know
whether the receiver is available, busy or offline.

## The presence manager

Every agent has a presence manager, `agent.presence` (also available in its behaviours as `self.presence`). It sets
the presence of the agent, keeps its list of contacts, handles the subscriptions to other agents and notifies the
changes of presence of the contacts.

A presence is a `PresenceInfo` with four attributes: **type**, **show**, **status** and **priority**.

### Type and show: is the agent available?

The **type** (`PresenceType`) says whether the agent is connected and can receive messages:

| `PresenceType` | Meaning |
| --- | --- |
| `AVAILABLE` | The agent is connected and can receive messages. |
| `UNAVAILABLE` | The agent is disconnected, or not able to receive messages. |

The **show** (`PresenceShow`) says *how available* an available agent is:

| `PresenceShow` | Meaning |
| --- | --- |
| `CHAT` | Actively interested in chatting (i.e. receiving messages). |
| `AWAY` | Temporarily away: it can receive messages, which will probably be attended later. |
| `EXTENDED_AWAY` | Away for an extended period ("xa"). |
| `DND` | Busy: do not disturb. |
| `NONE` | No show: available, with no more detail. It is the show of an unavailable presence. |

An agent sets its presence with `set_presence()`. All its arguments are optional:

```python
from spade.presence import PresenceShow, PresenceType

agent.presence.set_presence(
    presence_type=PresenceType.AVAILABLE,  # availability (default: AVAILABLE)
    show=PresenceShow.CHAT,                # show (default: CHAT)
    status="Lunch",                        # status message
    priority=2,                            # priority of this connection
)

agent.presence.set_available()    # shortcut: available
agent.presence.set_unavailable()  # shortcut: unavailable (and show NONE)
```

!!! warning
    If you set your presence to *unavailable*, the only possible show is `PresenceShow.NONE`.

And it reads its current presence with:

```python
agent.presence.get_presence()   # its PresenceInfo (None if it has not been set yet)
agent.presence.is_available()   # True if it is available
agent.presence.get_show()       # its PresenceShow
agent.presence.get_status()     # its status message
agent.presence.get_priority()   # its priority
```

### Status

The **status** is a text that explains the current status of the agent in natural language (e.g. `"Working on SPADE
agents"`). It is sent to the contacts with the presence.

### Priority

An agent (indeed any XMPP user) can have several connections to an XMPP server at the same time, each one with its own
*resource*. The **priority** of each connection, an integer between -128 and +127, establishes which one receives the
messages sent to the bare JID of the agent.

## The contact list

Every agent to which an agent is subscribed is in its *contact list*. `get_contacts()` returns it: a `dict` whose keys
are the JIDs of the contacts (strings, without resource) and whose values are `Contact` objects, with the information
of each contact (its JID, name, subscription, groups and presence):

```python
>>> contacts = agent.presence.get_contacts()
>>> contacts["friend@localhost"]
Contact(JID: friend@localhost, Name: friend@localhost, Presence: PresenceInfo(Type: PresenceType.AVAILABLE, Show: PresenceShow.CHAT, Status: Working, Priority: 0))
```

```python
contact = agent.presence.get_contact("friend@localhost")  # raises ContactNotFound if it is not a contact
contact.is_available()     # whether any of its connections (resources) is available
contact.is_subscribed()    # whether the agent is subscribed to it
contact.get_presence()     # its current PresenceInfo (the one of a resource: get_presence("resource"))
```

An agent with no contacts gets an empty dictionary.

## Subscriptions

To be notified of the presence of another agent, an agent must **subscribe** to it, and the other agent must approve
the subscription. Subscriptions go in one direction: if both agents want to see each other, both must subscribe.

```python
agent.presence.subscribe("friend@localhost")             # ask to subscribe to a contact
agent.presence.approve_subscription("friend@localhost")  # approve a subscription request
agent.presence.unsubscribe("friend@localhost")           # stop seeing its presence
```

!!! tip "Approving all requests"
    To approve every subscription request automatically, set `agent.presence.approve_all = True`.

## Presence handlers

The presence manager calls these handlers when something happens. Assign your own functions to them (they can be
normal functions or coroutines):

| Handler | Called when | Arguments |
| --- | --- | --- |
| `on_available` | A contact becomes available, or changes its show or status. | `peer_jid, presence_info, last_presence` |
| `on_unavailable` | A contact becomes unavailable. | `peer_jid, presence_info, last_presence` |
| `on_subscribe` | Someone asks to subscribe to the agent. | `peer_jid` |
| `on_subscribed` | A contact approved the subscription of the agent. | `peer_jid` |
| `on_unsubscribe` | A contact unsubscribes from the agent. | `peer_jid` |
| `on_unsubscribed` | A contact removed the subscription of the agent. | `peer_jid` |
| `on_presence_received` | Any presence is received. | `presence` (the slixmpp stanza) |

In `on_available` and `on_unavailable`, `peer_jid` is the full JID of the contact (with its resource),
`presence_info` its new presence and `last_presence` its previous one (or `None`):

```python
def my_on_available_handler(peer_jid, presence_info, last_presence):
    print(f"My friend {peer_jid} is now {presence_info.show.value}")
    if last_presence:
        print(f"Previous state was: {last_presence.show.value}")

agent.presence.on_available = my_on_available_handler


def my_on_subscribe_handler(peer_jid):
    if i_want_to_approve_the_request:
        agent.presence.approve_subscription(peer_jid)

agent.presence.on_subscribe = my_on_subscribe_handler
```

## Example

Two agents become friends: `agent1` subscribes to `agent2`, which approves the request and subscribes to `agent1` too.
Then each one is notified that the other is available:

```python
import asyncio

import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.presence import PresenceShow, PresenceType


class Agent1(Agent):
    class Behav1(OneShotBehaviour):
        def on_available(self, peer_jid, presence_info, last_presence):
            print(f"[{self.agent.name}] {peer_jid} is available ({presence_info.show.value})")

        def on_subscribed(self, peer_jid):
            print(f"[{self.agent.name}] {peer_jid} accepted my subscription")

        async def run(self):
            self.presence.on_available = self.on_available
            self.presence.on_subscribed = self.on_subscribed
            self.presence.set_presence(
                presence_type=PresenceType.AVAILABLE,
                show=PresenceShow.CHAT,
                status="Ready to chat",
            )
            self.presence.subscribe(self.get("friend"))

    async def setup(self):
        self.add_behaviour(self.Behav1())


class Agent2(Agent):
    class Behav2(OneShotBehaviour):
        def on_available(self, peer_jid, presence_info, last_presence):
            print(f"[{self.agent.name}] {peer_jid} is available ({presence_info.show.value})")

        def on_subscribe(self, peer_jid):
            print(f"[{self.agent.name}] {peer_jid} asked for subscription. Let's approve it")
            self.presence.approve_subscription(peer_jid)
            self.presence.subscribe(peer_jid)  # and subscribe to it too

        async def run(self):
            self.presence.on_available = self.on_available
            self.presence.on_subscribe = self.on_subscribe
            self.presence.set_presence(
                presence_type=PresenceType.AVAILABLE,
                show=PresenceShow.CHAT,
                status="Ready to chat",
            )

    async def setup(self):
        self.add_behaviour(self.Behav2())


async def main():
    agent2 = Agent2("agent2@localhost", "password")
    await agent2.start()
    agent1 = Agent1("agent1@localhost", "password")
    agent1.set("friend", "agent2@localhost")
    await agent1.start()

    await asyncio.sleep(3)
    print(f"[agent1] contacts: {list(agent1.presence.get_contacts())}")
    print(f"[agent2] contacts: {list(agent2.presence.get_contacts())}")
    await agent1.stop()
    await agent2.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python presence.py
[agent2] agent1@localhost asked for subscription. Let's approve it
[agent1] agent2@localhost accepted my subscription
[agent1] agent2@localhost/cef27d02-... is available (chat)
[agent2] agent1@localhost/77d56217-... is available (chat)
[agent1] contacts: ['agent2@localhost']
[agent2] contacts: ['agent1@localhost']
```
