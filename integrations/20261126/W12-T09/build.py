"""Build the isolated W09 integration from the exact adopted scope, original receipts and reviewed correction."""
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import sys
from zipfile import ZIP_STORED, ZipFile, ZipInfo

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
APPROVED="cdbcabbde93c4fcf6097e5ab20c0ac7e9675d052562dd30075c42ab007fdfb16"
CARDS=("W09-T01","W09-T02","W11-T01","W11-T02")
DECISION="77f1788528cac3b51a03bf25d64cbf3c938d56e0dd0ab1afb5d388c1df946ed6"


def h(data):return sha256(data).hexdigest()
def canonical(obj):return (json.dumps(obj,ensure_ascii=False,sort_keys=True,indent=2)+"\n").encode("utf8")
def read(path):return json.loads(path.read_bytes())


def replace_once(data, old, new):
    if data.count(old)!=1:raise ValueError("Input member differs from the expected integration base")
    return data.replace(old,new)


def build(output):
    packet=ROOT/"evidence/admission/project-development/f4-remediation/packet.json"
    plan=next(item for item in read(packet)["items"] if item["node_id"]=="W12-T09")
    if plan["target_sha256"]!=APPROVED:raise ValueError("The approved remediation target has changed")
    approved_file=packet.parent/"decisions"/(DECISION+".json")
    if h(approved_file.read_bytes())!=DECISION:raise ValueError("Changed registered remediation decision")
    source=read(approved_file)["response"]
    raw_decision=(ROOT/source["path"]).read_bytes()
    approval=next(r for r in json.loads(raw_decision)["decisions"] if r["node_id"]=="W12-T09")
    if h(raw_decision)!=source["sha256"] or approval!={"node_id":"W12-T09","target_sha256":APPROVED,"decision":"APPROVE"}:
        raise ValueError("Missing exact internal build decision")
    dispatch=ROOT/"evidence/admission/project-development/dispatch"
    current=read(dispatch/"current.json")
    def original(ref):
        path=(dispatch/ref["path"]).resolve()
        raw=path.read_bytes()
        if not path.is_relative_to(dispatch) or h(raw)!=ref["sha256"]:raise ValueError("Changed original subject")
        return json.loads(raw)
    registry=original(current["registry"])["records"]
    components=dict()
    members=dict()
    old={}
    for card in CARDS:
        expected=plan["prior_affected_subjects"][card]
        if registry[card]["subject_sha256"]!=expected:raise ValueError("Prior source subject no longer matches "+card)
        subject=original(registry[card]["evidence"]["subject"])
        old[card]=expected
        for name,digest in subject["components"].items():
            if not name.startswith(("src/","adapters/")):continue
            data=(ROOT/name).read_bytes()
            if h(data)!=digest:raise ValueError("Changed participating product source "+name)
            components[name]=digest
            if name.startswith("src/eaief/"):dest=name[4:]
            else:dest=name
            if dest=="eaief/execution/__init__.py":dest="eaief/execution/_native.py"
            members[dest]=data
    for f in plan["files"]:
        if h((ROOT/f["path"]).read_bytes())!=f["sha256"]:raise ValueError("Changed approved correction object")
    approved_source=(ROOT/"experiments/W09/plan_contract/source.py").read_bytes()
    # Relocate the approved module into the versioned product. Keep its transaction logic byte-for-byte.
    origin=b"from eaief.execution import ConditionalSource, pin, typed"
    if approved_source.count(origin)!=1:raise ValueError("Expected the reviewed base-port import exactly once")
    members["eaief/execution/_contract.py"]=approved_source.replace(origin,b"from ._native import ConditionalSource, pin, typed")
    members["eaief/execution/__init__.py"]=(HERE/"wiring.py").read_bytes()
    demo="adapters/agent/reference/demo.py"
    marker=b'        verified=execution["validated"](q)'
    members[demo]=replace_once(members[demo],marker,b'        from eaief.execution import adopt_demo_action\n'
        b'        draft=env["planner"].propose(env["context_ref"],"action",{"quantity":q["value"]})\n'
        b'        q=adopt_demo_action(execution,draft,q)\n'+marker)
    case_path="tests/system/cases/CASE-05/run_case.py"
    case=(ROOT/case_path).read_bytes()
    failed=original(registry["W12-T09"]["evidence"]["subject"])
    if h(case)!=failed["components"][case_path] or registry["W12-T09"]["subject_sha256"]!=plan["failed_subject"]:
        raise ValueError("Base CASE-05 evidence or source differs from the approved scope")
    case=replace_once(case,b"from eaief.approval import provision",b"from eaief.execution import adopt\nfrom eaief.approval import provision")
    case=replace_once(case,b"def run(inputs, pg, out):\n    permit = start(NODE)",
                      b"def run(inputs, pg, out, build):\n    permit = start(NODE,build=build)")
    marker=b'            f["val"]["registry"]._check("ActionIntent",effect_plan)'
    case=replace_once(case,marker,b'            effect_plan["expected_effect"].update(actor="operator",epoch=1,fence=1)\n'
        b'            effect_plan["scope"].update(purpose="bounded-test",resource_ids=[ORDER])\n'+marker)
    marker=b'            f["admin"].execute("UPDATE eaief_exec.targets SET plan_sha256=%s WHERE tenant=%s AND id=%s",(effect_digest,TENANT,ORDER))'
    case=replace_once(case,marker,b'            if adopt(f["admin"],f["val"]["registry"],TENANT,ORDER,effect_plan)!=effect_digest:\n'
                                  b'                raise ValueError("Source did not adopt the declared exact action")')
    members[case_path]=case
    sys.path.insert(0,str(HERE))
    from runtime import base_files
    supported={p.relative_to(ROOT).as_posix():h(p.read_bytes()) for p in base_files()}
    stream=BytesIO()
    with ZipFile(stream,"w",compression=ZIP_STORED) as archive:
        for name,data in sorted(members.items()):
            entry=ZipInfo(name,(1980,1,1,0,0,0));entry.create_system=3;entry.external_attr=0o100644<<16
            archive.writestr(entry,data)
    dag=read(ROOT/".runtime/verified/plan/dispatch/dag.json");nodes={x["id"]:x for x in dag["nodes"]}
    affected={"W09-T01"}
    while True:
        expanded=affected|{k for k,v in nodes.items() if affected.intersection(v["deps"])}
        if expanded==affected:break
        affected=expanded
    affected_products={k:{"prior_subject_sha256":old[k],"affected_direct_parents":sorted(affected.intersection(nodes[k]["deps"]))} for k in CARDS}
    candidate=dict(schema="eaief-isolated-integration-v1",node_id="W12-T09",producer_id="Codex /root/core",
        operation=plan["operation"],binding=read(packet)["binding"],scope_approval_target_sha256=APPROVED,registered_decision_sha256=DECISION,
        original_scope_material=plan["files"],prior_case_sha256=plan["failed_subject"],prior_f4_target_sha256=plan["existing_permit"],
        artifact={"path":"product.zip","sha256":h(stream.getvalue()),"members":{n:h(v) for n,v in sorted(members.items())}},
        integration_sources={p.name:h(p.read_bytes()) for p in (HERE/"build.py",HERE/"wiring.py",HERE/"runtime.py")},
        original_product_sources=components,support_files=supported,affected_products=affected_products,
        case05_direct_parents=nodes["W12-T09"]["deps"],potential_dag_descendants_including_source=len(affected),
        qualification="Internal candidate for ordinary broker/source, reconciler and read-only host operation compatibility. Formal CASE-05 requires a grant bound to the new product subjects.")
    output.mkdir(parents=True,exist_ok=False)
    (output/"product.zip").write_bytes(stream.getvalue())
    (output/"manifest.json").write_bytes(canonical(candidate))
    print(h(canonical(candidate)),candidate["artifact"]["sha256"])


if __name__=="__main__":build(Path(sys.argv[1]).resolve())
