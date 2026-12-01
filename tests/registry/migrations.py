"""Run the M02 product path against the signed F1.1 schemas and separately queried local authority."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/"src"),str(HERE)]
from eaief.registry import TypeRegistry, digest, references
from fixture import initialize, session, allow, reference


def run(inputs,output):
    f1 = inputs/"F11"
    manifest = f1/"f1/SIGNING_MANIFEST.sha256"
    assert sha256(manifest.read_bytes()).hexdigest()==json.loads((ROOT/"contracts/import.json").read_bytes())["f1_subject_sha256"]
    for line in manifest.read_text(encoding="utf8").splitlines():
        pin,name=line.split("  ",1)
        assert sha256((f1/name).read_bytes()).hexdigest()==pin
    sys.path.insert(0,str(f1/"f1/p01"))
    from test_p01 import DEFS,TYPES,sample,checked
    import rfc8785
    def file_sha(path):
        return sha256(path.read_bytes()).hexdigest()
    output.mkdir(parents=True,exist_ok=False)
    results=[]
    def check(name,observed,expected):
        results.append(dict(case=name,actual=observed,expected=expected,passed=observed==expected))
        if observed!=expected: raise AssertionError((name,observed,expected))
    def deny(name,fn,expected):
        try: fn()
        except ValueError as e: check(name,str(e),expected)
        else: check(name,"accepted",expected)
    scope=json.loads((inputs/"plan/tasks/session_cards.json").read_bytes())["tasks"]
    card=next(x for x in scope if x["id"]=="W01-T01")
    with TemporaryDirectory(prefix="m02-registry-") as temp:
        path=Path(temp)/"registry.sqlite"
        initialize(path)
        operator="SIM:operator"
        analyst="SIM:analyst"
        actors=[operator,analyst]
        admin=TypeRegistry(f1/"contracts",path,"test-operator")
        reader=TypeRegistry(f1/"contracts",path,"test-analyst")
        alien=TypeRegistry(f1/"contracts",path,"test-alien")
        static={}
        with closing(sqlite3.connect(path)) as audit:
            session(audit,"test-operator","SIM",operator,"schema_steward")
            session(audit,"test-analyst","SIM",analyst,"steward")
            session(audit,"test-alien","OTHER","other","schema_steward")
            example=json.loads((f1/"contracts/examples.v2.json").read_bytes())["InformationObject"]
            profile={k:deepcopy(example[k]) for k in ("source","authority_scope","temporal","access_policy_ref","sensitivity","owner","retention")}
            profile["source"]["source_id"]="offline-source"
            profile["authority_scope"]["scope"]["resource_ids"]=["proposal-"+kind for kind in TYPES]
            source=reference(audit,"SIM","source","offline-source",1,actors,information_profile=profile)
            ev=reference(audit,"SIM","evidence","source-evidence",1,actors)
            def snapshots():
                tables=("session_binding","resource_grant","ref_record","ref_reader","type_revision","object_revision","object_head","migration_event","information_revision","legacy_original")
                return {t:list(audit.execute("SELECT * FROM "+t+" ORDER BY rowid")) for t in tables}
            for kind,spec in TYPES.items():
                oid="record-"+kind
                name=spec["payload_schema"].split("/")[-1]
                schema_digest=digest(DEFS[name])
                artifact=reference(audit,"SIM","artifact","schema-"+kind,1,actors,digest=schema_digest)
                proof=reference(audit,"SIM","validation","check-"+kind,1,actors,status="pass",subject_digest=schema_digest,producer_ref="SIM:M09")
                allow(audit,"SIM",operator,"register_type",kind)
                for method in ("read","import_legacy","migrate","undo"):
                    allow(audit,"SIM",operator,method,oid)
                allow(audit,"SIM",analyst,"read",oid)
                allow(audit,"SIM",analyst,"propose_information","proposal-"+kind)
                allow(audit,"SIM",analyst,"read","proposal-"+kind)
                body=sample(DEFS[name])
                for ptr in references(body):
                    ptr.update(tenant="SIM")
                    attrs={k:v for k,v in ptr.items() if k not in ("tenant","kind","id","revision")}
                    reference(audit,"SIM",ptr["kind"],ptr["id"],ptr["revision"],actors,**attrs)
                audit.commit()
                registered=sample(DEFS["TypeRegistration"])
                registered.update(id="type:"+kind,type_id=kind,schema_version="2.0",tenant="SIM",taxonomy_tags=[spec["taxonomy"]],
                                  owner_ref=operator,producer_ref="SIM:M02",schema_digest=schema_digest,payload_schema_ref=artifact,
                                  test_refs=[proof],approved_revision=None)
                registered["authority_scope"]["scope"]["environment"]="SIM"
                for rev,status in enumerate(("proposed","validated","registered"),1):
                    registered.update(revision=rev,status=status,approved_revision=rev if rev==3 else None)
                    check(kind+"/"+status,admin.register(registered),rev)
                check(kind+"/registration-retry",admin.register(registered),3)
                row=dict(namespace="SIM",id=oid,revision=1,taxonomy=spec["taxonomy"],schema_version="1.0",type_id=kind,payload=body)
                check(kind+"/import",admin.import_legacy(row),1)
                check(kind+"/import-idempotent",admin.import_legacy(row),1)
                static[oid]=dict(type=kind,taxonomy=spec["taxonomy"],schema=name,schema_digest=schema_digest,
                                 registration_sha=digest(registered),payload_digest=digest(body))
                before=snapshots()
                plan=admin.preview(oid,1)
                check(kind+"/dry-run-zero-authoritative-writes",snapshots()==before,True)
                check(kind+"/all-affected-refs",plan["affected_refs"],list(references(body)))
                checked(name,plan["after"]["payload"])
                check(kind+"/canonical-payload",rfc8785.dumps(plan["after"]["payload"])==rfc8785.dumps(body),True)
                deny(kind+"/stale-preview",lambda:admin.migrate(oid,1,"0"*64),"STALE_PREVIEW")
                check(kind+"/commit",admin.migrate(oid,1,digest(plan)),"MIGRATED")
                check(kind+"/retry",admin.migrate(oid,1,digest(plan)),"ALREADY_APPLIED")
                check(kind+"/immutable-original",audit.execute("SELECT body FROM object_revision WHERE id=? AND revision=1",(oid,)).fetchone()[0]==rfc8785.dumps(row),True)
                check(kind+"/authorized-current",reader.read(oid,2),plan["after"])
                check(kind+"/undo",admin.migrate(oid,1,digest(plan),undo=True),"RESTORED")
                check(kind+"/old-read",reader.read(oid,1),row)
                check(kind+"/SQL-head-restored",audit.execute("SELECT revision FROM object_head WHERE id=?",(oid,)).fetchone()[0],1)
                proposal={"type":kind,"type_version":"2.0","content":body,"source_ref":source,"evidence_refs":[ev]}
                info=reader.propose("proposal-"+kind,proposal)
                checked("InformationObject",info)
                check(kind+"/typed-proposal",[info["revision"],info["epistemic_status"],info["lifecycle_state"]],[1,"assertion","raw"])
                check(kind+"/canonical-signed-information-read",reader.read_information("proposal-"+kind,1),info)
                check(kind+"/resolve-product-information-ref",reader.resolve(info["subject_ref"]),info)
                check(kind+"/scope-narrowed",info["authority_scope"]["scope"]["resource_ids"],["proposal-"+kind])
                deny(kind+"/ungranted-old-read",lambda:alien.read(oid,1),"PERMISSION_DENIED")
                deny(kind+"/bool-revision",lambda:reader.read(oid,True),"INVALID_REVISION")
                deny(kind+"/unknown-source-version",lambda:admin.import_legacy({**row,"schema_version":"1.1"}),"UNSUPPORTED_SOURCE_VERSION")
                deny(kind+"/arbitrary-fact-overwrite",lambda:admin.import_legacy({**row,"epistemic_status":"fact"}),"INVALID_ENVELOPE")
            check("all-legacy-labels",sorted({v["taxonomy"] for v in static.values()}),[f"T{i:02}" for i in range(1,27)])
            check("all-payload-kinds",len(static),29)
            check("authorized-versioned-capability-list",len(admin.capabilities()),29)
            check("capability-list-other-tenant",alien.capabilities(),[])
            for test_kind in ("identity","external_claim","legal_obligation","gap","counterevidence","dependency","change"):
                spec=TYPES[test_kind]
                legacy_id="legacy-tag-"+test_kind
                raw_row={**admin.read("record-"+test_kind,1),"id":legacy_id,"type":spec["taxonomy"]}
                del raw_row["type_id"]
                allow(audit,"SIM",operator,"import_legacy",legacy_id)
                audit.commit()
                if test_kind=="identity":
                    check("unambiguous-old-tag",admin.import_legacy(raw_row),1)
                else:
                    deny(test_kind+"/ambiguous-old-tag",lambda:admin.import_legacy(raw_row),"AMBIGUOUS_OR_UNKNOWN_TAXONOMY")
                    check(test_kind+"/explicit-tag-target",admin.import_legacy(raw_row,target_kind=test_kind),1)
                check(test_kind+"/original-pre-normalization-bytes",
                      audit.execute("SELECT raw FROM legacy_original WHERE id=?",(legacy_id,)).fetchone()[0]==rfc8785.dumps(raw_row),True)
            check("independent-sql-events",audit.execute("SELECT event,count(*) FROM migration_event GROUP BY event ORDER BY event").fetchall(),
                  [("MIGRATED",29),("RESTORED",29)])
            example=json.loads((f1/"contracts/examples.v2.json").read_bytes())["InformationObject"]
            checked("InformationObject",example)
            check("signed-information-example-roundtrip",json.loads(rfc8785.dumps(example)),example)
            unknown={**row,"type_id":"unknown-local-type"}
            deny("unregistered-kind",lambda:admin.import_legacy(unknown),"UNREGISTERED_TYPE")
            deny("mismatched-taxonomy",lambda:admin.import_legacy({**row,"taxonomy":"T99"}),"WRONG_TAXONOMY")
            deny("invalid-payload",lambda:admin.import_legacy({**row,"payload":None}),"INVALID_SCHEMA")
            deny("foreign-namespace",lambda:admin.import_legacy({**row,"namespace":"OTHER"}),"INVALID_ENVELOPE")
            deny("unrelated-source-version",lambda:reader.propose("proposal-"+kind,{**proposal,"type_version":"5"}),"UNSUPPORTED_PROPOSAL")
            deny("cross-tenant-ref",lambda:reader.resolve({**source,"tenant":"OTHER"}),"REFERENCE_HIDDEN")
            deny("wrong-kind-ref",lambda:reader.resolve({**source,"kind":"artifact"}),"REFERENCE_HIDDEN")
            deny("noninteger-ref",lambda:reader.resolve({**source,"revision":True}),"INVALID_SCHEMA")
            deny("untrusted-producer",lambda:admin.register({**registered,"producer_ref":"SIM:requester"}),"WRONG_TYPE_BINDING")
            deny("source-object-old-digest",lambda:admin.register({**registered,"schema_digest":"sha256:"+"0"*64}),"WRONG_TYPE_BINDING")
            plan=admin.preview(oid,1)
            before=snapshots()
            for bad in ("false",0,1,None):
                deny("invalid-undo-"+repr(bad),lambda:admin.migrate(oid,1,digest(plan),undo=bad),"INVALID_DIRECTION")
            check("nonboolean-direction-unchanged-entire-store",snapshots()==before,True)
            allow(audit,"SIM",analyst,"propose_information","outside-profile");audit.commit()
            before=snapshots()
            deny("out-of-source-scope",lambda:reader.propose("outside-profile",proposal),"UNQUALIFIED_SOURCE")
            check("failed-proposal-rolled-back",snapshots()==before,True)
            with ThreadPoolExecutor(max_workers=4) as pool:
                calls=list(pool.map(lambda _:admin.migrate(oid,1,digest(plan)),range(8)))
            check("eight-concurrent-commits-one-event",sorted(calls),["ALREADY_APPLIED"]*7+["MIGRATED"])
            repeat=TypeRegistry(f1/"contracts",path,"test-operator")
            check("fresh-instance-resumes",repeat.migrate(oid,1,digest(plan)),"ALREADY_APPLIED")
            audit.execute("UPDATE ref_record SET revoked=1 WHERE tenant='SIM' AND kind='source' AND id=?",(source["id"],));audit.commit()
            deny("revoked-nested-reference-old-read",lambda:reader.read("proposal-"+kind,1),"REFERENCE_HIDDEN")
            deny("revoked-source-signed-information-read",lambda:reader.read_information("proposal-"+kind,1),"REFERENCE_HIDDEN")
            deny("revoked-reference",lambda:reader.resolve(source),"REFERENCE_HIDDEN")
            audit.execute("UPDATE ref_reader SET expires=0 WHERE tenant='SIM' AND actor=? AND id=?",(operator,artifact["id"]));audit.commit()
            deny("authorization-expired-after-preview",lambda:admin.migrate(oid,1,digest(plan),undo=True),"REFERENCE_HIDDEN")
            audit.execute("UPDATE session_binding SET expires=0 WHERE actor=?",(analyst,));audit.commit()
            deny("expired-reader",lambda:reader.read(oid,1),"UNAUTHENTICATED")
            check("denials-added-no-effects",audit.execute("SELECT count(*) FROM migration_event").fetchone()[0],59)
        info=dict(versions=static,registration_count=len(static),taxonomy_count=26,fixture="signed synthetic only",independent_effect_table="migration_event")
        (output/"capabilities.json").write_bytes((json.dumps(info,ensure_ascii=False,indent=2)+"\n").encode())
    (output/"observations.jsonl").write_bytes("".join(json.dumps(v,ensure_ascii=False)+"\n" for v in results).encode())
    pins=[ROOT/"src/eaief/registry/__init__.py",ROOT/"src/eaief/registry/schema.sql",HERE/"fixture.py",Path(__file__)]
    obj=dict(node_id="W01-T01",producer_id="Codex /root/platform",scope="versioned local SIM registry, 29 frozen builtins and 26 taxonomy tags",
             approved_scope="S-SCOPE-W01-T01",candidate_sha256="5f99b7eef8a4c6acdfcd297583440032984b95a2c08b9607238b0daca19107d9",
             inputs={p:file_sha(inputs/p) for p in card["inputs"]},sources={p.relative_to(ROOT).as_posix():file_sha(p) for p in pins},
             environment=dict(python=sys.version,sqlite=sqlite3.sqlite_version,external_services=0),assertions=len(results),passed=sum(x["passed"] for x in results),
             evidence={p:file_sha(output/p) for p in ("capabilities.json","observations.jsonl")},replay="tests/registry/migrations.py <verified inputs> <new output>",
             limits="Signed repository versions and local synthetic authorization. No live enterprise schema upgrade or independent business-fact certification.")
    (output/"manifest.json").write_bytes((json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode())
    print(len(results),file_sha(output/"manifest.json"))


if __name__=="__main__":
    run(*(Path(v).resolve() for v in sys.argv[1:]))
