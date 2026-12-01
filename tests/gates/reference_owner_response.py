"""Replay the six-item CR-F2-004 owner return and test its pilot completion witness."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
import reference_dispatch as dispatch


class OwnerReturnChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = dispatch.RUN / "owner-return-1796049914366"
        f3_batch = dispatch.ref(folder / "phase/F3-batch.json")
        decisions = dispatch.QUEUE / "decisions"
        last = next(decisions.glob("*-" + f3_batch["sha256"] + ".json"))
        evaluation = dispatch.ref(folder / "evaluation/assessment.json")
        owner_decisions = dispatch.QUEUE / "owner-decisions"
        source = dispatch.read(evaluation)
        cls.response = dispatch.read(source["owner_original"])
        cls.snapshot = source["ledger_at_export"]
        cls.execution_ledger = dispatch.read(cls.snapshot)
        cls.awaiting = {"ENTRY-I-EVALUATION", "S-SCOPE-W12-T04", "S-SCOPE-W12-F21", "S-SCOPE-W12-F22"}
        cls.signed = {"F3": "acceptance sign-off", "SIGN-AC10": "acceptance of agreed upon results"}
        cls.asserted_at = datetime.fromisoformat(cls.response["exported_at"])
        future = cls.asserted_at + timedelta(days=50)

        class AfterExpiry(datetime):
            @classmethod
            def now(cls, tz=None):
                return future.astimezone(tz or timezone.utc)

        # Later admissions belong to later cases. Replay only the journal prefix and owner return under test.
        original_glob = Path.glob

        def at_return(path, pattern):
            entries = original_glob(path, pattern)
            if path == decisions:
                return (p for p in entries if p.name <= last.name)
            if path == owner_decisions:
                return (p for p in entries if p.name == evaluation["sha256"] + ".json")
            return entries

        cls.enterClassContext(patch.object(Path, "glob", at_return))
        cls.enterClassContext(patch.object(dispatch, "datetime", AfterExpiry))
        cls.batches = [dispatch.decode(f.read_bytes()) for f in sorted(decisions.glob("*.json"))]
        cls.assessments = {r["node"]: {"row": r} for b in cls.batches for r in b["rows"]
                           if not r.get("additional_scope") and not r.get("additional_grant")}
        cls.pilot = cls.assessments["RUN-F3"]["row"]
        cls.result = dispatch.evaluate()
        cls.nodes = cls.result["nodes"]

    def test_two_enrolled_owner_decisions_bind_the_export(self):
        self.assertEqual(set(self.response["items"]), self.signed.keys() | self.awaiting)
        self.assertEqual(self.response["ledger"], self.snapshot["sha256"])
        for key, choice in self.signed.items():
            with self.subTest(node=key):
                row = self.assessments[key]["row"]
                decision = dispatch.read(row["authority"])
                self.assertIn(key, self.execution_ledger["decisions"])
                self.assertEqual(row["decision_snapshot"], self.snapshot)
                self.assertEqual(dispatch.read(row["owner_response"]), self.response)
                self.assertEqual(choice, self.response["items"][key])
                self.assertEqual(choice, decision["verbatim_decision"])
                self.assertEqual(decision["authority_id"], self.response["author"])
                self.assertEqual(datetime.fromisoformat(decision["at"]), self.asserted_at)
                self.assertEqual(self.nodes[key]["state"], "ACCEPTED")
                self.assertEqual(self.nodes[key]["receipt"], dispatch.fingerprint(row))

    def test_four_approved_scopes_still_require_material(self):
        self.assertEqual(set(self.result["awaiting_materials"]), self.awaiting)
        for key in self.awaiting:
            with self.subTest(node=key):
                item = self.nodes[key]
                approval = item["owner_decision"]
                assessment = dispatch.read(approval["assessment"])["nodes"][key]
                self.assertEqual(dispatch.read(approval["response"]), self.response)
                self.assertEqual(approval["project_approval"], "APPROVED")
                self.assertEqual(approval["status"], "AWAITING_MATERIAL")
                self.assertTrue(assessment["qualification"])
                self.assertLess(datetime.fromisoformat(assessment["application_window"]["until"]), self.asserted_at)
                self.assertNotIn(key, self.result["decisions"])
                self.assertNotIn(key, self.result["ready"])
                self.assertFalse(item.get("receipt"))

    def test_completion_after_expiration_does_not_issue_new_permission(self):
        completion = self.nodes["RUN-F3"]
        self.assertEqual(completion["completed_run_ledger"], self.snapshot)
        self.assertEqual(completion["receipt"], dispatch.fingerprint(self.pilot))
        for key in ("F3-SLICE", "ENTRY-F3", "RUN-F3"):
            self.assertTrue(dispatch.witnessed_check(self.assessments[key]["row"], self.execution_ledger))
        for key in ("QUAL-I-IDENTITY", "QUAL-I-SOURCE", "F3-SLICE", "ENTRY-F3"):
            self.assertFalse(self.nodes[key].get("receipt"), key)
        replacement = dict(self.pilot, supersedes=completion["receipt"])
        projection = dispatch.evaluate(extra={"baseline": self.result["baseline"], "rows": [replacement]})
        self.assertEqual(projection["nodes"]["RUN-F3"]["state"], "WAIT_DEPENDENCIES")
        self.assertFalse(projection["nodes"]["F3"].get("receipt"))

    def test_completion_requires_committed_row_and_exact_current_dependencies(self):
        check = dispatch.completed_pilot
        self.assertIsNone(check(self.pilot, self.assessments, self.nodes, []))
        for key in ("F3-SLICE", "ENTRY-F3", "RUN-F3"):
            with self.subTest(missing_journal=key):
                remaining = {k: v for k, v in self.assessments.items() if k != key}
                self.assertIsNone(check(self.pilot, remaining, self.nodes, self.batches))
        for key in ("W05-T02", "QUAL-I-SOURCE"):
            with self.subTest(withdrawn_dependency=key):
                changed = {**self.nodes, key: {"state": "REWORK"}}
                self.assertIsNone(check(self.pilot, self.assessments, changed, self.batches))

    def test_completion_rejects_witness_with_another_review_or_missing_live_parent(self):
        real_read = dispatch.read
        for key, field, value in (("RUN-F3", "review", self.pilot["subject"]),
                                  ("ENTRY-F3", "state", "INACTIVE_PERMISSION")):
            with self.subTest(node=key, field=field):
                altered = deepcopy(self.execution_ledger)
                altered["nodes"][key][field] = value
                with patch.object(dispatch, "read", side_effect=lambda ref: altered if ref == self.snapshot else real_read(ref)):
                    self.assertIsNone(dispatch.completed_pilot(self.pilot, self.assessments, self.nodes, self.batches))


if __name__ == "__main__":
    unittest.main(verbosity=2)
