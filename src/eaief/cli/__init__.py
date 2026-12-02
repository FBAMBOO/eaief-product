"""Command-line interface for EAIEF."""

import json
from pathlib import Path

import click

from eaief.engine import (
    ConfigurationError,
    InvalidValue,
    compatibility,
    configuration_json,
    export_contracts,
    read_bundle,
)


@click.group()
@click.version_option(package_name="eaief", prog_name="eaief")
def main() -> None:
    """Inspect and operate EAIEF."""


@main.group()
def config() -> None:
    """Inspect effective configuration."""


@config.command("show")
def show_config() -> None:
    """Print effective settings with secret references redacted."""
    try:
        click.echo(configuration_json())
    except ConfigurationError as error:
        click.echo(json.dumps(error.problem_details()), err=True)
        raise click.exceptions.Exit(1) from None


@main.group()
def contracts() -> None:
    """Generate and compare the public wire contracts."""


@contracts.command("export")
@click.option(
    "--output",
    type=click.Path(path_type=Path, file_okay=False),
    default=Path("contracts/v3"),
    show_default=True,
)
def export(output: Path) -> None:
    """Write the versioned JSON Schema bundle and event catalogue."""
    try:
        export_contracts(output)
    except OSError as error:
        raise click.ClickException(str(error)) from None


@contracts.command("compare")
@click.argument("previous", type=click.Path(path_type=Path, exists=True, dir_okay=False))
@click.argument("candidate", type=click.Path(path_type=Path, exists=True, dir_okay=False))
def compare(previous: Path, candidate: Path) -> None:
    """Print compatible or breaking. A breaking comparison exits with status one."""
    try:
        result = compatibility(read_bundle(previous), read_bundle(candidate))
    except (InvalidValue, OSError) as error:
        raise click.ClickException(str(error)) from None
    click.echo(result)
    if result == "breaking":
        raise click.exceptions.Exit(1)
