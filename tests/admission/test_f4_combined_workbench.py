"""Check the real offline workbench and its read-only intake parser. Test downloads stay temporary."""
import argparse
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"ops"))
from decision_bundle import unpack

REPAIR="eaief-isolated-remediation-decisions-v1"
PERMIT="eaief-f4-isolated-permit-decisions-v1"
OWNER="eaief-ac-owner-decisions-v1"
PERMIT_NODE="S-SCOPE-W12-A12"
OWNER_NODE="SIGN-AC13"
REPAIR_NODE="W12-T08"
SHA=lambda data:sha256(data).hexdigest()
HTML=ROOT/"evidence/admission/confirmation-workbench.html"


def assert_rejected(raw, expected_reason):
    try:
        unpack(raw)
    except (ValueError, TypeError, KeyError) as exc:
        if expected_reason and not expected_reason in str(exc):
            raise AssertionError(f"Different validator reason: {exc}") from exc
        return str(exc)
    raise AssertionError("The read-only validator accepted an invalid QA response")


def run_view(browser,html,folder,proof_dir,width):
    context=browser.new_context(offline=True,accept_downloads=True,is_mobile=width<500,has_touch=width<500,
                                timezone_id="Asia/Shanghai",viewport={"width":width,"height":850})
    page=context.new_page()
    errors=[]; network=[]; downloads=[]; passed=[]; measured=[]
    page.set_default_timeout(7000)
    page.on("pageerror",lambda err:errors.append(str(err)))
    page.on("request",lambda req:network.append(req.url) if not req.url.startswith(("file:","data:","blob:")) else None)
    page.on("websocket",lambda ws:network.append(ws.url))
    page.on("download",lambda item:downloads.append(item.suggested_filename))
    def check(name,ok):
        if not ok:raise AssertionError(f"{width}px: {name}")
        passed.append(name)
    def export(tag):
        before=len(downloads)
        with page.expect_download() as file:
            page.locator("#decision-bundle").click()
        name=file.value.suggested_filename
        check(tag+" single combined download",len(downloads)==before+1 and name.startswith("EAIEF-combined-decisions-"))
        path=folder/f"{width}-{tag}.json"
        file.value.save_as(path)
        raw=path.read_bytes()
        body=json.loads(raw)
        contents=unpack(raw)
        check(tag+" nested original bytes",all(contents[json.loads(t)["schema"]]==t.encode("utf8") for t in body["forms"]))
        measured.append(dict(tag=tag,download_sha256=SHA(raw),inner_sha256={k:SHA(v) for k,v in contents.items()}))
        return {k:json.loads(v)["decisions"] for k,v in contents.items()},body
    try:
        page.goto(html.as_uri(),wait_until="load")
        page.locator("#show-f4").click()
        check("F4 view opens offline",page.locator("#f4-view").is_visible())
        eligible=page.locator("#f4-eligible")
        eligible.check()
        page.locator('#f4-list [data-node="'+PERMIT_NODE+'"]').click()
        permit=page.locator("#f4-permit-decision")
        repair=page.locator("#repair-"+REPAIR_NODE)
        owner=page.locator("#ac-owner-"+OWNER_NODE)
        bundle=page.locator("#decision-bundle")
        check("three distinct pending decisions are reachable",all(x.is_visible() for x in [repair,owner,permit,bundle]))
        check("no preselected approvals",all(x.input_value()=="" for x in [repair,owner,permit]) and bundle.is_disabled())
        handoff=json.loads((ROOT/"evidence/SIGN-AC13/qa-ready-001/handoff.json").read_bytes())
        source=ROOT/handoff["qa"]["path"]
        evidence=json.loads(source.read_bytes())
        box=owner.locator("xpath=ancestor::article")
        box.get_by_text("Scope tested by independent QA and outstanding items",exact=True).click()
        link=box.get_by_role("link",name="View the independent QA record")
        check("owner QA links to the exact pinned local source",
              SHA(source.read_bytes())==handoff["qa"]["sha256"] and link.evaluate("a=>a.href")==source.as_uri())
        check("QA scope rendered for the owner",evidence["scope"] in box.inner_text())
        box.get_by_text("View the tested version and review receipt for each case",exact=True).click()
        check("four accepted subjects and independent owner target visible",
              handoff["target_sha256"] in box.inner_text() and len(handoff["target"]["evidence"])==4 and all(
                  key in box.inner_text() and ref["subject_sha256"] in box.inner_text()
                  for key,ref in handoff["target"]["evidence"].items()))
        repair.select_option("DEFER");owner.select_option("RETURN");permit.select_option("APPROVE")
        expect_target=page.evaluate("""(node) => window.EAIEF.data.f4Preparation.items.find(r=>r.node_id===node).permit_offer.target_sha256""",PERMIT_NODE)
        def rejected_window(tag):
            before=len(downloads)
            bundle.click()
            page.wait_for_function("""() => document.getElementById('decision-bundle-feedback').textContent.includes('Time')""")
            check(tag+" no partial form or single download",len(downloads)==before)
            check(tag+" actionable window feedback","Time" in page.locator("#f4-feedback").inner_text())
        rejected_window("missing window")
        now=datetime.now(timezone(timedelta(hours=8))).replace(second=0,microsecond=0)
        begin,end=now-timedelta(minutes=3),now+timedelta(hours=2)
        def times(a,b):
            page.locator("#f4-permit-start").fill(a.strftime("%Y-%m-%dT%H:%M"))
            page.locator("#f4-permit-end").fill(b.strftime("%Y-%m-%dT%H:%M"))
        times(end,begin);rejected_window("inverted window")
        times(begin,end)
        content,body=export("three-responses")
        check("three selected schema types",set(content)=={REPAIR,PERMIT,OWNER})
        check("one explicitly selected row per form",all(len(v)==1 for v in content.values()))
        permit_row,=content[PERMIT]
        check("new AC12 permit pins the W09 reviewed product",permit_row["node_id"]==PERMIT_NODE and
              permit_row["decision"]=="APPROVE" and permit_row["target_sha256"]==expect_target and
              permit_row["target"]["integration_build"]["manifest"]["sha256"]=="57234239ffa0822e8c16c3cba01b18f25b30d770f172bd0f3916fa1e12dab8a5")
        check("Asia/Shanghai window converts to UTC instants",
              datetime.fromisoformat(permit_row["window_start"])==begin and datetime.fromisoformat(permit_row["window_end"])==end)
        check("distinct review and repair choices",[(content[t][0]["node_id"],content[t][0]["decision"]) for t in (REPAIR,OWNER)]==
              [(REPAIR_NODE,"DEFER"),(OWNER_NODE,"RETURN")])
        check("owner response carries the four-receipt target",content[OWNER][0]["target_sha256"]==handoff["target_sha256"])
        owner.select_option("APPROVE");repair.select_option("APPROVE")
        all_positive,_=export("three-positive-choices")
        check("all three individually selected approvals round-trip",set(all_positive)=={REPAIR,PERMIT,OWNER} and
              all(len(v)==1 and v[0]["decision"]=="APPROVE" for v in all_positive.values()))
        # Keep a screenshot of all three user controls while the page retains its actual responsive layout.
        page.locator("#f4-title").scroll_into_view_if_needed()
        page.screenshot(path=str(proof_dir/f"workbench-{width}.png"),animations="disabled")
        permit.select_option("DEFER");owner.select_option("DEFER");repair.select_option("DEFER")
        deferred,_=export("three-deferrals")
        check("deferrals have no effective time window",all(r["decision"]=="DEFER" for rows in deferred.values() for r in rows)
              and deferred[PERMIT][0]["window_start"] is None and deferred[PERMIT][0]["window_end"] is None)
        owner.select_option("");repair.select_option("")
        only,_=export("one-selection")
        check("cleared rows elided from bundle",set(only)=={PERMIT} and len(only[PERMIT])==1)
        permit.select_option("")
        check("all selections cleared",bundle.is_disabled())
        bad=json.loads(json.dumps(body)); bad["forms"]=[bad["forms"][0],bad["forms"][0]]
        duplicate_reason=assert_rejected(json.dumps(bad).encode(),"Multiple")
        bad=json.loads(json.dumps(body))
        idx=next(i for i,x in enumerate(bad["forms"]) if json.loads(x)["schema"]==OWNER)
        form=json.loads(bad["forms"][idx]);form["decisions"][0]["target_sha256"]="0"*64;bad["forms"][idx]=json.dumps(form)
        pin_reason=assert_rejected(json.dumps(bad).encode(),None)
        check("no horizontal page overflow",page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
        link.click()
        page.wait_for_url(source.as_uri())
        check("local QA original opens offline",evidence["qa_disposition"] in page.locator("body").inner_text())
        check("no external requests or page errors",not network and not errors)
        return dict(width=width,checks=passed,downloads=measured,errors=errors,external_requests=network,
                    validator_rejections=[duplicate_reason,pin_reason])
    finally:
        context.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--html",type=Path,default=HTML)
    parser.add_argument("--chrome",type=Path,default=Path("C:/Program Files/Google/Chrome/Application/chrome.exe"))
    parser.add_argument("--evidence",type=Path,required=True)
    args=parser.parse_args()
    args.evidence.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(prefix="eaief-qa-downloads-") as tmp, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=str(args.chrome),headless=True)
        try:
            runs=[run_view(browser,args.html.resolve(),Path(tmp),args.evidence,width) for width in (1365,390)]
            result=dict(checked_at=datetime.now(timezone.utc).isoformat(),html_sha256=SHA(args.html.read_bytes()),
                        chrome=browser.version,screens=runs,mode="Offline temporary downloads, read-only validator")
        finally:
            browser.close()
    (args.evidence/"browser.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(result["html_sha256"],[len(r["checks"]) for r in runs])


if __name__=="__main__":
    main()
