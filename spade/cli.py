import ipaddress
import sys
import click
import spade

from pyjabber.server import Server
from pyjabber.server_parameters import Parameters
from rich.console import Console
from rich.panel import Panel
from loguru import logger

from spade.container import check_port_in_use


def validate_bind(
    ctx: click.Context, param: click.Parameter, addresses: tuple[str, ...]
) -> list[str]:
    """The listening addresses: IPv4 or host names (pyjabber listens on IPv4)."""
    for address in addresses:
        try:
            ipv6 = ipaddress.ip_address(address).version == 6
        except ValueError:  # a host name
            continue
        if ipv6:
            raise click.BadParameter(
                f"{address} is an IPv6 address: the server listens on IPv4 addresses."
            )
    return list(addresses)


def create_cli() -> click.Group:
    """Factory function to create the CLI"""

    @click.group()
    def cli() -> None:
        """SPADE command line tool"""
        pass

    @cli.command()
    @click.option(
        "--host",
        default="localhost",
        show_default=True,
        help="XMPP domain of the server: the agents' JIDs are name@<host>",
    )
    @click.option(
        "--bind",
        multiple=True,
        callback=validate_bind,
        help="IPv4 address to listen on (repeatable). By default, the host and the local IP",
    )
    @click.option("--client_port", default=5222, help="Client port")
    @click.option("--server_port", default=5269, help="Server port")
    @click.option("--debug", is_flag=True, default=False, help="Enables debug mode")
    @click.option("--timeout", default=600, help="Connection timeout")
    @click.option(
        "--db",
        type=str,
        default="server.db",
        show_default=True,
        help="Path for database file",
    )
    @click.option(
        "--purge",
        is_flag=True,
        default=False,
        help="Restore database file to default state (empty)",
    )
    @click.option(
        "--memory", is_flag=True, default=False, help="Use an in-memory database"
    )
    @click.option(
        "--web",
        type=int,
        is_flag=False,
        flag_value=10000,
        default=None,
        metavar="[PORT]",
        help="Serve a web page with the clients of the server (port 10000 by default)",
    )
    @click.option(
        "--web-host",
        default="localhost",
        show_default=True,
        help="Address the web page listens on",
    )
    @click.option(
        "--web-token",
        default=None,
        help="Access token of the web page ('random': a new one, printed). "
        "Default: the variable SPADE_WEB_TOKEN",
    )
    def run(
        host: str,
        bind: list[str],
        client_port: int,
        server_port: int,
        debug: bool,
        timeout: int,
        db: str,
        purge: bool,
        memory: bool,
        web: int | None,
        web_host: str,
        web_token: str | None,
    ) -> None:
        """Launch an XMPP server"""
        if host == "0.0.0.0":
            # Up to SPADE 4.1.4 the host was also the listening address. Now it is
            # the XMPP domain, and 0.0.0.0 would leave agent@localhost unreachable.
            click.echo(
                "Warning: --host is the XMPP domain of the server. "
                "Using --host localhost --bind 0.0.0.0 instead of --host 0.0.0.0."
            )
            host = "localhost"
            bind = bind or ["0.0.0.0"]

        for address in bind or [host]:
            for port in (client_port, server_port):
                if check_port_in_use(port, address):
                    click.echo(f"Error: The port {port} is already in use.")
                    sys.exit(1)

        logger.remove()
        if debug:
            level = "DEBUG"
        else:
            level = "INFO"

        logger.add(
            sys.stderr,
            enqueue=True,
            format="<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> - <level>{level}: {message}</level>",
            level=level,
        )

        server = Server(
            Parameters(
                host=host,
                bind_addresses=bind or None,
                client_port=client_port,
                server_port=server_port,
                connection_timeout=timeout,
                database_path=db,
                database_purge=purge,
                database_in_memory=memory,
            )
        )

        print_spade_info()
        container = spade.container.Container()
        loop = container.loop
        if web is not None:
            from spade.web.system import SystemWeb

            system = SystemWeb(
                container, xmpp_server={"host": host, "client_port": client_port}
            )
            token: str | bool | None = True if web_token == "random" else web_token
            loop.run_until_complete(
                system.start(hostname=web_host, port=web, token=token)
            )
            address = f"http://{web_host}:{web}/"
            if system.auth.generated:
                address += f"?token={system.auth.token}"
            click.echo(f"Web page of the server: {address}")
        loop.run_until_complete(server.start())

    def print_spade_info() -> None:
        """Prints SPADE information"""

        console = Console()

        project_name = "[bold green]SPADE[/bold green] - [yellow]Smart Python Agent Development Environment[/yellow]"
        author = (
            "[green]Development Lead:[/green]\n"
            "  - [cyan]Javi Palanca[/cyan]\n"
            "[green]Funded by:[/green]\n"
            "  - [cyan]Valencian Research Institute for Artificial Intelligence (VRAIN)[/cyan]\n"
            "[green]URL:[/green]\n"
            "  - [cyan] https://spadeagents.eu[/cyan]\n"
            "[green]Documentation:[/green]\n"
            "  - [cyan] https://spadeagents.eu/docs/spade/[/cyan]"
        )

        footer = f"[cyan]Version:[/cyan] {spade.__version__}   [magenta]License:[/magenta] MIT"

        console.print(
            Panel.fit(
                f"{project_name}\n\n{author}",
                title="SPADE",
                subtitle=footer,
                border_style="blue",
            )
        )

    @cli.command()
    def version() -> None:
        """Displays the SPADE version"""
        click.echo(spade.__version__)

    return cli


# Create a single instance of the CLI
cli = create_cli()

if __name__ == "__main__":
    sys.exit(cli())  # pragma: no cover
