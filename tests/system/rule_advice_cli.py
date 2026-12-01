"""Read normal, unavailable and dated rule answers through the public application command."""
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
ENTRY=ROOT/"integrations/20261130/analysis-workspace/workspace.py"


def check(out):
    out.mkdir(parents=True,exist_ok=False)
    records={}
    for label,params,expected in (("with_sources",["--variant","D_full","--seed","44"],0),
                    ("without_sources",["--variant","baseline"],2),("outside_snapshot",["--as-of","2026-11-25"],2)):
        proc=subprocess.run([sys.executable,"-I","-B","-X","utf8",ENTRY,"advice",*params],capture_output=True,timeout=90)
        assert proc.returncode==expected,(label,proc.returncode,proc.stderr.decode("utf8"))
        result=json.loads(proc.stdout)
        if expected:
            assert result["state"]=="pending_verification" and result["model_draft"] is None
            assert result["final"]["facts"] is None and result["final"]["citations"]==[]
        else:
            assert result["state"]=="ok" and result["final"]["status"]=="cited"
            assert result["final"]["facts"]==dict(numerator="exclude",denominator="exclude",legacy_denominator="include",repair="unknown")
            assert "2026-10-01" in result["final"]["text"] and len(result["final"]["citations"])==3
        records[label]=dict(exit_code=proc.returncode,body=result)
    evidence=dict(cli_sha256=sha256(ENTRY.read_bytes()).hexdigest(),tested=records)
    (out/"observations.json").write_text(json.dumps(evidence,indent=2,ensure_ascii=False),"utf8")
    print("3 end-user commands passed")


if __name__=="__main__":
    check(Path(sys.argv[1]))
