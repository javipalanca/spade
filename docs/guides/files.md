# Sending files

Messages are meant for short contents. To share large files (documents, images, datasets...), SPADE agents use HTTP
File Upload ([XEP-0363](https://xmpp.org/extensions/xep-0363.html)): the sender uploads the file to an HTTP service of
the XMPP server and sends the URL of the file to the receiver, which downloads it. This is more efficient and robust
than serializing the file in the XMPP messages.

```mermaid
sequenceDiagram
    participant S as Sender agent
    participant X as XMPP server<br/>(HTTP upload service)
    participant R as Receiver agent
    S->>X: upload the file (HTTP)
    X-->>S: URL of the file
    S->>R: message (performative "0363", url)
    R->>X: download the file (HTTP)
```

## Requirements

- The XMPP server must support HTTP File Upload (`urn:xmpp:http:upload:0`), and allow the agents to upload files.
- The built-in server of SPADE ([embedded](../getting-started/xmpp-server.md#embedded-server) or `spade run`) supports
  it without extra configuration (its HTTP service listens on port 9090). For a dedicated server, enable its HTTP
  upload component (e.g. `http_file_share` in Prosody).

## Sending and receiving a file

The methods of the behaviours to share files are:

| Method | What it does |
| --- | --- |
| `await self.upload_and_send_file(to, filename, input_file)` | Uploads the file and sends its URL to `to`. Returns the URL (or `None` if the upload failed). |
| `await self.upload_file(filename, input_file)` | Only uploads the file. Returns its URL (or `None`). |
| `await self.send_file(to, url)` | Only sends the URL of an uploaded file to `to`. |
| `await self.download_file(url, dest_path)` | Downloads a file into the directory `dest_path` (the current one if `None`). Returns the path of the file (or `None` if the download failed). |

`filename` is the path of the file to upload, or only its name if you give the file itself (opened in binary mode) as
`input_file`.

The message with the URL has the metadata `performative` = `"0363"` and `url` = the URL of the file: the receiver can
select these messages with a template. In this example, an agent shares a file `report.txt` with another agent, which
downloads it into the `downloads` directory:

```python
import spade
from spade.agent import Agent
from spade.behaviour import OneShotBehaviour
from spade.template import Template


class SharerAgent(Agent):
    class ShareBehaviour(OneShotBehaviour):
        async def run(self):
            with open("report.txt", "rb") as file:
                url = await self.upload_and_send_file(
                    to="receiver@localhost", filename="report.txt", input_file=file
                )
            print(f"File uploaded to {url}")

    async def setup(self):
        self.add_behaviour(self.ShareBehaviour())


class ReceiverAgent(Agent):
    class ReceiveFileBehaviour(OneShotBehaviour):
        async def run(self):
            msg = await self.receive(timeout=10)
            if msg:
                url = msg.get_metadata("url")
                path = await self.download_file(url, "downloads")
                print(f"File downloaded to {path}: {path.read_text()!r}")
            await self.agent.stop()

    async def setup(self):
        template = Template(metadata={"performative": "0363"})
        self.add_behaviour(self.ReceiveFileBehaviour(), template)


async def main():
    receiver = ReceiverAgent("receiver@localhost", "password")
    await receiver.start()
    sharer = SharerAgent("sharer@localhost", "password")
    await sharer.start()

    await spade.wait_until_finished(receiver)
    await sharer.stop()


if __name__ == "__main__":
    spade.run(main(), embedded_xmpp_server=True)
```

```console
$ python files.py
File uploaded to http://localhost:9090/upload/1s9MJJwF/report.txt
File downloaded to downloads/report.txt: 'Hello from a file\n'
```

The URL of an uploaded file can be reused: send it to other agents with `send_file()`, while the server keeps the file
(e.g. until it restarts). To upload a file once and send it to several agents:

```python
class ShareWithAll(OneShotBehaviour):
    async def run(self):
        with open("report.txt", "rb") as file:
            url = await self.upload_file(filename="report.txt", input_file=file)
        if url:
            for receiver in ["agent1@localhost", "agent2@localhost"]:
                await self.send_file(to=receiver, url=url)
```

!!! note
    If the upload or the download fails (no upload service, a file too big for the server, an HTTP error...), the
    error is logged and the method returns `None`. `download_file()` raises `ValueError` if `dest_path` is not an
    existing directory.
