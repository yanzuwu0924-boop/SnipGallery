"""Developer test only: requires Playwright and a Chromium installation."""
import json
import os
import sys
import tempfile
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from test_gallery import png, Catalog, NetworkInfo, GalleryServer
from uploads import UploadStore


def main():
    results = []
    def record(name, **kwargs):
        results.append({"name": name, "passed": True, **kwargs})
        print("PASS", name, kwargs, flush=True)
    out = Path(os.environ.get("BROWSER_TEST_OUTPUT", ".browser-qa"))
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp) / "screenshots"; folder.mkdir()
        cat = Catalog(folder)
        uploads = UploadStore(folder, catalog=cat)
        server = GalleryServer(("127.0.0.1", 0), cat, NetworkInfo(), uploads)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cat.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(executable_path=os.environ.get("CHROMIUM_PATH", "/usr/bin/chromium"),
                                            headless=True, args=["--no-sandbox", "--disable-dev-shm-usage"])
                context = browser.new_context(base_url=f"http://127.0.0.1:{server.server_port}",
                                              viewport={"width": 1366, "height": 1024}, has_touch=True,
                                              user_agent="Mozilla/5.0 (iPad; CPU OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Version/18.0 Mobile/15E148 Safari/604.1")
                page = context.new_page(); errors = []
                # Avoid string evaluation by Playwright's in-page polling helper
                # under the gallery's strict script-src policy.
                def wait_until(predicate, arg=None, timeout=10000):
                    deadline = time.monotonic() + timeout / 1000
                    while not page.evaluate(predicate, arg):
                        if time.monotonic() > deadline:
                            raise AssertionError("Timed out: " + predicate)
                        page.wait_for_timeout(50)
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{server.server_port}")
                page.wait_for_selector("#connection.online")
                assert page.locator("#empty").is_visible()
                record("empty state and SSE connection")
                partial = folder / "测试截图.png"
                partial.write_bytes(png(width=400, height=260)[:-12])
                page.wait_for_timeout(1400)
                assert page.locator(".tile").count() == 0
                record("partial PNG remains invisible")
                start = time.monotonic(); partial.write_bytes(png(width=400, height=260))
                page.wait_for_selector(".tile img")
                delay = time.monotonic() - start
                assert delay < 2
                wait_until("document.querySelector('.tile img').naturalWidth === 400")
                record("completed PNG automatically displayed", seconds=round(delay, 3))
                latencies = []
                for i in range(6):
                    start = time.monotonic()
                    width, height = {4: (155, 710), 5: (1700, 300)}.get(i, (420, 280))
                    (folder / f"fixture-{i}.png").write_bytes(png(bytes((i*30, 100, 120)), width=width, height=height))
                    wait_until("n => document.querySelectorAll('.tile').length === n", arg=i+2)
                    latencies.append(round(time.monotonic()-start, 3))
                record("six consecutive screenshots delivered", latencies_seconds=latencies)
                latest = next(iter(cat.entries))
                assert page.locator(".tile").first.get_attribute("data-id") == latest
                assert "fixture-" not in page.locator("body").inner_text()
                assert page.locator(".tile img").first.get_attribute("draggable") == "true"
                record("newest first, no filenames, native draggable images")
                first = page.locator(".tile img").first
                wait_until("document.querySelector('.tile img').naturalWidth === 1700")
                assert first.get_attribute("src") == "/image/" + latest
                assert page.request.get(first.evaluate("img => img.currentSrc")).body() == cat.entries[latest].path.read_bytes()
                first.click()
                assert page.locator("dialog").count() == 0
                record("original bytes, no preview dialog")
                page.evaluate("""document.addEventListener('dragstart', e => {
                    window.dragSource = [e.target.currentSrc, e.target.naturalWidth, e.target.naturalHeight];
                }, {once: true})""")
                box = first.bounding_box()
                x, y = box["x"] + box["width"]/2, box["y"] + box["height"]/2
                page.mouse.move(x, y)
                page.mouse.down()
                page.mouse.move(x+40, y+50, steps=10)
                page.keyboard.press("Escape")
                page.mouse.up()
                assert page.evaluate("window.dragSource") == [first.evaluate("img => img.currentSrc"), 1700, 300]
                record("native drag starts on the original image")
                page.locator("#size").fill("280")
                assert page.evaluate("getComputedStyle(document.documentElement).getPropertyValue('--tile').trim()") == "280px"
                broken = []
                def interrupt(route):
                    broken.append(route.request.url)
                    route.fulfill(status=503, body="busy")
                page.route("**/image/" + latest, interrupt, times=1)
                page.reload()
                wait_until("document.querySelector('.tile img')?.naturalWidth === 1700")
                assert len(broken) == 1 and not first.locator("..").evaluate("el => el.classList.contains('failed')")
                record("failed image recovers without clicking or refreshing")
                assert page.locator("#size").input_value() == "280"
                record("layout width persists")
                for width, height, label in [(1366,1024,"landscape"),(768,1024,"portrait"),(507,1024,"split"),(320,420,"narrow")]:
                    page.set_viewport_size({"width":width,"height":height})
                    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
                    assert page.locator("#size").is_visible() == (width > 600)
                    assert first.evaluate("img => img.naturalWidth === 1700 && img.naturalHeight === 300 && !img.closest('a')")
                    assert page.evaluate("""[...document.querySelectorAll('.tile img')].every(img =>
                        getComputedStyle(img).objectFit === 'contain' && img.clientWidth <= innerWidth &&
                        img.clientHeight <= innerHeight)""")
                    if width <= 600:
                        assert first.bounding_box()["width"] >= width - 32
                    page.screenshot(path=str(out / (label + ".png")), full_page=True)
                record("four responsive widths without horizontal overflow")
                last = page.locator(".tile img").last
                last.evaluate("img => img.scrollIntoView()")
                wait_until("document.querySelector('.tile:last-child img').naturalWidth === 400")
                page.evaluate("window.scrollTo(0,0)")
                record("scrolling loads offscreen originals")
                context.set_offline(True)
                (folder / "offline.png").write_bytes(png(b"\x55\xaa\x55",width=400,height=280))
                page.wait_for_timeout(1800)
                context.set_offline(False)
                wait_until("document.querySelectorAll('.tile').length === 8", timeout=12000)
                record("offline/online reconnect without page reload")
                partial.unlink()
                wait_until("document.querySelectorAll('.tile').length === 7")
                record("deleted screenshot removed automatically")
                # Folder swap exercises the new catalog identity through an existing SSE stream.
                replacement_folder = folder / "replacement"; replacement_folder.mkdir()
                replacement = Catalog(replacement_folder); replacement.start()
                new_uploads = UploadStore(replacement_folder, catalog=replacement)
                server.replace_target(replacement, new_uploads)
                cat.close(); cat = replacement; uploads = new_uploads
                wait_until("document.querySelectorAll('.tile').length === 0")
                assert page.locator("#empty").is_visible()
                record("folder change replaces gallery without reload")
                fixtures = Path(__file__).parent / "fixtures"
                names = ["rgb.png", "baseline.jpg", "lossless.webp"]
                page.locator("#photo-input").set_input_files([str(fixtures / name) for name in names])
                wait_until("document.querySelector('#upload-status').textContent.includes('已上传 3 / 3')")
                wait_until("document.querySelectorAll('.tile').length === 3")
                for entry in uploads.catalog.entries.values():
                    response = page.request.get(entry.public()["url"])
                    assert response.status == 200 and response.body() == entry.path.read_bytes()
                assert sorted(p.read_bytes() for p in uploads.root.iterdir()) == sorted((fixtures / n).read_bytes() for n in names)
                record("three photos uploaded sequentially, auto-rendered and served byte-for-byte")
                page.locator("#photo-input").set_input_files({"name":"unsupported.heic", "mimeType":"image/heic", "buffer":b"unsupported"})
                wait_until("document.querySelector('#upload-status').textContent.includes('已上传 0 / 1')")
                assert "HEIC" in page.locator("#upload-errors").inner_text()
                assert not page.locator("#upload").is_disabled()
                page.locator("#photo-input").set_input_files(str(fixtures / "rgb.png"))
                wait_until("document.querySelectorAll('.tile').length === 4")
                record("unsupported upload gives error, next selection recovers and same photo can be reselected")
                assert not errors, errors
                record("no uncaught browser JavaScript errors")
                browser.close()
        finally:
            server.close(); cat.close(); uploads.close()
    (out / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__": main()
