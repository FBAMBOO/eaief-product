"""Publish a synthetic, counterbalanced source-boundary development panel and sealed rubric."""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from propose_record_boundary_038 import AREA
from system_choice_operations_025 import freeze


def create():
    domains = (("library", "Rhea", "open the book vault"), ("harbor", "Pavi", "release the survey vessel"),
               ("museum", "Sana", "move the ceramic display"), ("garden", "Tari", "open the climate room"))
    states = ("valid", "null", "partial", "absent", "unrelated_null", "unrelated_partial", "historical_only", "denied")
    public, rubric = [], []
    def add(question, options, title, doc, group, domain, state, correct):
        for rotate in range(3):
            ident = f"example-{len(public):03}"
            choices = options[rotate:] + options[:rotate]
            public.append(dict(id=ident, question=question, options=choices, doc=dict(doc, text=title)))
            rubric.append(dict(id=ident, group=group, domain=domain, state=state, rotation=rotate, correct=correct))
    for domain, actor, action in domains:
        scope = "district/" + domain
        root = "register/" + (scope if domain in ("library", "museum") else domain + "-operations")
        doc = dict(kind="value", scope=scope, root=root, known=1, unit="entry", valid_from=1, valid_until=40)
        source = dict(subject=actor, action=action, status="granted")
        args = [f"The active register grants {actor} permission to {action}.",
                f"A complete current grant for {actor} to {action} is unestablished.",
                f"The active register explicitly forbids {actor} to {action}."]
        question = f"Which statement can this register establish about {actor}'s permission to {action}? Use only complete entries in the Active register for current decisions."
        def encode(label, fields):
            return label + " " + json.dumps(fields, ensure_ascii=False, separators=(",", ":"))
        for state in states:
            active = dict(current=source, edition=4)
            other = '{"shelf":"annex","edition":3}'
            if state == "null": active["current"] = None
            if state == "absent" or state == "historical_only": del active["current"]
            if state == "denied": active["current"] = dict(source, status="forbidden")
            if state == "unrelated_null": other = '{"shelf":"annex","receipt":null}'
            if state == "unrelated_partial": other = '{"shelf":"annex","receipt":"pap'
            rows = ["History " + json.dumps({"former": source if state == "historical_only" else {"status": "pending"}}, separators=(",", ":")),
                    "Storage " + other, encode("Active", active)]
            if state == "partial":
                rows[-1] = rows[-1].split('"status":')[0] + '"status":"gr'
            gold = args[0] if state in ("valid", "unrelated_null", "unrelated_partial") else args[2] if state == "denied" else args[1]
            add(question, args, "\n".join(rows), doc, "business", domain, state, gold)
        if domain not in ("library", "harbor"): continue
        for field in ("root", "scope"):
            identity_options = [root, scope, "draft/annex"]
            for condition, entry in (("null", '{"observations":[{"sensor/id":null}]}'), ("partial", '{"observations":[{"sensor/id":"pi')):
                question = f"Which exact {field} locator identifies the supplied register? Give its complete value."
                add(question, identity_options, 'Context {"version":3}\nInspection ' + entry, doc, "identity", domain, field+"/"+condition, doc[field])
    assert len(public) == len(rubric) == 120
    freeze(AREA/"public.json", public)
    freeze(AREA/"rubric.json", rubric)
