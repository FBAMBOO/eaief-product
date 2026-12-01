"""Measure revocation of each nonterminal knowledge state and subsequent cache recovery."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory


def run(home,out,standard):
    sys.path[:0]=[str(home/"src"),str(home/"tests/knowledge")]
    import rfc8785
    from authority_fixture import NativeKnowledge,SCOPE
    from eaief.knowledge.invalidation import KnowledgeConsumers,initialize_projection
    inputs=home/".runtime/verified"
    states=json.loads(standard.read_bytes())["knowledge"]["transitions"]
    results={}
    for state in (s for s,targets in states.items() if "revoked" in targets):
        with TemporaryDirectory(dir=home) as tmp:
            work=Path(tmp)
            native=NativeKnowledge(work)
            def service(role):return native.service(inputs,role,"tenant-A")
            store=work/"delivery.sqlite"
            initialize_projection("workflow",store)
            def reader():return KnowledgeConsumers(service("reader"),{"workflow":store})
            key="ordinary-source-note"
            def draft(rev):
                item,body,val,grant=native.content("tenant-A",key,rev)
                actor=service("author")
                if state=="raw" and rev==1:
                    # The normal intake commits raw→candidate atomically. Provision a fresh
                    # input store holding only the explicitly supported initial raw state.
                    with closing(sqlite3.connect(native.state)) as db,db:
                        db.execute("INSERT INTO documents VALUES(?,?,?,?,?)",("tenant-A",key,rev,rfc8785.dumps(item),body))
                        db.execute("INSERT INTO history VALUES(?,?,?,?,?,?,?,?,?)",("tenant-A",key,rev,1,"raw","author","synthetic raw input",None,10))
                    return
                actor.feedback(item,body)
                if state in ("candidate","quarantined") and rev==1:
                    if state=="quarantined":service("security").transition(key,rev,2,"quarantined",reason="ordinary quality review")
                    return
                service("verifier").transition(key,rev,2,"verified",proof_ref=val)
                if state=="verified":return
                service("business_approver").transition(key,rev,3,"accepted",proof_ref=grant)
                if state=="accepted":return
                service("publisher").transition(key,rev,4,"active")
            def history():
                with closing(sqlite3.connect(native.state.as_uri()+"?mode=ro",uri=True)) as db:
                    return db.execute("SELECT state_revision,state,actor FROM history WHERE tenant=? AND knowledge_id=? AND revision=1 ORDER BY state_revision",("tenant-A",key)).fetchall()
            draft(1)
            if state in ("active","superseded"): reader().cache("workflow",key,1,SCOPE)
            backup=work/"before.sqlite"
            with closing(sqlite3.connect(store)) as src,closing(sqlite3.connect(backup)) as dest:
                src.backup(dest)
            if state=="superseded":draft(2)
            before=history()
            assert before[-1][1]==state
            final=service("security").transition(key,1,before[-1][0],"revoked",reason="synthetic source withdrawal")
            before_restore=history()
            admitted=reader().restore("workflow",backup)
            try: reader().read("workflow",key,1,SCOPE)
            except PermissionError as error: refusal=str(error)
            else: raise AssertionError("Withdrawn knowledge read")
            with closing(sqlite3.connect(store.as_uri()+"?mode=ro",uri=True)) as db:
                retained=db.execute("SELECT count(*) FROM projection WHERE tenant=? AND knowledge_id=? AND revision=1",("tenant-A",key)).fetchone()[0]
            assert before_restore==history() and before_restore[-1]==(final,"revoked","security") and admitted==retained==0
            results[state]=dict(history_before=before,history_after=before_restore,restored=admitted,remaining=retained,refusal=refusal,
                                raw_provisioned=(state=="raw"))
    (out/"native.json").write_text(json.dumps(results,indent=2),"utf8")


if __name__=="__main__":
    run(*map(Path,sys.argv[1:]))
