# Installation

SPADE requires **Python 3.11 or later** (3.11 to 3.14 are supported) and works on Linux, macOS and Windows.

## Stable release

=== "uv (recommended)"

    [uv](https://docs.astral.sh/uv/) manages your Python projects and their dependencies. If you don't have it, see the
    [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/). Create a project and add SPADE
    to it:

    ```bash
    uv init spade-demo
    cd spade-demo
    uv add spade
    ```

    Then run your scripts with `uv run python my_agent.py`.

=== "pip"

    In a [virtual environment](https://docs.python.org/3/library/venv.html):

    ```bash
    python -m venv .venv
    source .venv/bin/activate  # on Windows: .venv\Scripts\activate
    pip install spade
    ```

This installs the latest stable release of SPADE and its dependencies, including the XMPP server
([PyJabber](https://github.com/javipalanca/PyJabber)) that SPADE can run for you.

Check the installation with `spade version`, which prints the installed version of SPADE.

!!! tip "uvloop"
    If [uvloop](https://github.com/MagicStack/uvloop) (or [winloop](https://github.com/Vizonex/Winloop) on Windows)
    is installed, `spade.run()` uses it as the event loop, which is faster than the default one of `asyncio`:
    `uv add uvloop` or `pip install uvloop`.

## Upgrading from an older version

SPADE 4.2 depends on [slixmpp](https://codeberg.org/poezio/slixmpp) again instead of its fork
`slixmpp-multiplatform`. Both install the same `slixmpp` module, so uninstall the fork **before** upgrading:

```bash
pip uninstall slixmpp-multiplatform
pip install --upgrade spade
```

With uv, `uv add spade --upgrade-package spade` (or `uv sync`) does it right. See
[Upgrading to 4.2](../about/upgrading.md) for the other changes.

## From sources

The sources of SPADE are on [GitHub](https://github.com/javipalanca/spade). Clone the repository:

```bash
git clone https://github.com/javipalanca/spade.git
cd spade
```

and install it with uv:

```bash
uv sync
```

or with pip:

```bash
pip install -e .
```

To develop SPADE itself (run its tests, the linter and the type checker, or build this documentation), install the
development dependencies with `uv sync --extra dev --extra docs` (or `pip install -e ".[dev,docs]"`) and see
[Contributing](../about/contributing.md).

## Next steps

- [The agent model](agent-model.md): the main concepts of SPADE.
- [The XMPP server](xmpp-server.md): where your agents connect.
- [Your first agent](first-agent.md): a step-by-step tutorial.
