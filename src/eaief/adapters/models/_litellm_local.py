"""Isolated local LiteLLM response conversion. Only the verified wire fields are returned."""

import json
import os
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
from pathlib import Path
from typing import Any


def _network_event(event: str) -> bool:
    return event.startswith(
        (
            "socket.getaddr",
            "socket.gethostby",
            "socket.getnameinfo",
            "socket.connect",
            "socket.sendto",
            "socket.sendmsg",
        )
    )


def _projection(supplied: Any, actual: Any) -> Any:
    """Project actual SDK values onto supplied fields; reject omissions, coercions and mutations."""
    if isinstance(supplied, dict) and isinstance(actual, dict):
        return {key: _projection(value, actual[key]) for key, value in supplied.items()}
    if isinstance(supplied, list) and isinstance(actual, list):
        return [_projection(value, item) for value, item in zip(supplied, actual, strict=True)]
    if type(supplied) is not type(actual) or supplied != actual:
        raise ValueError("The SDK changed an observable field.")
    return actual


def main() -> int:
    attempts = []

    def offline(event: str, args: tuple[object, ...]) -> None:
        if _network_event(event):
            attempts.append(event)
            raise PermissionError("The local model converter cannot use the network.")

    sys.addaudithook(offline)
    supplied = json.load(sys.stdin.buffer)
    with tempfile.TemporaryDirectory() as work:
        previous = Path.cwd()
        os.chdir(work)
        try:
            os.environ.update(
                HOME=work, USERPROFILE=work, XDG_CACHE_HOME=work, TIKTOKEN_CACHE_DIR=work
            )
            with (
                Path(os.devnull).open("w", encoding="utf-8") as discard,
                redirect_stdout(discard),
                redirect_stderr(discard),
            ):
                model_response = import_module("litellm.types.utils").ModelResponse
                converted = model_response(**supplied).model_dump()
        finally:
            os.chdir(previous)
    if attempts:
        return 1
    try:
        projected = _projection(supplied, converted)
    except (KeyError, ValueError):
        return 1
    sys.stdout.buffer.write(
        json.dumps(projected, ensure_ascii=False, allow_nan=False).encode("utf-8")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
