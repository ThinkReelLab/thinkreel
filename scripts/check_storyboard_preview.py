# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel
"""Exercise the preview controls in Chromium with only local assets, without a backend."""
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ENTRY = """
import React from 'react';
import { createRoot } from 'react-dom/client';
import Preview from './src/components/StoryboardPreview.jsx';
const shots = [1,2].map(order => ({order, asset_ids:['scene'], beat:'beat '+order,
  visual:'shot '+order, duration:order === 1 ? 1 : 5, narration:'caption '+order}));
createRoot(document.getElementById('root')).render(<Preview api={{json:async()=>({url:'/frame.png'})}}
  project={{assets:[{id:'scene', reference:{file:'frame.png'}}]}} episode={{shots}} />);
"""


def main():
    with TemporaryDirectory() as temp, sync_playwright() as pw:
        bundle = Path(temp) / "preview.js"
        subprocess.run(["node_modules/.bin/esbuild", "--bundle", "--loader=jsx", f"--outfile={bundle}"],
                       input=ENTRY, cwd=ROOT / "frontend", text=True, check=True)
        chrome = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")
        browser = pw.chromium.launch(executable_path=str(chrome) if chrome.exists() else None)
        page = browser.new_page(viewport={"width": 375, "height": 720}, locale="en-US")
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        def route(r):
            if r.request.resource_type == "document":
                r.fulfill(content_type="text/html", body='<meta charset="UTF-8"><div id="root"></div><script src="/preview.js"></script>')
            elif r.request.url.endswith("/preview.js"):
                r.fulfill(content_type="application/javascript", path=bundle)
            elif r.request.url.endswith("/frame.png"):
                r.fulfill(path=ROOT / "docs/assets/storyboard.png")
            else:
                r.abort()
        page.route("**/*", route)
        page.goto("http://localhost:43218/?lang=en")
        assert not errors, errors
        page.get_by_role("button", name="Storyboard rough cut").click()
        page.get_by_role("button", name="Play", exact=True).click()
        page.wait_for_function("document.body.innerText.includes('caption 2')")
        page.get_by_role("button", name="Pause", exact=True).click()
        page.locator(".storyboard-preview .actions button").first.click()
        assert page.locator(".storyboard-preview img").get_attribute("alt") == "shot 1"
        page.get_by_role("button", name="Close", exact=True).click()
        assert not page.locator(".storyboard-preview").count() and not errors, errors
        browser.close()
    print("PASS: open, play, timed transition, caption, pause, previous shot and close")


if __name__ == "__main__":
    main()
