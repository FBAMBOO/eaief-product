"""Built-in asynchronous environment and UTF-8 file secret providers."""

import os
from collections.abc import Mapping
from pathlib import Path

import anyio
from pydantic import SecretStr

from eaief.kernel.errors import SecretUnavailable
from eaief.kernel.secrets import check_secret_name


class EnvironmentSecretProvider:
    """Read named environment variables from the process or an injected mapping."""

    def __init__(self, environ: Mapping[str, str] | None = None) -> None:
        self._environ = os.environ if environ is None else environ

    async def resolve(self, name: str) -> SecretStr:
        """Return a nonempty variable, raising SecretUnavailable if missing or empty."""
        check_secret_name(name)
        value = self._environ.get(name)
        if not value:
            raise SecretUnavailable("The requested environment secret is unavailable.")
        return SecretStr(value)


class FileSecretProvider:
    """Read named UTF-8 files in an operator-controlled secret directory."""

    def __init__(self, directory: Path) -> None:
        self._directory = directory

    async def resolve(self, name: str) -> SecretStr:
        """Read one regular file inside the directory, preserving whitespace and line endings."""
        check_secret_name(name)
        return await anyio.to_thread.run_sync(self._read, name)

    def _read(self, name: str) -> SecretStr:
        try:
            root = self._directory.resolve(strict=True)
            path = (root / name).resolve(strict=True)
            if path.parent != root or not path.is_file():
                raise SecretUnavailable("The requested secret file is unavailable.")
            value = path.read_bytes().decode("utf-8")
        except (OSError, RuntimeError, UnicodeError):
            raise SecretUnavailable("The requested secret file is unavailable.") from None
        if not value:
            raise SecretUnavailable("The requested secret file is empty.")
        return SecretStr(value)
