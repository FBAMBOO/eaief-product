"""Fixed local worker protocol. Standard input and output are the only service ports."""
import json
import os
import sys


def emit(event, **fields):
    print(json.dumps({"event": event, **fields}, separators=(",", ":")), flush=True)


def enforce_offline(event, args):
    if event.startswith(("socket.", "subprocess.", "os.spawn", "os.exec", "os.system", "os.startfile")):
        raise PermissionError("offline port")


def main():
    sys.addaudithook(enforce_offline)
    identity = {
        "pid": os.getpid(), "abi": sys.implementation.cache_tag,
        "version": ".".join(map(str, sys.version_info[:3])), "pointer_bits": 64 if sys.maxsize > 2**32 else 32,
    }
    if (identity["abi"], identity["version"], identity["pointer_bits"]) != ("cpython-314", "3.14.10", 64):
        emit("rejected", reason="RUNTIME_MISMATCH")
        return 2
    emit("started", protocol="eaief-offline-core-v1", **identity)
    while True:
        command = sys.stdin.buffer.readline(128)
        if not command or command in (b"shutdown\n", b"shutdown\r\n"):
            emit("stopped", reason="shutdown" if command else "input_closed", **identity)
            return 0
        if len(command) == 128 or not command.endswith(b"\n"):
            emit("rejected", reason="INVALID_FRAME")
            return 2
        if command in (b"health\n", b"health\r\n"):
            emit("healthy", mode="offline-stdio", **identity)
        else:
            emit("rejected", reason="UNKNOWN_OPERATION")


if __name__ == "__main__":
    raise SystemExit(main())
