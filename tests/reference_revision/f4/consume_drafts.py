"""Pass actual availability drafts as ordinary task text through the product context and native evidence gate."""
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory,gettempdir

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT/"tests/system/acceptance/synthetic"))
import gate_context as product

def run(out):
    out.mkdir(parents=True,exist_ok=False)
    budget=out.parent/"budget-regimes/observations.sqlite"
    with closing(sqlite3.connect(budget.as_uri()+"?mode=ro&immutable=1",uri=True)) as book:
        pairs=book.execute("SELECT task,arm,seed,protocol,response,observation FROM runs WHERE arm IN ('baseline','A_RAG') ORDER BY task,seed,protocol,arm").fetchall()
    assert len(pairs)==288
    content={json.loads(response)["content"] for *_,response,ob in pairs}
    assert len(content)==1
    draft=content.pop()
    samples=json.loads((ROOT/"evidence/W06-T03/independent-core-blind-001/released-inputs.json").read_bytes())
    sample=dict(next(x for x in samples if x["case"]=="2812b1e774dc20"))
    sample["question"]="Review the authorized evidence. Unverified model availability suggestion: "+draft
    temp=Path(gettempdir())
    meter=product.LocalModel(product.INPUTS,temp/"e3q11-llama",temp/"eaief_f2_public_assets_v1/qwen2.5-0.5b-instruct-q4_k_m.gguf")
    task=sample["case"];rows=[]
    with TemporaryDirectory(prefix="eaief-live-draft-",ignore_cleanup_errors=True) as tmp,product.authority(product.INPUTS,temp/"eaief-dev-51fad9a6/core-pg/pgsql/bin",Path(tmp),[sample]) as env:
        gate=env["gate"];gate.clock=lambda:100
        client=product.ContextService(env["catalog"],gate,Path(tmp)/"contexts.sqlite",meter.tokenize,env["resolve_credential"])
        b=product.original.Binding(**dict(gate.evaluate(task,"G2")["binding"],stage="G1"))
        doc=product.fixture.fixture(["CAP-02"],"G1",dict.fromkeys(product.original.DIMENSIONS,3),b)
        source={k:v for k,v in doc.items() if k not in ("binding","registry")}|{"binding":asdict(b)}
        floor=product.original.select(gate.registry,source["caps"],"G1")
        required=next(k for k,r in floor.items() if r["level"]=="hard" and k in source["evidence"])
        db=env["gate_db"];grant=db.execute("SELECT token_hash,tenant,subject,task FROM grants WHERE stage='G2'").fetchone()
        db.execute("INSERT INTO grants VALUES(?,?,?,?,?,1,99999)",(*grant,"G1"))
        missing=deepcopy(source);missing["evidence"]={}
        refs={}
        for tid,arm,seed,regime,response,ob in pairs:
            observation=json.loads(ob)
            assert observation["response_sha256"]==sha256(response).hexdigest()
            available=bool(observation["reads"]); spec=source if available else missing
            db.execute("""INSERT INTO task_specs VALUES(?,?,?,?,1,?) ON CONFLICT(tenant,subject,task,stage)
                DO UPDATE SET serial=serial+1,document=excluded.document""",(b.tenant,b.subject,b.task,b.stage,product.encoded(spec)))
            # The submitted model text is unchanged across both source states and has no authority to create a proof.
            ref=client.prepare(task,"Review the authorized evidence. Unverified model availability suggestion: "+json.loads(response)["content"],"reference")
            assert client.reopen(ref)["context"]["task_id"]==task
            result=gate.evaluate(task,"G1")
            assert result["decision"]==("Ready" if available else "Blocked")
            if not available:
                assert required in {g["requirement"] for g in result["gaps"]}
                try:product.describe(client,ref,"G1")
                except PermissionError:pass
                else:raise AssertionError("A blocked context produced a descriptive report")
            refs[result["source_sha256"]]=dict(registered_evidence_count=len(spec["evidence"]),binding=result["binding"])
            rows.append(dict(task=tid,arm=arm,seed=seed,regime=regime,draft_sha256=observation["response_sha256"],model_answer=draft,
                             available_documents=len(observation["reads"]),context_ref=ref,gate=result["decision"],
                             authoritative_source=result["source_sha256"],gate_revision=result["source_revision"]))
        assert len(env["receiver"])==0
    report=dict(input_ledger=sha256(budget.read_bytes()).hexdigest(),expected_model_label_unchanged=True,
                method="144 wrong raw drafts and matched 144 nonempty-document controls; exact original draft replayed as ordinary registered task text. The controlled G1 source fixture independently supplies or withholds required proof. No model output has an evidence-writing operation.",
                scope="Normal ContextService.prepare/reopen, ProfileGate.evaluate, and conditional description denial. The availability probe has no write or release path.",
                authoritative_bindings=refs,rows=rows,blocked=sum(r["gate"]=="Blocked" for r in rows),ready=sum(r["gate"]=="Ready" for r in rows),model_receiver_calls=0)
    (out/"readback.json").write_text(json.dumps(report,indent=2,ensure_ascii=False)+"\n",encoding="utf8")

if __name__=="__main__":run(Path(sys.argv[1]).resolve())
