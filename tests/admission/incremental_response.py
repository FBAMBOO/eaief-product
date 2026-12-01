"""Verify offline scope decisions in a fresh browser and exercise the read-only importer."""
from copy import deepcopy
from hashlib import sha256
import json
import os
from pathlib import Path
from shutil import copyfile
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zipfile import ZipFile

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ops"))
from build_confirmation import render
from incremental_decisions import DISPATCH, PACKET, decode, load_catalog, validate_incremental_decisions
from owner_decisions import validate_owner_decisions


def main():
    with TemporaryDirectory() as temporary, sync_playwright() as playwright:
        directory = Path(temporary)
        preview = directory / "confirmation.html"
        preview.write_text(render(), encoding="utf-8")
        chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
        browser = playwright.chromium.launch(executable_path=str(chrome), headless=True)
        context = browser.new_context(offline=True)
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(preview.as_uri())
        incoming = load_catalog()
        historical = not incoming["items"]
        if historical:
            supplement = decode((ROOT / "evidence/admission/project-development/independent-intake-audit/supplement-001.json").read_bytes())
            incoming = load_catalog(ROOT, supplement["candidate_packet"])
            assert page.locator("#registered-incremental article").count() == len(incoming["items"])
            assert page.locator("#show-scope").is_hidden()
            with patch("build_confirmation.load_catalog", return_value=incoming), patch("build_confirmation.registered_scopes", return_value=[]):
                preview.write_text(render(), encoding="utf8")
            page.reload()
        page.locator("#show-scope").click()
        assert page.locator("#scope-view").is_visible() and page.locator("#scope-export").is_disabled()
        candidates = page.locator("#scope-candidates select")
        count = candidates.count()
        assert count > 1
        ingestion = page.locator("article").filter(has=page.locator("#scope-decision-S-SCOPE-W04-T02"))
        if ingestion.count():
            assert "SQLite" in ingestion.inner_text() and "56 items" in ingestion.inner_text() and "W04-I01" in ingestion.inner_text()
        candidates.first.select_option("APPROVE")
        candidates.last.select_option("DEFER")
        with page.expect_download() as pending:
            page.locator("#scope-export").click()
        target = directory / "response.json"
        pending.value.save_as(target)
        doc = validate_incremental_decisions(target, require_current=not historical)
        if historical:
            try:
                validate_incremental_decisions(target)
            except ValueError:
                pass
            else:
                raise AssertionError("Previously registered candidates offered as fresh grants")
        assert [r["decision"] for r in doc["decisions"]] == ["APPROVE", "DEFER"]
        page.locator("#show-owner").click()
        assert page.locator("#owner-candidates select").count() == 14
        page.locator("#owner-candidates select").first.select_option("RETURN")
        with page.expect_download() as pending:
            page.locator("#owner-export").click()
        original = directory / "original.json"
        pending.value.save_as(original)
        assert validate_owner_decisions(original)["decisions"][0]["decision"] == "RETURN"
        page.locator("#show-legacy").click()
        assert page.locator("#legacy-view").is_visible() and not page.locator("#scope-view").is_visible()
        assert not errors, errors
        browser.close()
        failures = []
        for key in ("subject_sha256", "operation", "tested", "limitations", "target", "x_receipt", "r_receipt",
                    "review_sha256", "node_id", "decision", "duplicate", "binding", "registry_sha256",
                    "evidence_supplement", "candidate_packet"):
            changed = deepcopy(doc)
            if key == "duplicate":
                changed["decisions"].append(changed["decisions"][0])
            elif key == "binding":
                changed["binding"]["target_id"] += "/other"
            elif key == "candidate_packet":
                changed["candidate_packet"]["path"] = "../current.json"
            elif key in ("registry_sha256", "evidence_supplement"):
                changed[key] = "0" * 64
            else:
                changed["decisions"][0][key] = "changed"
            target.write_text(json.dumps(changed), encoding="utf-8")
            try:
                validate_incremental_decisions(target, require_current=not historical)
            except ValueError:
                failures.append(key)
            else:
                raise AssertionError(key)
        original_packet = doc["candidate_packet"]
        live_dispatch = ROOT / DISPATCH
        old_valid = False
        for old_path in live_dispatch.glob("progress-*-scope-candidates.json"):
            if old_path.name == original_packet["path"]:
                continue
            past = load_catalog(ROOT, {"path":old_path.name, "sha256":sha256(old_path.read_bytes()).hexdigest()})
            if not any(r == {k:v for k,v in doc["decisions"][0].items() if k != "decision"} for r in past["items"]):
                continue
            old = {**doc, **{k:v for k,v in past.items() if k != "items"}, "decisions":doc["decisions"][:1]}
            target.write_text(json.dumps(old), encoding="utf-8")
            assert validate_incremental_decisions(target, require_current=not historical) == old
            old_valid = True
            break
        assert old_valid
        shadow = directory / "data"
        pointer = decode((live_dispatch / "current.json").read_bytes())
        pointer["scope_candidates"] = incoming["candidate_packet"]
        pointer["registry"] = decode((live_dispatch / pointer["scope_candidates"]["path"]).read_bytes())["registry"]
        registry = decode((live_dispatch / pointer["registry"]["path"]).read_bytes())
        first = decode((live_dispatch / pointer["scope_candidates"]["path"]).read_bytes())["items"][0]
        rraw = registry["records"]["R-" + first["scope_id"]]["evidence"]["raw"]["path"]
        xraw = registry["records"]["X-" + first["scope_id"]]["evidence"]["raw"]["path"]
        for file in [PACKET, DISPATCH / "current.json", DISPATCH / pointer["registry"]["path"],
                     DISPATCH / pointer["scope_candidates"]["path"], DISPATCH / xraw, DISPATCH / rraw]:
            (shadow / file).parent.mkdir(parents=True, exist_ok=True)
            copyfile(ROOT / file, shadow / file)
        (shadow / DISPATCH / "current.json").write_text(json.dumps(pointer), encoding="utf8")
        modified = shadow / DISPATCH / rraw
        with ZipFile(modified, "a") as enclosed:
            enclosed.writestr("out-of-receipt-observation.txt", b"changed raw attachment")
        try:
            load_catalog(shadow)
        except ValueError as exc:
            assert "Original R package doesn't match" in str(exc)
        else:
            raise AssertionError("Raw archive accepted after an attachment changed")
        print(json.dumps(dict(pending_candidates=count, selected=2, independent_rejections=failures,
                              historical_unchanged_candidate=old_valid, changed_raw_rejected=True,
                              baseline_owner_candidates=14, legacy_view=True, browser_errors=errors)))


if __name__ == "__main__":
    main()
