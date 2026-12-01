"""Verify 036/7B native receipts and reconstruct a signed job disposition from fresh records."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
import verify_retrieval_transfer_037 as audit
from seal_order_capability_040 import PANEL,KEY,AAD
from verify_system_retrieval_gate_036 import inspect
from verify_system_reuse import checked,read,ref


def decide(question,source,options):
    job=re.search(r'\bjob (lot-[a-f0-9]{8})',question)[1]
    clear,back=re.findall(r"calls for '([^']+)'",question)
    unknown,=set(options)-{clear,back}
    decisions=[json.loads(row) for row in re.findall(r"Signed disposition (\{[^{}]+\})",question+"\n"+source)]
    current=[row["state"] for row in decisions if row["job"]==job]
    assert len(current)<=1
    return {"clear":clear,"return":back,"pending":unknown}[current[0] if current else "pending"]


def verify():
    plan=read(PANEL/"commitment.json")
    run=PANEL.parent/"blind-native-036"
    enrolled=read(checked(read(run/"end.json")["registration"]))
    assert enrolled["candidates"]=={"036":plan["candidate"]} and enrolled["weights"]==plan["model_sha256"]
    assert enrolled["scorer"]==ref(Path(__file__).resolve()) and read(checked(enrolled["admission"]))["eligible"]
    for k in ("descriptor","supply","model_adapter"):checked(enrolled[k])
    subject=read(checked(enrolled["descriptor"]))
    assert subject["previous_descriptor"]==plan["descriptor"] and subject["candidate"]==plan["candidate"] and subject["source"]==enrolled["supply"]
    audit.location=lambda track:(PANEL,KEY,AAD)
    audit.solve=decide
    return audit.audit("order-capability",["036"],inspect,Path(__file__).resolve())


if __name__=="__main__":print(verify())
