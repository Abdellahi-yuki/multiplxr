import asyncio
from pathlib import Path

import click

from . import logger as logger_mod
from .config import Config, generate_template, load
from .server import run


@click.group()
def cli():
    pass


def _load_and_merge(config: Path, host: str | None, port: int | None, log_level: str | None) -> Config:
    cfg = load(config)
    if host:
        cfg.host = host
    if port:
        cfg.port = port
    if log_level:
        cfg.log_level = log_level
    return cfg


@cli.command()
@click.option(
    "-c", "--config",
    default="config.yaml",
    help="Path to config file (.toml, .yaml, or .yml)",
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "--host",
    default=None,
    help="Override host from config",
)
@click.option(
    "-p", "--port",
    default=None,
    type=int,
    help="Override port from config",
)
@click.option(
    "--log-level",
    default=None,
    type=click.Choice(["DEBUG", "INFO", "WARNING", "ERROR"], case_sensitive=False),
    help="Override log level from config",
)
def start(config: Path, host: str | None, port: int | None, log_level: str | None):
    """Start the proxy server (headless)."""
    cfg = _load_and_merge(config, host, port, log_level)
    logger_mod.setup(cfg.log_level)
    asyncio.run(run(cfg))


@cli.command()
@click.option(
    "-c", "--config",
    default="config.yaml",
    help="Path to config file (.toml, .yaml, or .yml)",
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "--host",
    default=None,
    help="Override host from config",
)
@click.option(
    "-p", "--port",
    default=None,
    type=int,
    help="Override port from config",
)
def tui(config: Path, host: str | None, port: int | None):
    """Start the proxy with a TUI dashboard."""
    cfg = _load_and_merge(config, host, port, None)
    logger_mod.setup(cfg.log_level)
    from .tui import ProxyTUI
    app = ProxyTUI(cfg)
    app.run()


@cli.command()
@click.option(
    "-o", "--output",
    default="multiplxr-proxy.toml",
    help="Output path for config template",
    type=click.Path(dir_okay=False, path_type=Path),
)
@click.option(
    "-f", "--format",
    "fmt",
    type=click.Choice(["toml", "yaml"]),
    default=None,
    help="Config format (default: inferred from output extension)",
)
def init(output: Path, fmt: str | None):
    """Generate a default config file."""
    if output.exists():
        click.confirm(f"{output} already exists. Overwrite?", abort=True)

    if fmt == "yaml":
        output = output.with_suffix(".yaml")
    elif fmt == "toml":
        output = output.with_suffix(".toml")

    content = generate_template(output)
    output.write_text(content)
    click.echo(f"Config template written to {output}")


main = cli
