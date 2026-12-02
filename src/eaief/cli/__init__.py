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


@main.group()
def migrate() -> None:
    """Manage the installed persistence schema."""


def _operate(action: str, database: str, tenant: str | None = None) -> None:
    from eaief.engine import EAIEFError, storage_operation

    try:
        click.echo(storage_operation(action, database, tenant))
    except EAIEFError as error:
        click.echo(json.dumps(error.problem_details()), err=True)
        raise click.exceptions.Exit(1) from error


_database_option = click.option(
    "--database",
    envvar="EAIEF_DATABASE_URL",
    required=True,
    help="SQLite file or database URL. May be set in EAIEF_DATABASE_URL.",
)


@migrate.command()
@_database_option
def upgrade(database: str) -> None:
    """Apply all installed schema revisions."""
    _operate("upgrade", database)


@migrate.command()
@_database_option
def current(database: str) -> None:
    """Print the database's current migration revision."""
    _operate("current", database)


@migrate.command()
@_database_option
def check(database: str) -> None:
    """Check the database against the current storage metadata."""
    _operate("check", database)


@main.group()
def audit() -> None:
    """Inspect the integrity of tenant audit records."""


@audit.command("verify")
@_database_option
@click.option("--tenant", required=True)
def verify(database: str, tenant: str) -> None:
    """Verify the whole tenant log and its head, returning the first failing sequence."""
    _operate("verify", database, tenant)
