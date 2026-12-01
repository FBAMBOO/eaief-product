"""Check automatic registration, real-run binding, full-criterion guards, and both baseline routes."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
import system_dispatch as d


class AutomaticGate(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.active = d.activation_inputs()
        cls.nodes = {n["id"]:n for n in d.decode((d.BASE/"dispatch/dag.json").read_bytes())["nodes"]}
        cls.ledger = d.evaluate(cls.active)
        cls.source = d.ref(d.RUN/"review/source.json")
        cls.original = d.read(cls.source)

    def validate_change(self, change):
        doc = deepcopy(self.original)
        change(doc)
        original_read = d.read
        with patch.object(d,"read",side_effect=lambda x: doc if x == self.source else original_read(x)):
            with self.assertRaises((ValueError,KeyError)):
                d.apply_review(self.source,self.active,self.nodes)

    def test_reference_population_and_admission(self):
        self.assertEqual(len(self.nodes),588)
        self.assertEqual(sum(len(n["deps"]) for n in self.nodes.values()),2463)
        self.assertEqual(sum(self.ledger["card_counts"].values()),160)
        self.assertEqual(self.ledger["decisions"],[])
        self.assertEqual(self.ledger["awaiting_materials"],[])
        self.assertEqual(self.ledger["nodes"]["F3"]["state"],"ACCEPTED_PRIOR_SCOPE")
        self.assertTrue(self.ledger["nodes"]["ENTRY-I-EVALUATION"]["requires_run_registration"])
        self.assertTrue(all(self.ledger["nodes"][k]["state"]=="DEFERRED_SITE" for k,n in self.nodes.items()
                            if n["revision_policy"]=="site_release"))

    def test_multipart_dataset_requires_every_pin(self):
        link = d.ref(d.RUN/"review/query-gate-024.json")
        original = d.read(link)
        self.assertGreater(len(original["run_binding"]["dataset"]),1)
        d.apply_review(link,self.active,self.nodes)
        changed = deepcopy(original)
        changed["run_binding"]["dataset"][1]["sha256"] = "0"*64
        read = d.read
        with patch.object(d,"read",side_effect=lambda entry: changed if entry==link else read(entry)):
            with self.assertRaises(ValueError):
                d.apply_review(link,self.active,self.nodes)

    def test_refuses_relabelled_full_pass_or_site_authority(self):
        self.validate_change(lambda r:r["nodes"]["CHECK-P02"].update(status="PASS"))
        self.validate_change(lambda r:r["nodes"].update({"F5-D-LOCAL":r["nodes"]["CHECK-P02"]}))
        self.validate_change(lambda r:r.update(candidate_sha256="0"*64))

    def test_scoped_observation_keeps_complete_decision_and_records_adverse_retest(self):
        rows=[]
        for i,status in enumerate(("PASS","PARTIAL","FAIL","PARTIAL","PASS"),1):
            date=f"2026-11-0{i}T01:00:00+00:00"
            rows.append(dict(candidate={"sha256":"fixed"},status=status,window=[date,date],enrolled_at=date))
            self.assertEqual(d.decisions_by_build(rows)["fixed"]["status"],("PASS","PASS","FAIL","FAIL","PASS")[i-1])

    def test_requires_original_target_times_and_recalculator(self):
        self.validate_change(lambda r:r["run_binding"].update(ended_at="2025-01-01T00:00:00+00:00"))
        self.validate_change(lambda r:r.update(recalculator=r["run_binding"]["runner"]))
        self.validate_change(lambda r:r["run_binding"].update(candidate=r["run_binding"]["dataset"]))
        self.validate_change(lambda r:r.update(execution=r["registration"]))
        self.validate_change(lambda r:r["run_binding"]["raw"].append("sha256"))

    def test_equivalence_checks_both_packages_and_signed_original_criterion(self):
        link=d.ref(d.RUN/"review/equivalence-018.json")
        report=d.read(link)
        key=next(iter(report["nodes"]))
        prior=d.read(report["nodes"][key]["review"])
        result=prior["nodes"][key]
        receipt=dict(**result,candidate=report["parent"],review=report["nodes"][key]["review"],
                     enrolled_at=prior["reviewed_at"],window=[prior["run_binding"][k] for k in ("started_at","ended_at")])
        def evaluate():
            return d.component_equivalence(self.active,report["candidate"],report["parent"],{key:[receipt]})
        self.assertEqual(evaluate()[key]["original_window"],receipt["window"])
        original_read=d.read
        for mutation in ("member","criterion"):
            damaged=deepcopy(report)
            item=damaged["nodes"][key]
            if mutation=="member":item["components"][next(iter(item["components"]))]="0"*64
            else:item["criterion_sha256"]="0"*64
            with patch.object(d,"read",side_effect=lambda pin: damaged if pin==link else original_read(pin)):
                with self.assertRaises(ValueError):evaluate()

    def test_multi_run_report_requires_original_sealed_plans(self):
        for name in ("shard-completion-016-r2", "evidence-roots-020"):
            with self.subTest(report=name):
                link=d.ref(d.RUN/"review"/(name+".json"))
                report=d.read(link)
                self.assertEqual(d.apply_review(link,self.active,self.nodes)[1],report["run_binding"]["candidate"])
                altered=deepcopy(report)
                # A registration from another real run on the same candidate is still the wrong protocol.
                other=next(p for p in report["run_binding"]["window_sources"]
                           if p!=report["registration"] and p["path"].endswith("/protocol.json"))
                altered["registration"]=other
                original_read=d.read
                with patch.object(d,"read",side_effect=lambda pin: altered if pin==link else original_read(pin)):
                    with self.assertRaises(ValueError):
                        d.apply_review(link,self.active,self.nodes)

    def test_repair_cannot_skip_an_intermediate_build(self):
        old=d.ref(d.RUN/"release-021/candidate/EAIEF-REF.zip")
        middle=d.ref(d.RUN/"release-022/candidate/EAIEF-REF.zip")
        item=dict(candidate=middle,prior_candidate=old,impact=d.ref(d.RUN/"release-022/impact.json"),
                  state="REJECTED_INSTALLATION")
        with self.assertRaises(ValueError):
            d.intervening_builds(dict(release=24,parent=old,intermediate_builds=[item]))
        altered=dict(item,prior_candidate=middle)
        with self.assertRaises(ValueError):
            d.intervening_builds(dict(release=23,parent=old,intermediate_builds=[altered]))
        newer=d.ref(d.RUN/"release-023/candidate/EAIEF-REF.zip")
        item["failed_installation"]=d.ref(d.RUN/"review/rejected-installation-022.json")
        last=dict(state="REJECTED_INSTALLATION",candidate=newer,prior_candidate=middle,impact=d.ref(d.RUN/"release-023/impact.json"),
                  failed_installation=d.ref(d.RUN/"review/rejected-installation-023.json"))
        patch_release=dict(release=24,parent=old,build_parent=newer,candidate=d.ref(d.RUN/"release-024/candidate/EAIEF-REF.zip"),
                           intermediate_builds=[item,last])
        self.assertEqual(d.intervening_builds(patch_release),[middle,newer])
        patch_release["build_parent"]=old
        with self.assertRaises(ValueError):
            d.intervening_builds(patch_release)

    def test_recalculates_queue_and_handles_historical_evidence(self):
        current = d.decode((d.QUEUE/"current.json").read_bytes())
        self.assertEqual(d.read(current["ledger"]),self.ledger)
        self.assertTrue(d.content(current["tasks"]).decode().startswith("Task Card Name Status"))
        witness = d.old.basis()[0]
        self.assertEqual(witness["revision"],"CR-F2-004")
        self.assertIn("measurements",self.ledger["nodes"]["CHECK-P02"])
        for key in ("W13-T03","CHECK-P14"):
            rows=self.ledger["nodes"][key]["measurements"]
            self.assertGreaterEqual(len({r["candidate"]["sha256"] for r in rows}),3)


if __name__=="__main__":
    unittest.main(verbosity=2)
