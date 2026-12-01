"""Exercise materials-only feedback and preserve the native owner form byte for byte."""
import json
from datetime import datetime, timezone
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ops"))
import decision_bundle
import final_confirmation_return as materials


def original(document):
    return (json.dumps(document, ensure_ascii=False, indent=2) + "\n").encode()


class FinalConfirmationReturnTest(unittest.TestCase):
    def setUp(self):
        self.model = {"catalog_sha256": "a" * 64, "groups": [], "cases": [],
                      "gates": [{"id": gate, "fields": [{"id": "ref"}]} for gate in ("F2", "F3")]}
        self.time = datetime.now(timezone.utc).isoformat()
        row = dict(id="F2", status="PROVIDED", fields={"ref": "Archive index"})
        self.form = dict(schema=materials.SCHEMA, exported_at=self.time,
                         catalog_sha256=self.model["catalog_sha256"], items=[row])

    def test_materials_status_and_fields(self):
        for status in ("PENDING", "DEFER", "UNAVAILABLE"):
            row = dict(id="F2", status=status, fields={})
            with self.subTest(status=status):
                self.assertEqual(materials.validate(original(dict(self.form, items=[row])), self.model)["items"], [row])
        row = self.form["items"][0]
        for change in (dict(catalog_sha256="b" * 64), dict(items=[row, row]),
                       dict(items=[dict(row, id="SIGN-AC12")]), dict(items=[dict(row, status="APPROVE")]),
                       dict(items=[dict(row, fields={})]), dict(items=[dict(row, fields={"review": "Pass"})]),
                       dict(items=[dict(row, fields={"ref": " "})])):
            with self.subTest(change=change), self.assertRaises(ValueError):
                materials.validate(original(dict(self.form, **change)), self.model)

    def test_separate_forms_preserve_original_bytes(self):
        owner_schema = "eaief-ac-owner-decisions-v1"
        owner_pin = "b" * 64
        decision = dict(node_id="SIGN-AC12", target_sha256=owner_pin, decision="DEFER")
        owner = original(dict(schema=owner_schema, exported_at=self.time, decisions=[decision]))
        material = original(self.form)
        offer = dict(node_id="SIGN-AC12", target_sha256=owner_pin)
        for inputs in ([material], [material, owner]):
            with (self.subTest(count=len(inputs)), patch("acceptance_owner.offers", return_value=[offer]),
                  patch("decision_bundle.final_materials", side_effect=lambda raw: materials.validate(raw, self.model))):
                bundle = original(dict(schema="eaief-combined-development-decisions-v1", exported_at=self.time,
                                       forms=[inner.decode() for inner in inputs]))
                forms = decision_bundle.unpack(bundle)
                self.assertEqual(list(forms.values()), inputs)
                for schema, raw in forms.items():
                    self.assertEqual(decision_bundle.original_form(bundle, schema), raw)


if __name__ == "__main__":
    unittest.main()
