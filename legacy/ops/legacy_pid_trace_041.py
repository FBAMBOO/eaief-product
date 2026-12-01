"""Capture Microsoft-Windows-Kernel-File operations for one synthetic child with an ETW PID filter."""
from contextlib import contextmanager
import ctypes as C
from ctypes import wintypes as W
from pathlib import Path
import subprocess
import uuid


class Wnode(C.Structure):
    _fields_ = [("BufferSize", W.ULONG), ("ProviderId", W.ULONG), ("HistoricalContext", C.c_ulonglong),
                ("TimeStamp", C.c_longlong), ("Guid", C.c_ubyte*16), ("ClientContext", W.ULONG), ("Flags", W.ULONG)]


class Properties(C.Structure):
    _fields_ = [("Wnode", Wnode)] + [(k, W.ULONG) for k in
        "BufferSize MinimumBuffers MaximumBuffers MaximumFileSize LogFileMode FlushTimer EnableFlags AgeLimit NumberOfBuffers FreeBuffers EventsLost BuffersWritten LogBuffersLost RealTimeBuffersLost".split()] + [
            ("LoggerThreadId", W.HANDLE), ("LogFileNameOffset", W.ULONG), ("LoggerNameOffset", W.ULONG)]


class Descriptor(C.Structure):
    _fields_ = [("Ptr", C.c_ulonglong), ("Size", W.ULONG), ("Type", W.ULONG)]


class Enable(C.Structure):
    _fields_ = [("Version", W.ULONG), ("EnableProperty", W.ULONG), ("ControlFlags", W.ULONG),
                ("SourceId", C.c_ubyte*16), ("EnableFilterDesc", C.POINTER(Descriptor)), ("FilterDescCount", W.ULONG)]


PROVIDER = uuid.UUID("edd08927-9cc4-4e65-b970-c2560fb5c289")
FLAGS = 0x20 | 0x80 | 0x100 | 0x200 | 0x400 | 0x800 | 0x1000
lib = C.WinDLL("advapi32", use_last_error=True)
HANDLE = C.c_ulonglong


@contextmanager
def session(path, pid):
    name = "EAIEF-legacy-" + uuid.uuid4().hex
    suffix = name.encode("utf-16-le") + b"\x00\x00"
    output = (str(path.resolve())+"\x00").encode("utf-16-le")
    offset = C.sizeof(Properties)
    data = C.create_string_buffer(offset + len(suffix) + len(output))
    p = Properties.from_buffer(data)
    p.Wnode.BufferSize = len(data)
    p.Wnode.ClientContext = 1
    p.Wnode.Flags = 0x20000
    p.Wnode.Guid[:] = uuid.uuid4().bytes_le
    p.BufferSize, p.MinimumBuffers, p.MaximumBuffers = 64, 4, 32
    p.LogFileMode, p.MaximumFileSize = 1, 24
    p.LoggerNameOffset, p.LogFileNameOffset = offset, offset+len(suffix)
    C.memmove(C.addressof(data)+offset,suffix+output,len(suffix)+len(output))
    handle = HANDLE()
    def check(status):
        if status:
            raise C.WinError(status)
    check(lib.StartTraceW(C.byref(handle), C.c_wchar_p(name), C.byref(data)))
    try:
        target = W.ULONG(pid)
        descriptor = Descriptor(C.addressof(target), C.sizeof(target), 0x80000004)
        params = Enable(Version=2, EnableFilterDesc=C.pointer(descriptor), FilterDescCount=1)
        guid = (C.c_ubyte*16).from_buffer_copy(PROVIDER.bytes_le)
        check(lib.EnableTraceEx2(handle, C.byref(guid), W.ULONG(1), C.c_ubyte(5), C.c_ulonglong(FLAGS),
                                 C.c_ulonglong(0), W.ULONG(0), C.byref(params)))
        yield p
    finally:
        check(lib.ControlTraceW(handle, None, C.byref(data), 1))


def decode(path, pid):
    import json
    # Only decode payloads of the selected process. Both IDs and all field names come from the provider manifest.
    script = """$ErrorActionPreference='Stop'
    $rows = @(Get-WinEvent -Path $env:EAIEF_FILE_TRACE -Oldest |
        Where-Object { $_.ProviderId -eq [Guid]'edd08927-9cc4-4e65-b970-c2560fb5c289' -and $_.ProcessId -eq [int]$env:EAIEF_TRACE_PID } |
        ForEach-Object { $e=[xml]$_.ToXml(); $fields=@{}; foreach($f in $e.Event.EventData.Data) { $fields[[string]$f.Name]=[string]$f.'#text' }
        [PSCustomObject]@{id=$_.Id; pid=$_.ProcessId; at=[string]$e.Event.System.TimeCreated.SystemTime; fields=$fields} })
    [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
    ConvertTo-Json -InputObject $rows -Depth 5 -Compress"""
    import os
    process = subprocess.run(["powershell.exe","-NoProfile","-NonInteractive","-Command",script],capture_output=True,
                             env=dict(os.environ,EAIEF_FILE_TRACE=str(path),EAIEF_TRACE_PID=str(pid)),check=True)
    return json.loads(process.stdout)
