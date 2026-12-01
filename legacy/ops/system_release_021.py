"""Seal the native audit payload lifecycle change on the complete 020 reference package."""
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile
sys.path.insert(0,str(Path(__file__).resolve().parent))
from system_release_018 import write
from system_release_020 import LOCK,WS
from system_audit_retention import OLD,PREV,NEW,PKG,SQL,MODULE
from system_release_impact import inventory
from system_source_acceptance import ROOT,BASE,ref,read,save,now

HISTORY="src/eaief/audit/reviewed_transactional_events.sql"
def build():
    checksum=lambda b:sha256(b).hexdigest()
    assert ref(PREV)["sha256"]=="8c042786bc6a38388db19ff47cb07eb94be3b9d524ae1cfb94c691d05158ee4b"
    qa=NEW/"development/run-001/execution.json"
    assert read(qa)["passed"] and read(qa)["candidate"] is None
    with ZipFile(PREV) as z:
        original=z.read(SQL);old_lock=z.read(LOCK);old_ws=z.read(WS)
        before=json.loads(z.read("integrations/20261126/W12-T08-context-v2/build.json"))["base_components"][SQL]
    assert before==checksum(original) and (ROOT/SQL).read_bytes().startswith(original[:-8])
    changelist=read(NEW/"development/run-001/protocol.json")["change"]
    assert changelist==[ref(ROOT/SQL),ref(ROOT/MODULE)]
    manifest=json.loads(old_lock)
    assert SQL not in manifest["replacements"] and MODULE not in manifest["added"]
    manifest["replacements"][SQL]=dict(reviewed_file="../../../"+HISTORY,reviewed_sha256=before,development_sha256=ref(ROOT/SQL)["sha256"])
    manifest["added"][MODULE]=ref(ROOT/MODULE)["sha256"]
    updated=(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n").encode()
    assert old_ws.count(checksum(old_lock).encode())==1
    write(HISTORY,b"",original);write(LOCK,old_lock,updated);write(WS,old_ws,old_ws.replace(checksum(old_lock).encode(),checksum(updated).encode()))
    sys.path.insert(0,str(ROOT/"tests/reference_revision/f4"));from build import build as bundle
    bundle(PKG.parent,PREV,[SQL,MODULE,HISTORY,LOCK,WS])
    old,new=inventory(PREV),inventory(PKG)
    for path,rows in ((PREV,old),(PKG,new)):
        with ZipFile(path) as z:rows["inventory.json"]=checksum(z.read("inventory.json"))
    members=[dict(path=k,before=old.get(k),after=new.get(k),status="equal" if old.get(k)==new.get(k) else ("added" if k not in old else "changed")) for k in sorted(old.keys()|new.keys())]
    changed=[r["path"] for r in members if r["status"]!="equal"]
    assert set(changed)=={SQL,MODULE,HISTORY,LOCK,WS,"inventory.json"}
    save(NEW/"impact.json",dict(candidate=ref(PKG),parent=ref(PREV),build=ref(PKG.with_name("build.json")),registered_at=now(),members=members,changed=changed,
        payload_scope="Source-scoped PostgreSQL audit body expiry/disposal and authorized logical projection. Pre-021 existing audit DBs use eaief.audit.retention.migrate with an authorized migration connection; fresh schema installation contains this same migration.",
        unchanged_implementation="AuditPort.record/deliver, signed receivers and old reviewed DDL are byte-identical. Native schema is changed for audit and short-workflow consumers; retain original version and rerun affected normal paths."))
if __name__=="__main__":build()

