"""Delegate a bounded UTF-8 document paragraph to a text-only worker."""
from hashlib import sha256
import json
import subprocess
import sys

from ..scoped import ScopedSource, Unavailable, resource


def paragraph(root,event):
    key,version=event["source_key"],event["source_revision"]
    document=event["source_policy"].get("documents",{}).get(key)
    page,line=event.get("page"),event.get("paragraph")
    if (not isinstance(document,dict) or type(document.get("revision")) is not int or document["revision"]!=version
            or type(page) is not int or type(line) is not int or not 1<=page<=1024 or not 1<=line<=1024):
        raise Unavailable("Document revision or location is outside the grant")
    try:
        path=resource(root,document.get("path"))
        with path.open("rb") as handle:
            raw=handle.read(1025)
        if not 0<len(raw)<=1024 or sha256(raw).hexdigest()!=document.get("sha256"):
            raise Unavailable("Current bounded document differs from its registered version")
        # Only the selected text bytes reach this fixed parser. No source expression is evaluated.
        parser=("import json,sys\n"
                "data=sys.stdin.buffer.read(1025); pages=data.split(b'\\x0c'); p=int(sys.argv[1])-1; q=int(sys.argv[2])-1\n"
                "data.decode('utf8'); lines=pages[p].splitlines(keepends=True); line=lines[q].rstrip(b'\\r\\n'); "
                "start=sum(len(v)+1 for v in pages[:p])+sum(map(len,lines[:q])); "
                "print(json.dumps([line.decode('utf8'),start,start+len(line)]))")
        proc=subprocess.run([sys.executable,"-I","-S","-B","-c",parser,str(page),str(line)],
                            input=raw,capture_output=True,timeout=3,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise Unavailable("Document is corrupt, unavailable or lacks the requested paragraph") from exc
    quote,start,end=json.loads(proc.stdout)
    return dict(id=key,revision=version,page=page,paragraph=line,byte_start=start,byte_end=end,quotation=quote,kind="untrusted_text")


def open_source(catalog,native_root):
    return ScopedSource(catalog,native_root,"S06",paragraph)
