"""Run the isolated converter under a native network guard inherited by all SDK threads."""

import ctypes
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
    runpy.run_module("eaief.adapters.models._litellm_local", run_name="__main__")
