"""Make the single ordinary reference-policy inference granted for the scoped I-MODEL trial."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from assess_reference_admission import OUT, REV, REVIEWER, content, read, ref, write


def run(folder):
    permit=OUT/"entry-intake-004/ENTRY-I-MODEL-authorization.json"
    grant=read(permit)["grant"]
    entry="ENTRY-I-MODEL"
    trial="TRIAL-I-MODEL"
    def snapshot():
        ledger=read(REV/"dispatch/current.json")["ledger"]
        states=json.loads(content(ledger))["nodes"]
        assert states[entry]["state"]=="ACCEPTED" and states[entry]["subject"]==read(permit)["subject"]
        moment=datetime.now(timezone.utc).isoformat()
        assert grant["from"]<=moment<grant["until"]
        return dict(checked_at=moment,node_id=trial,permit=entry,target_sha256=grant["candidate"]["sha256"],
                    state=states[entry]["state"],receipt=states[entry]["receipt"],central_ledger=ledger)
    before=snapshot()
    folder.mkdir(exist_ok=False)
    write(folder/"before.json",before)
    raw=[]
    with TemporaryDirectory(prefix="em4-") as scratch:
        work=Path(scratch).resolve()
        product=work/"candidate"
        product.mkdir()
        with ZipFile(ROOT/grant["candidate"]["path"]) as packed:
            inventory=json.loads(packed.read("inventory.json"))
            for name,digest in inventory.items():
                path=(product/name).resolve()
                buf=packed.read(name)
                assert path.is_relative_to(product) and sha256(buf).hexdigest()==digest
                path.parent.mkdir(parents=True,exist_ok=True)
                path.write_bytes(buf)
        zips=[ROOT.parent/s for s in ("EAIEF_product-development-specification_F2-E3_G1-r1_zh.zip","EAIEF_F2_E3_zh.zip")]
        subprocess.run([sys.executable,"-I","-B","-X","utf8",product/"ops/unpack.py",*zips,product/".runtime/verified"],
                       check=True,stdout=subprocess.DEVNULL)
        mod=runpy.run_path(str(product/"integrations/20261130/analysis-workspace/advice.py"))
        case=work/"case"
        case.mkdir()
        service=mod["RuleAdvice"](case)
        host=mod["model"]()
        with host.server() as infer:
            def measured(request):
                body=json.loads(request) if isinstance(request,(bytes,str)) else request
                if raw or body["n_predict"]>grant["limits"]["maximum_output_tokens"]:
                    raise ValueError("Trial model budget exceeded")
                began=datetime.now(timezone.utc).isoformat()
                write(folder/"sent.json",dict(sent_at=began,wire_sha256=sha256(request).hexdigest()))
                response=infer(request)
                raw.append(dict(began=began,ended=datetime.now(timezone.utc).isoformat(),request=body,response=response))
                return response
            answer=service.recommendation(measured,"D_full",42,mod["KNOWN_ON"])
    assert len(raw)==1 and answer["model_response"] is not None and answer["model_draft"] is not None
    assert answer["draft_authority"] is False and answer["final"]["status"]=="cited" and len(answer["final"]["citations"])==3
    receipt=write(folder/"native.json",dict(producer=REVIEWER,raw=raw,answer=answer,weights_sha256=host.weights_sha256,
                  allowed_endpoints="localhost private inference",external_requests=0,paid_provider_charges=0,
                  tariff_including_machine_cost=None,trial_end="child stopped and listener closed"))
    after=snapshot()
    write(folder/"after.json",after)
    scope={k:grant[k] for k in ("environment","tenant","account","operation","oracle")}
    window=write(folder/"execution-permit.json",dict(**scope,start=before,finish=after,authority=ref(permit),
                 before=ref(folder/"before.json"),after=ref(folder/"after.json")))
    submitted=write(folder/(trial+".json"),dict(node=trial,producer=REVIEWER,environment=grant["environment"],
                    candidate=grant["candidate"],dataset_manifest=read(OUT/"entry-intake-004/ENTRY-I-MODEL.json")["dataset_manifest"],
                    data_origin="SYNTHETIC",operations=grant["operation"],execution_permit=window,observed=receipt,
                    model_rights=ref(OUT/"model-rights/rights.json"),scope="one ordinary registered native request and response"))
    print(submitted["sha256"])


if __name__=="__main__":
    run(OUT/(sys.argv[1] if len(sys.argv)>1 else "model-trial-004"))
