"""Command-line interface for EAIEF."""

import json

import click

from eaief.engine import ConfigurationError, configuration_json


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
