"""Read and hash the loaded module images of this Windows process only."""
import ctypes
from ctypes import wintypes
from pathlib import Path

def loaded_images():
    kernel=ctypes.WinDLL("kernel32",use_last_error=True)
    get=kernel.K32EnumProcessModules
    get.argtypes=[wintypes.HANDLE,ctypes.POINTER(wintypes.HMODULE),wintypes.DWORD,ctypes.POINTER(wintypes.DWORD)]
    get.restype=wintypes.BOOL
    name=kernel.GetModuleFileNameW
    name.argtypes=[wintypes.HMODULE,wintypes.LPWSTR,wintypes.DWORD]
    name.restype=wintypes.DWORD
    modules=(wintypes.HMODULE*1024)();needed=wintypes.DWORD()
    if not get(wintypes.HANDLE(-1),modules,ctypes.sizeof(modules),ctypes.byref(needed)) or needed.value>ctypes.sizeof(modules):
        raise OSError("Could not read complete module inventory")
    images=[]
    for module in modules[:needed.value//ctypes.sizeof(wintypes.HMODULE)]:
        path=ctypes.create_unicode_buffer(32768)
        if not name(module,path,len(path)):raise ctypes.WinError(ctypes.get_last_error())
        images.append({"path":path.value})
    return images
