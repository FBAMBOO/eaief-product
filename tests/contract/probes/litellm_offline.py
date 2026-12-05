"""Run the isolated converter under a native network guard inherited by all SDK threads."""

import ctypes
import os
import runpy
import socket
import sys


def block_network():
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_rule_add.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int, ctypes.c_uint]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    rules = lib.seccomp_init(0x7FFF0000)  # SCMP_ACT_ALLOW
    assert rules
    for name in ("connect", "sendto", "sendmsg", "sendmmsg", "io_uring_setup"):
        number = lib.seccomp_syscall_resolve_name(name.encode())
        if number >= 0:
            assert lib.seccomp_rule_add(rules, 0x80000000, number, 0) == 0  # KILL_PROCESS
    assert lib.seccomp_load(rules) == 0
    lib.seccomp_release(rules)


if __name__ == "__main__":
    block_network()
    if sys.argv[1] == "control":
        with socket.socket() as client:
            client.connect(("127.0.0.1", 9))
        raise AssertionError("The native connection guard was inactive.")
    forbidden = {
        ("litellm.main", "completion"),
        ("litellm.main", "acompletion"),
        ("litellm.router", "completion"),
        ("litellm.router", "acompletion"),
        ("litellm.cost_calculator", "completion_cost"),
        ("litellm.caching.caching", "get_cache"),
        ("litellm.caching.caching", "add_cache"),
        ("litellm.llms.custom_httpx.http_handler", "post"),
        ("litellm.llms.custom_httpx.llm_http_handler", "completion"),
        ("litellm.llms.custom_httpx.llm_http_handler", "async_completion"),
    }
    calls = []

    def watch(frame, event, arg):
        if event == "call" and (frame.f_globals.get("__name__"), frame.f_code.co_name) in forbidden:
            calls.append(frame.f_code.co_name)

    main = runpy.run_module("eaief.adapters.models._litellm_local")["main"]
    original_import = main.__globals__["import_module"]

    def track_dispatch(name):
        module = original_import(name)
        if name.endswith(".ollama.chat.transformation"):
            sys.setprofile(watch)
        return module

    main.__globals__["import_module"] = track_dispatch
    try:
        assert main() == 0
    finally:
        sys.setprofile(None)
    sdk = sys.modules["litellm"]
    assert sdk.num_retries == 0 and sdk.cache is None and sdk.telemetry is False
    assert not any(
        (
            sdk.callbacks,
            sdk.input_callback,
            sdk.success_callback,
            sdk.failure_callback,
            sdk._async_success_callback,
            sdk._async_failure_callback,
        )
    )
    assert (
        os.environ["LITELLM_OFFLINE_MODE"] == "true"
        and os.environ["LITELLM_LOCAL_MODEL_COST_MAP"] == "True"
    )
    assert not calls
