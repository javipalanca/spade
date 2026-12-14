# Benchmarks

Scripts that measure where SPADE spends its time. They print a line per result, so a change can be measured before and
after it. Run them from the root of the repository with `uv run python benchmarks/<script>.py`.

| Script | What it measures | Needs a server |
| --- | --- | --- |
| `micro.py` | The pieces of a message (`Message()`, `prepare()`, `from_node()`) and of an agent (`XMPPClient`, `Agent`). | No |
| `local_messages.py` | Messages between agents of the same process: sending, and draining a mailbox where they piled up. | No |
| `xmpp_messages.py` | Messages through the XMPP server between two processes, with or without metadata. | Yes |
| `startup.py` | Starting (connecting, registering, logging in) and stopping many agents. | Yes |

Start the server first for the last two: `uv run spade run --memory`. The numbers depend on the machine and on the
server: with `spade run` (pyjabber, in Python) the server is usually the limit when many agents start at once.
