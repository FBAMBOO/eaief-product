"""Protect the one-time local shell session for the current Windows login."""
import ctypes
from ctypes import wintypes
import json
import os


class Blob(ctypes.Structure):
    _fields_=[("size",wintypes.DWORD),("data",ctypes.c_void_p)]


def transform(data,protect):
    if os.name!="nt":raise RuntimeError("The registered desktop launcher requires Windows")
    memory=ctypes.create_string_buffer(data)
    src=Blob(len(data),ctypes.cast(memory,ctypes.c_void_p))
    dst=Blob()
    crypt=ctypes.WinDLL("crypt32",use_last_error=True)
    fn=crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    ok=fn(ctypes.byref(src),None,None,None,None,1,ctypes.byref(dst))
    if not ok:raise OSError(ctypes.get_last_error(),"Local Windows login did not authorize the session")
    try:return ctypes.string_at(dst.data,dst.size)
    finally:
        free=ctypes.WinDLL("kernel32").LocalFree
        free.argtypes=[ctypes.c_void_p]
        free(dst.data)


def encode(binding):return transform(json.dumps(binding).encode(),True)


def decode(blob):return json.loads(transform(blob,False))
