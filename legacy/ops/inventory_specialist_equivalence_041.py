"""Catalog byte identities and original result objects for passive specialist-evidence reuse."""
from collections import Counter
from hashlib import sha256
from pathlib import Path
import gzip
import json
import sys
from zipfile import ZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_system_reuse import OUT,ROOT,checked,read,ref
from verify_system_root_causes_025 import immutable

AREA=OUT.parent/"remediation-041/specialist-equivalence"
OLD=ROOT/"evidence/revised-generic/20261130/f4/historical-observations.json"
PREVIOUS=OUT.parent/"remediation-025/specialist-inventory/comparison.json"
IDS={f"T-AC{n}-{s}" for n in ("02","11") for s in "PNR"}


def fingerprint(o):
    return sha256(json.dumps(o,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()).hexdigest()


def build():
    AREA.mkdir(exist_ok=True,parents=True)
    history=read(OLD);old=history["subject"];new=read(OUT/"installed-reference-024.json")["candidate"]
    previous=read(PREVIOUS);assert old!=new==previous["candidate"] and previous["prior_index"]==ref(OLD)
    pairs=[]
    for pin in (old,new):
        with ZipFile(checked(pin)) as z:
            infos=z.infolist();assert len({i.filename for i in infos})==len(infos) and not any(i.is_dir() for i in infos)
            pairs.append({i.filename:{"bytes":i.file_size,"sha256":sha256(z.read(i)).hexdigest()} for i in infos})
    names=sorted(pairs[0].keys()|pairs[1].keys())
    members={p:dict(prior=pairs[0].get(p),current=pairs[1].get(p),
                    state="added" if p not in pairs[0] else "removed" if p not in pairs[1] else "equal" if pairs[0][p]==pairs[1][p] else "changed") for p in names}
    manifest=immutable(AREA/"member-manifest.json",dict(program=ref(Path(__file__).resolve()),historical=old,current=new,
                       counts=Counter(r["state"] for r in members.values()),members=members))
    cases={}
    for c in history["system_cases"]:
        if c["id"] not in IDS:continue
        selected=[]
        for s in c["sources"]:
            source={k:s[k] for k in ("path","sha256")};p=checked(source);raw=p.read_text(encoding="utf8")
            lines=raw.splitlines();is_array=p.suffix==".json"
            rows=json.loads(raw) if is_array else [json.loads(v) for v in lines]
            for source_row in s["observed_rows"]:
                n=source_row["row"];r=rows[n-1];label=r["case"]+(" / "+r["test"] if "test" in r else "")
                assert label==source_row["assertion"] and r["passed"] is True and fingerprint(r.get("actual",r.get("observed")))==fingerprint(r["expected"])
                selected.append(dict(source=source,ordinal=n,encoding="JSON_ARRAY" if is_array else "JSONL",assertion=label,
                    observed_value_sha256=fingerprint(r.get("actual",r.get("observed"))),expected_sha256=fingerprint(r["expected"]),
                    object_sha256=fingerprint(r),physical_line_sha256=sha256(lines[n-1].encode()).hexdigest(),passed=True,
                    has_task_variant_seed=all(k in r for k in ("task","variant","seed")),has_specialist_receipt="specialist_receipt" in r))
        cases[c["id"]]=dict(classification=c["original_class"],remaining_specialist=c["qualified_specialist_record_needed"],
            rows=len(selected),counts_by_encoding=Counter(i["encoding"] for i in selected),selected=selected)
    assert cases.keys()==IDS
    sources=immutable(AREA/"historical-observations.json",dict(historical_index=ref(OLD),previous_inventory=ref(PREVIOUS),
        historical=old,member_manifest=manifest,logical_object_digest="SHA-256 of UTF-8 sorted compact JSON; source file bytes are separately pinned.",cases=cases))
    return manifest,sources


if __name__=="__main__":print(build())
