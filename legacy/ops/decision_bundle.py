"""Read and validate each byte-preserved form in a combined development decision export."""
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from check_confirmation import MAX_BYTES, decode
from project_dispatch import check, sha
from f4_materials import bounded_read, catalog
from f4_repairs import validate as repair_decision
from f4_permits import validate as permit_decision
from acceptance_owner import validate as owner_decision
from final_confirmation_return import SCHEMA as MATERIALS_SCHEMA, validate as final_materials

MAX_FORMS = 4


def original_form(raw, schema):
    """Recover exact submitted form bytes for historical receipt verification."""
    check(len(raw)<=MAX_BYTES,"Submission of documents in excess of the maximum receipt limit")
    doc=decode(raw)
    if doc["schema"]==schema:
        return raw
    check(doc["schema"]=="eaief-combined-development-decisions-v1" and isinstance(doc.get("forms"),list)
          and 1<=len(doc["forms"])<=MAX_FORMS,"Submission of documentation is not a consolidated decision on this item")
    matches=[form.encode("utf8") for form in doc["forms"] if isinstance(form,str) and decode(form.encode("utf8"))["schema"]==schema]
    check(len(matches)==1,"No original decision found")
    return matches[0]


def unpack(raw):
    check(len(raw)<=MAX_BYTES,"Merger decision exceeded receipt limit")
    body=decode(raw)
    check(set(body)=={"schema","exported_at","forms"} and body["schema"]=="eaief-combined-development-decisions-v1",
          "Merge Decision Format Different")
    stamp=datetime.fromisoformat(body["exported_at"].replace("Z","+00:00"))
    check(stamp.tzinfo and stamp<=datetime.now(timezone.utc),"The merger decision date is invalid")
    check(isinstance(body["forms"],list) and 1<=len(body["forms"])<=MAX_FORMS,"Type I to IV completed responses to be exported")
    forms={}
    for text in body["forms"]:
        check(isinstance(text,str),"Inline decision missing original")
        content=text.encode("utf8")
        kind=decode(content)["schema"]
        check(kind not in forms,"There’s been a lot of decisions")
        if kind=="eaief-isolated-remediation-decisions-v1":
            form=repair_decision(content)
        elif kind=="eaief-f4-isolated-permit-decisions-v1":
            form=permit_decision(content,catalog())
        elif kind=="eaief-ac-owner-decisions-v1":
            form=owner_decision(content)
        elif kind==MATERIALS_SCHEMA:
            form=final_materials(content)
        else:
            raise ValueError("Unknown Inline Decision")
        check(datetime.fromisoformat(form["exported_at"].replace("Z","+00:00"))<=stamp,"Include decision date later than merge export")
        forms[kind]=content
    return forms


if __name__=="__main__":
    for name,raw in unpack(bounded_read(Path(sys.argv[1]))).items():
        print(name,sha(raw))
