"""Isolated local LiteLLM conversion. Return only checked fields that were supplied."""

import json
import os
import sys
from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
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
    serving = sys.argv[1:] == ["--serve"]
    with open(os.devnull, "w", encoding="utf-8") as discard:
        with redirect_stdout(discard), redirect_stderr(discard):
            model_response = import_module("litellm.types.utils").ModelResponse
        if attempts:
            return 1
        if serving:
            sys.stdout.buffer.write(b"ready\n")
            sys.stdout.buffer.flush()
        for line in sys.stdin.buffer:
            supplied = json.loads(line)
            with redirect_stdout(discard), redirect_stderr(discard):
                converted = model_response(**supplied).model_dump()
            if attempts:
                return 1
            try:
                projected = _projection(supplied, converted)
            except (KeyError, ValueError):
                return 1
            encoded = json.dumps(
                projected, ensure_ascii=False, allow_nan=False, separators=(",", ":")
            ).encode("utf-8")
            sys.stdout.buffer.write(encoded + b"\n")
            sys.stdout.buffer.flush()
            if not serving:
                break
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
