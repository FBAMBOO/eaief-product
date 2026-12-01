"""Source validity, role order and multi-claim controls for the actual pre-delivery verifier."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"src"))
from eaief.context.claim_delivery import assess_choice


class ClaimDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.options=["Release the instrument.","Send to calibration.","Request a review."]
        self.ids=["lot-81","jig-37"]
        self.claim=dict(subjects=self.ids,ordered=False,record_label="Comparator result",
            endpoint_fields=["links"],finding_field="decision",outcomes=dict(zip(self.options[:2],("conforms","adjust"))),
            source_roots=["metrology/book"])
        self.rule=dict(pending_option=self.options[-1],claims=[self.claim])
        self.doc=dict(root="metrology/book",approved=True,tenant="lab",source_sha256="c"*64,source_snapshot="d"*64,
            source_ref=dict(tenant="lab",id="ledger",revision=4,kind="information"),
            evidence_ref=dict(tenant="lab",id="c"*64,revision=4,kind="evidence"))

    def actual(self,rows,choice="A"):
        def line(row):
            return "Comparator result "+json.dumps(row)
        docs=[dict(self.doc,text="\n".join(line(r) for r in rows))]
        return assess_choice("What does this result establish?",self.options,docs,choice,rule=self.rule,as_of=14,known_at=18)

    def row(self, **kwargs):
        return dict(dict(links=self.ids,decision="conforms",status="final"),**kwargs)

    def test_positive_and_contradiction(self):
        for choice,word,option in (("A","conforms",self.options[0]),("B","adjust",self.options[1])):
            r=self.actual([self.row(links=self.ids[::-1],decision=word)],choice)
            self.assertEqual((r["status"],r["option"],r["witnesses"][0]["line"]),("verified",option,1))
        for wrong in ("B","C",None,"A or B"):
            r=self.actual([self.row()],wrong)
            self.assertEqual((r["status"],r["option"]),("pending_verification",None))

    def test_same_pair_retraction_and_unknown_status(self):
        for fields in ({"status":"retracted"}, {"retracted":True}, {"status":"unrecognized"}):
            with self.subTest(fields=fields):
                self.assertEqual(self.actual([self.row(), self.row(**fields)])["status"], "pending_verification")
        for fields in ({"retracted":False}, {"status":"draft"}, {"status":"retracted","links":["other-45","other-12"]}):
            with self.subTest(fields=fields):
                self.assertEqual(self.actual([self.row(), self.row(**fields)])["status"], "verified")

    def test_no_join_across_records_or_endpoints(self):
        for rows in ([self.row(links=[self.ids[0],"bar-1"]),self.row(links=["rod-9",self.ids[1]])],
                     [self.row(links=self.ids+["rod-9"])],[self.row(links=[{"id":i} for i in self.ids])]):
            with self.subTest(rows=rows):
                self.assertEqual(self.actual(rows)["option"],self.options[-1])
        self.claim["ordered"]=True
        self.assertEqual(self.actual([self.row(links=self.ids[::-1])])["status"],"pending_verification")
        self.claim["endpoint_fields"]=["from","to"]
        r=self.actual([{"from":self.ids[0],"to":self.ids[1],"decision":"conforms","status":"approved"}])
        self.assertEqual(r["status"],"verified")

    def test_effective_sources(self):
        for fields in ({"status":"draft"},{"withdrawn":True},{"status":"revoked"},{"valid_from":15},
                       {"valid_until":14},{"known_at":19},{"revoked":"no"},{"status":None}):
            with self.subTest(fields=fields):
                self.assertEqual(self.actual([self.row(**fields)])["status"],"pending_verification")
        for second in (self.row(links=self.ids[::-1],withdrawn=True), self.row(decision="adjust")):
            self.assertEqual(self.actual([self.row(),second])["status"],"pending_verification")
        self.assertEqual(self.actual([self.row(valid_from=14,valid_until=15,known_at=18)])["status"],"verified")
        self.doc["evidence_ref"]["revision"]=3
        self.assertEqual(self.actual([self.row()])["claims"][0]["state"],"unbound_source")

    def test_every_claim_must_hold(self):
        self.rule["claims"].append(dict(deepcopy(self.claim),subjects=["plate-12","wire-26"]))
        r=self.actual([self.row()])
        self.assertEqual([c["state"] for c in r["claims"]],["supported","no_final_finding"])
        self.assertEqual(r["status"],"pending_verification")
        self.rule["pending_option"]=None
        self.assertIsNone(self.actual([self.row()])["option"])
        self.assertEqual(self.actual([self.row(),self.row(links=["plate-12","wire-26"])])["status"],"verified")

    def test_missing_rule_and_unrelated_tasks(self):
        unclear=assess_choice("Compare p-32 with s-47.",self.options,[],"A")
        self.assertEqual((unclear["status"],unclear["option"]),("pending_verification",None))
        self.assertEqual(assess_choice("Read the current temperature.",self.options,[],"A")["status"],"not_applicable")
        for question in ("Plan a pair of shifts.","Sum this pair of account amounts.","Compute full-time equivalent staffing.",
                         "Compare API-1 with API-2 for latency.","Compare Q1 with Q2 revenue."):
            self.assertEqual(assess_choice(question,self.options,[],"A")["status"],"not_applicable")

    def test_negated_final_label_and_withdrawal(self):
        for label in ("Not approved final finding","Not yet verified result","Non-final decision","Pending final signoff"):
            self.claim["record_label"]=label
            doc=dict(self.doc,text=label+" "+json.dumps(self.row()))
            decision=assess_choice("",self.options,[doc],"A",rule=self.rule)
            self.assertEqual(decision["status"],"pending_verification")
        self.claim["record_label"]="Accepted measurement"
        final=json.dumps(self.row())
        doc=dict(self.doc,text="Accepted measurement "+final+"\nWithdrawn measurement "+final)
        self.assertEqual(assess_choice("",self.options,[doc],"A",rule=self.rule)["claims"][0]["state"],"withdrawn")

    def test_end_of_recorded_period(self):
        self.assertEqual(self.actual([self.row(known_until=18)])["status"],"pending_verification")

    def typed(self,kind,line,*,choice="A",selectors=None,finding="decision",**format_options):
        self.claim.update(ordered=True,endpoint_fields=selectors or ["lot","jig"],finding_field=finding,
            source_format=dict(kind=kind,metadata=["Inventory {hex}: {uint} units."],draft_labels=["Preview"],
                               withdrawal_labels=["Retired"],**format_options))
        return assess_choice("What was verified?",self.options,[dict(self.doc,text=line)],choice,
            rule=self.rule,required=True,as_of=14,known_at=18)

    def test_typed_record_formats_and_opposite_findings(self):
        label=self.claim["record_label"]
        for answer,decision in (("A","conforms"),("B","adjust")):
            examples=[
                ("json",label+' {"pair/~":{"lot":"lot-81","jig":"jig-37"},"d":"'+decision+'"}',
                 dict(selectors=["/pair~1~0/lot","/pair~1~0/jig"],finding="d")),
                ("csv",f'{label},"lot-81",jig-37,{decision},"note, units"',dict(columns=["label","lot","jig","decision","note"])),
                ("tsv","\t".join((label,*self.ids,decision)),dict(columns=["label","lot","jig","decision"])),
                ("kv",f"{label} | lot=lot-81 | decision={decision} | jig=jig-37",{}),
                ("template",f"{label}: lot-81 / jig-37; result {decision}.",
                 dict(template="{label}: {lot} / {jig}; result {decision}."))]
            for kind,line,config in examples:
                with self.subTest(kind=kind,decision=decision):
                    result=self.typed(kind,"Inventory 9ab: 12 units.\n"+line,choice=answer,**config)
                    self.assertEqual((result["status"],result["option"],result["witnesses"][0]["line"]),
                                     ("verified",self.options["AB".index(answer)],2))

    def test_typed_current_complete_exact_pair(self):
        line='Comparator result {"lot":"lot-81","jig":"jig-37","decision":"conforms"}'
        for suffix in ("unknown line","Inventory 9a:",line.replace("Comparator result","Retired"),
                       line[:-1]+',"status":"unrecognized"}',line.replace("conforms","adjust"),
                       line[:-1]+',"lot":"lot-81"}',line[:-1]+',"weight":NaN}'):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.typed("json",line+"\n"+suffix)["status"],"pending_verification")
        self.assertEqual(self.typed("json",line+"\n"+line.replace("Comparator result","Preview"))["status"],"verified")
        self.assertEqual(self.typed("json",line.replace('"lot-81","jig":"jig-37"','"jig-37","jig":"lot-81"'))["status"],"pending_verification")
        for values in ([*self.ids,"also-8"], self.ids):
            source="Comparator result "+json.dumps(dict(links=values,decision="conforms"))
            actual=self.typed("json",source,selectors=["/links/0","/links/1"])
            self.assertEqual(actual["status"],"verified" if len(values)==2 else "pending_verification")

    def test_controlled_decision_missing_rule_and_ordinary_delivery(self):
        for required,status in ((True,"pending_verification"),(False,"not_applicable")):
            result=assess_choice("Inspect two parts together.",self.options,[],"A",required=required)
            self.assertEqual((result["status"],result["option"]),(status,None))


if __name__=="__main__":
    unittest.main()
