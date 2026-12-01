"""Read the composed U05 impact operation back from Chromium's accessible result region."""
import json
import sys
from playwright.sync_api import expect,sync_playwright

data=json.load(sys.stdin)
with sync_playwright() as driver:
    browser=driver.chromium.launch(executable_path="C:/Program Files/Google/Chrome/Application/chrome.exe",headless=True)
    page=browser.new_page(locale="en-US")
    page.goto("http://127.0.0.1:"+sys.argv[1]+"/workspace/U05#ticket="+data["ticket"])
    page.locator('button[data-id="'+data["key"]+'"]').press("Enter")
    page.select_option("#operation","impact")
    with page.expect_response(lambda r:r.url.endswith("/api/views/U05") and r.request.method=="POST") as observation:
        page.locator("#apply").press("Enter")
    response=observation.value
    assert response.status==200
    expect(page.locator("#action-result")).to_contain_text("pending_human_decision")
    result=response.json()["result"]["summary"]
    assert data["key"] in page.locator("#action-result").inner_text()
    browser.close()
    sys.stdout.buffer.write(json.dumps(result,ensure_ascii=False).encode("utf8"))
