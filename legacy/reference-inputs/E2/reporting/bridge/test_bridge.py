import argparse
import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from generate import compile_spec

HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent))
from run import DEPS,hashfile


def cells(p):
    with zipfile.ZipFile(p) as z:tree=ET.fromstring(z.read("xl/worksheets/sheet1.xml"))
    out=[]
    for row in tree.findall(".//{*}row"):
        values=[]
        for cell in row.findall("{*}c"):
            if cell.get("t")=="inlineStr":values.append("".join(cell.itertext()))
            elif cell.find("{*}v") is not None:values.append(int(cell.findtext("{*}v")))
        if values:out.append(values)
    return out


def check(out,cache):
    out=out.resolve();out.mkdir(exist_ok=False,parents=True);cache=cache.resolve()
    static=HERE.parents[1]/"build/evidence/synthetic.rdl"
    spec=json.loads((HERE/"spec.json").read_text("utf8"));source=HERE.parent/"source_rows.tsv"
    gold=json.loads((HERE.parent/"gold.json").read_text("utf8"))
    generated=out/"compiled-2016.rdl";generated.write_bytes(compile_spec(spec))
    reverse=out/"descending-2016.rdl"
    altered=copy.deepcopy(spec);altered["order"]["direction"]="Descending"
    reverse.write_bytes(compile_spec(altered))
    records=[]
    for field,value in [("field","Unregistered"),("operator","custom")]:
        bad=copy.deepcopy(spec);bad["filter"][field]=value
        try:compile_spec(bad);declined=False
        except ValueError:declined=True
        records.append(dict(case="reject_"+field,passed=declined))
    with tempfile.TemporaryDirectory(prefix="e2_bridge_rdl_") as work:
        tmp=Path(work)
        for name,(_,_,want) in DEPS.items():
            archive=cache/name
            assert hashfile(archive)==want
            with zipfile.ZipFile(archive) as z:
                for member in z.namelist():
                    if member.startswith("lib/net40/") and member.count("/")==2 and member.endswith(".dll") and ".resources." not in member:
                        (tmp/Path(member).name).write_bytes(z.read(member))
        csc=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        exe=tmp/"bridge.exe"
        build=subprocess.run([csc,"/nologo","/target:exe","/platform:x64","/out:"+str(exe),"/reference:"+str(tmp/"Microsoft.ReportViewer.WinForms.dll"),
                              "/reference:System.Data.dll","/reference:System.Windows.Forms.dll",HERE/"BridgeRenderer.cs"],cwd=tmp,capture_output=True)
        (out/"compiler.log").write_bytes(build.stdout+build.stderr);build.check_returncode()
        def render(rdl,team,ds,fmt,filename,expected=None):
            artifact=out/filename
            run=subprocess.run([exe,rdl,source,team,fmt,artifact,ds],cwd=tmp,capture_output=True,timeout=55)
            message=(run.stdout+run.stderr).decode(errors="replace")
            actual=cells(artifact) if fmt=="EXCELOPENXML" and run.returncode==0 else None
            if fmt=="IMAGE" and run.returncode==0:actual=artifact.read_bytes()[:8].hex()
            records.append(dict(case=filename,definition=rdl.name,definition_sha256=hashfile(rdl),team=team,
                expected=expected,actual=actual,outcome=run.returncode,engine=message,
                artifact_sha256=hashfile(artifact) if artifact.exists() else None,
                passed=run.returncode==0 and actual==expected and "warnings=0" in message))
        render(static,"ALPHA","TeamTotals","EXCELOPENXML","existing-static.xlsx",[["Team totals"]])
        render(static,"ALPHA","TeamTotals","IMAGE","existing-static.png","89504e470d0a1a0a")
        for team in ["ALPHA","BETA"]:
            want=[[gold[team]["heading"]],*gold[team]["details"]]
            render(generated,team,"TeamRows","EXCELOPENXML",team+".xlsx",want)
            render(generated,team,"TeamRows","IMAGE",team+".png","89504e470d0a1a0a")
        render(reverse,"BETA","TeamRows","EXCELOPENXML","descending-BETA.xlsx",
               [[gold["BETA"]["heading"]],*reversed(gold["BETA"]["details"])])
    manifest=dict(cases=records,compiler_sha256=hashfile(csc),nuget={k:v[2] for k,v in DEPS.items()},
                  sources={p.name:hashfile(p) for p in [HERE/"BridgeRenderer.cs",HERE/"generate.py",HERE/"test_bridge.py",HERE/"spec.json",static,source]})
    (out/"checks.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding="utf8")
    print([(r['case'],r['passed']) for r in records])
    return int(any(not r["passed"] for r in records))


if __name__=="__main__":
    a=argparse.ArgumentParser();a.add_argument("--out",type=Path,required=True);a.add_argument("--cache",type=Path,required=True)
    parsed=a.parse_args();sys.exit(check(parsed.out,parsed.cache))
