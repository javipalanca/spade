"""``spade run``: parameters given to the embedded XMPP server (pyjabber)."""

from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from spade import cli as spade_cli


@pytest.fixture
def run():
    with (
        patch.object(spade_cli, "Server") as server,
        patch.object(spade_cli, "check_port_in_use", return_value=False) as in_use,
        patch.object(spade_cli, "logger"),
        patch("spade.container.Container") as container,
    ):
        container.return_value.loop.run_until_complete = MagicMock(
            side_effect=lambda coro: coro.close() if hasattr(coro, "close") else None
        )

        def invoke(*args):
            result = CliRunner().invoke(spade_cli.cli, ["run", *args])
            assert result.exit_code == 0, result.output
            (params,), _ = server.call_args
            return params, result.output, in_use

        invoke.logger = spade_cli.logger

        yield invoke


def test_default_domain_is_localhost(run):
    params, _, in_use = run()
    assert params.host == "localhost"
    assert params.bind_addresses is None  # pyjabber listens on the host and local IP
    assert {c.args for c in in_use.call_args_list} == {
        (5222, "localhost"),
        (5269, "localhost"),
    }


def test_bind_addresses(run):
    params, _, in_use = run(
        "--bind", "127.0.0.1", "--bind", "myhost", "--host", "a.org"
    )
    assert params.host == "a.org"
    assert params.bind_addresses == ["127.0.0.1", "myhost"]
    assert {c.args[1] for c in in_use.call_args_list} == {"127.0.0.1", "myhost"}


@pytest.mark.parametrize("address", ["::1", "::"])
def test_ipv6_bind_address_is_rejected(address):
    # pyjabber listens on IPv4 (AF_INET): it would fail with
    # "Address family for hostname not supported"
    with patch.object(spade_cli, "Server") as server:
        result = CliRunner().invoke(spade_cli.cli, ["run", "--bind", address])
    assert result.exit_code == 2
    assert "IPv6" in result.output
    server.assert_not_called()


def test_old_host_all_interfaces_becomes_bind(run):
    params, output, _ = run("--host", "0.0.0.0")
    assert params.host == "localhost"
    assert params.bind_addresses == ["0.0.0.0"]
    assert "Warning" in output


def test_other_parameters(run):
    params, _, _ = run(
        "--client_port", "6222", "--server_port", "6269", "--memory", "--purge"
    )
    assert (params.client_port, params.server_port) == (6222, 6269)
    assert params.database_in_memory and params.database_purge


def test_port_in_use_exits_with_error():
    with patch.object(spade_cli, "check_port_in_use", return_value=True):
        result = CliRunner().invoke(spade_cli.cli, ["run"])
    assert result.exit_code == 1
    assert "already in use" in result.output


def test_check_port_in_use_with_an_unresolvable_host():
    assert spade_cli.check_port_in_use(5222, "no-such-host.invalid") is False


@pytest.mark.parametrize("args, level", [((), "INFO"), (("--debug",), "DEBUG")])
def test_log_level(run, args, level):
    run(*args)
    _, kwargs = run.logger.add.call_args
    assert kwargs["level"] == level


def test_version():
    import spade

    result = CliRunner().invoke(spade_cli.cli, ["version"])
    assert result.exit_code == 0
    assert result.output.strip() == spade.__version__


@pytest.mark.parametrize(
    "args, port, token",
    [
        (["--web"], 10000, None),
        (["--web", "9100", "--web-token", "s3cret"], 9100, "s3cret"),
        (["--web", "9100", "--web-token", "random"], 9100, True),
    ],
)
def test_web_page_of_the_server(run, args, port, token):
    with patch("spade.web.system.SystemWeb") as system:
        system.return_value.auth.generated = token is True
        system.return_value.auth.token = "abc"
        _, output, _ = run(*args)
    (container,), kwargs = system.call_args
    assert kwargs["xmpp_server"] == {"host": "localhost", "client_port": 5222}
    system.return_value.start.assert_called_once_with(
        hostname="localhost", port=port, token=token
    )
    expected = f"http://localhost:{port}/" + ("?token=abc" if token is True else "")
    assert expected in output


def test_without_web_no_page_is_served(run):
    with patch("spade.web.system.SystemWeb") as system:
        run()
    system.assert_not_called()
