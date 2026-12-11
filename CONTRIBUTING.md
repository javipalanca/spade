# Contributing

Contributions are welcome, and they are greatly appreciated! Every little bit helps, and credit will always be given.

## Types of contributions

### Implement plugins

SPADE can be extended with plugins: new behaviours, mixins for the agents or whole libraries. See how to develop
one in [Extending SPADE with plugins](https://spadeagents.eu/docs/spade/guides/extending/).

### Report bugs

Report bugs at <https://github.com/javipalanca/spade/issues>. If you are reporting a bug, please include:

- Your operating system name and version, and your Python and SPADE versions.
- Any details about your local setup that might be helpful in troubleshooting (e.g. the XMPP server you use).
- Detailed steps to reproduce the bug, ideally a small script.

### Fix bugs

Look through the GitHub issues for bugs. Anything tagged with "bug" and "help wanted" is open to whoever wants to
implement it.

### Implement features

Look through the GitHub issues for features. Anything tagged with "enhancement" and "help wanted" is open to whoever
wants to implement it.

### Write documentation

SPADE could always use more documentation, whether as part of the official SPADE docs, in docstrings, or even on the
web in blog posts, articles, and such. The documentation lives in the `docs/` folder and is built with
[MkDocs Material](https://squidfunk.github.io/mkdocs-material/): `make docs` builds it and `make servedocs` serves it
with live reload at <http://127.0.0.1:8000>.

### Submit feedback

The best way to send feedback is to file an issue at <https://github.com/javipalanca/spade/issues>. If you are
proposing a feature:

- Explain in detail how it would work.
- Keep the scope as narrow as possible, to make it easier to implement.
- Remember that this is a volunteer-driven project, and that contributions are welcome :)

## Get started

Ready to contribute? Here's how to set up SPADE for local development.

1. Fork the `spade` repo on GitHub.
2. Clone your fork locally:

    ```bash
    git clone git@github.com:your_name_here/spade.git
    cd spade
    ```

3. Install your local copy with its development dependencies. With [uv](https://docs.astral.sh/uv/) (recommended):

    ```bash
    uv sync --extra dev
    ```

    Or in a virtual environment with pip:

    ```bash
    pip install -e ".[dev]"
    ```

4. Create a branch for local development from `develop` (SPADE follows
   [Gitflow](https://nvie.com/posts/a-successful-git-branching-model/): `master` only receives releases):

    ```bash
    git checkout -b feature/name-of-your-feature develop
    ```

5. When you're done making changes, check that they pass the linter, the type checker and the tests. The tests need an
   XMPP server: run `make xmpp-server` (`uv run spade run --memory`) in another terminal. Then:

    ```bash
    make lint
    make typecheck
    make test
    make test-all
    ```

    `make test-all` runs the tests on every supported Python version (`uv run --isolated --python 3.X`): uv downloads
    the versions you do not have. Without make:

    ```bash
    uv run ruff check spade tests
    uv run ruff format --check spade tests
    uv run mypy
    uv run pytest
    ```

6. Commit your changes and push your branch to GitHub:

    ```bash
    git add .
    git commit -m "Your detailed description of your changes."
    git push origin feature/name-of-your-feature
    ```

7. Submit a pull request to the `develop` branch through the GitHub website.

## Pull request guidelines

Before you submit a pull request, check that it meets these guidelines:

1. The pull request should include tests.
2. If the pull request adds functionality, the docs should be updated: put your new functionality into a function with
   a docstring, explain it in the documentation and add a line to `HISTORY.md` (a few lines per release, at most 10).
3. The pull request should work for Python 3.11, 3.12, 3.13 and 3.14. Check
   <https://github.com/javipalanca/spade/actions> and make sure that the tests pass for all supported Python versions.

## Tips

To run a subset of tests:

```bash
uv run pytest tests/test_agent.py
uv run pytest tests/test_agent.py -k "test_name"
```

## Deploying

A reminder for the maintainers on how to deploy. Make sure all your changes are committed (including an entry in
`HISTORY.md`) in the release commit of `master`. Then run:

```bash
uv run bump-my-version bump patch  # possible: major / minor / patch
git commit -am "Bump version: X.Y.Z"
git tag X.Y.Z
git push origin master --tags
```

The tag runs the `publish.yml` workflow, which checks that the tag is the version of the package, builds it with
`uv build`, publishes it on PyPI with `uv publish` (PyPI Trusted Publishing, no token) and creates the GitHub release
of the tag, with the notes of the version in `HISTORY.md` and the distributions (a pre-release for versions like
`5.0.0b1`). `make release` publishes from a local copy instead (with a token in `UV_PUBLISH_TOKEN`).

The documentation is published by the `docs.yml` workflow: each push to `develop` publishes
<https://spadeagents.eu/docs/spade/develop/> and each push to `master` publishes <https://spadeagents.eu/docs/spade/>.
