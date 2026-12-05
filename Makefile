# Variables
BUILD_DIR = dist
# the Python versions of test-all
PYTHON_VERSIONS = 3.11 3.12 3.13 3.14

.PHONY: clean clean-test clean-pyc clean-build docs help dist
.DEFAULT_GOAL := help
define BROWSER_PYSCRIPT
import os, webbrowser, sys
try:
	from urllib import pathname2url
except:
	from urllib.request import pathname2url

webbrowser.open("file://" + pathname2url(os.path.abspath(sys.argv[1])))
endef
export BROWSER_PYSCRIPT

define PRINT_HELP_PYSCRIPT
import re, sys

for line in sys.stdin:
	match = re.match(r'^([a-zA-Z_-]+):.*?## (.*)$$', line)
	if match:
		target, help = match.groups()
		print("%-20s %s" % (target, help))
endef
export PRINT_HELP_PYSCRIPT
BROWSER := uv run python -c "$$BROWSER_PYSCRIPT"

help:
	@uv run --no-project python -c "$$PRINT_HELP_PYSCRIPT" < $(MAKEFILE_LIST)

clean: clean-build clean-pyc clean-test ## remove all build, test, coverage and Python artifacts

clean-build: ## remove build artifacts
	rm -fr build/
	rm -fr $(BUILD_DIR)/
	rm -fr .eggs/
	find . -name '*.egg-info' -not -path "./.venv/*" -exec rm -fr {} +
	find . -name '*.egg' -not -path "./.venv/*" -exec rm -fr {} +

clean-pyc: ## remove Python file artifacts
	find . -name '*.pyc' -not -path "./.venv/*" -exec rm -f {} +
	find . -name '*.pyo' -not -path "./.venv/*" -exec rm -f {} +
	find . -name '*~' -not -path "./.venv/*" -exec rm -f {} +
	find . -name '__pycache__' -not -path "./.venv/*" -exec rm -fr {} +

clean-test: ## remove test and coverage artifacts
	rm -f .coverage .coverage.* coverage.xml
	rm -fr htmlcov/

install-dev: ## create the development environment (.venv) with uv
	uv sync --extra dev

xmpp-server: ## run the XMPP server that the tests need (in another terminal)
	uv run spade run --memory

lint: ## check style with ruff
	uv run ruff check spade tests
	uv run ruff format --check spade tests

typecheck: ## check the type hints with mypy
	uv run mypy

format: ## format code with ruff
	uv run ruff format spade tests

test: ## run tests quickly with the default Python (needs make xmpp-server)
	uv run pytest

test-all: ## run tests on every Python version, in temporary environments
	@for version in $(PYTHON_VERSIONS); do \
		echo "== Python $$version"; \
		uv run --isolated --python $$version --extra dev pytest -q || exit 1; \
	done

coverage: ## check code coverage quickly with the default Python
	uv run coverage erase
	uv run coverage run -m pytest
	uv run coverage combine
	uv run coverage report -m
	uv run coverage html
	$(BROWSER) htmlcov/index.html

docs: ## generate Sphinx HTML documentation, including API docs
	rm -f docs/spade.rst
	rm -f docs/modules.rst
	uv run sphinx-apidoc -f --no-toc -o docs/ spade
	rm -fr docs/_build
	uv run sphinx-build -b html -d docs/_build/doctrees docs docs/_build/html
	$(BROWSER) docs/_build/html/index.html

servedocs: docs ## compile the docs watching for changes
	uv run watchmedo shell-command -p '*.rst' -c 'uv run sphinx-build -b html -d docs/_build/doctrees docs docs/_build/html' -R -D .

dist: clean ## builds source and wheel package
	uv build -o $(BUILD_DIR)
	ls -l $(BUILD_DIR)

release: dist ## package and upload a release (token in UV_PUBLISH_TOKEN)
	uv publish $(BUILD_DIR)/*

install: clean ## install the package to the active Python's site-packages
	uv pip install .
