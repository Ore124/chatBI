"""Playwright smoke test for our dedicated loopback demo only, from the workspace root."""

import json
from pathlib import Path

from demo import ACCOUNT, URL, USER
from playwright.sync_api import sync_playwright


def check(pw):
    out = Path("output/playwright")
    out.mkdir(parents=True, exist_ok=True)
    user = json.loads(USER.read_text(encoding="utf8"))
    browser = pw.chromium.launch(channel="msedge", headless=True)
    page = browser.new_page(
        viewport={"width": 1420, "height": 1050},
        locale="zh-CN",
        timezone_id="Asia/Shanghai",
    )
    page.set_default_timeout(20000)
    errors = []
    page.on("pageerror", lambda err: errors.append(str(err)[:100]))
    auth = page.request.post(URL + "/api/v1/auths/signin", data=user)
    assert auth.ok, auth.status
    page.goto(URL + "/health")
    page.evaluate("(token)=>localStorage.setItem('token',token)", auth.json()["token"])
    page.goto(URL)
    box = page.locator("#chat-input")
    box.wait_for()
    page.wait_for_timeout(1000)
    page.keyboard.press("Escape")
    box.fill("Demo-2 昨天每小时产量趋势")
    box.press("Enter")
    frame = page.frame_locator('iframe[src*="/chatbi/artifacts/"]').last
    frame.locator(".js-plotly-plot .scatterlayer .point").first.wait_for()
    frame.locator("#bar").click()
    frame.locator(".barlayer .point").first.wait_for()
    frame.locator("#start").select_option("4")
    assert frame.locator("#start").input_value() == "4"
    frame.locator("#reset").click()
    frame.locator("#line").click()
    frame.locator(".scatterlayer .point").first.wait_for()
    assert frame.locator("tr.gap").count() == 5
    assert frame.locator("#plot").evaluate(
        "node=>node.layout.shapes[0].x0.endsWith('09:00:00.000')"
    )
    assert frame.locator("#plot").evaluate("node=>node.data[0].y[9]===null")
    page.reload()
    frame.locator(".scatterlayer .point").first.wait_for()
    page.wait_for_timeout(1000)
    page.keyboard.press("Escape")
    frame.locator("h1").scroll_into_view_if_needed()
    page.wait_for_timeout(800)
    page.screenshot(path=str(out / "verified.png"))
    print("图表内嵌、切换、时间过滤、缺测、重开均正常")
    box.fill("DMC-001 昨天导出Excel")
    box.press("Enter")
    download = (
        page.locator('a[href*="/chatbi/artifacts/"]').filter(has_text="Excel").last
    )
    try:
        download.wait_for(timeout=10000)
    except Exception:
        print(page.locator("body").inner_text()[:650])
        raise
    r = page.request.get(download.get_attribute("href"))
    assert r.ok and r.body()[:2] == b"PK"
    other = browser.new_context()
    admin = json.loads(ACCOUNT.read_text(encoding="utf8"))
    assert other.request.post(URL + "/api/v1/auths/signin", data=admin).ok
    assert other.request.get(download.get_attribute("href")).status == 404
    print("其他登录用户无法下载本会话文件")
    other.close()
    assert not errors, errors
    print("登录后文件下载正常")
    box.fill("Demo-1 过去30天产量 GIF")
    box.press("Enter")
    stop = page.locator('button[aria-label="停止"]').last
    stop.wait_for()
    page.wait_for_timeout(550)
    stop.click()
    stop.wait_for(state="hidden")
    print("可以手动中断流式输出")
    browser.close()


if __name__ == "__main__":
    with sync_playwright() as pw:
        check(pw)
