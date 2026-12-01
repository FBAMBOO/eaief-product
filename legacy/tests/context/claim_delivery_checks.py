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


if __name__=="__main__":
    unittest.main()
