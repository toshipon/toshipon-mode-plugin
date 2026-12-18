"""Checks of a generated page: static (no external resource, data intact, CSP) and, when a Chrome is
found, the page's own self test at desktop and phone width, in light and dark."""

from __future__ import annotations

import html
import json
import os
import re
import shutil
import subprocess
import tempfile
from html.parser import HTMLParser
from pathlib import Path

CSP = "default-src 'none'"
CHROME_CANDIDATES = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
)
SHOT_HEIGHT = 2400
VIEWPORTS = (
    ("desktop", 1280, 900, False),
    ("phone", 390, 844, False),
    ("desktop-dark", 1280, 900, True),
    ("phone-dark", 390, 844, True),
)


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.external: list[str] = []
        self.csp = False
        self.data: str | None = None
        self.style = ""
        self._in_data = False
        self._in_style = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if tag == "meta" and (values.get("http-equiv") or "").lower() == "content-security-policy":
            self.csp = CSP in (values.get("content") or "")
        for name in ("src", "srcset", "data", "poster"):
            if values.get(name):
                self.external.append(f"<{tag} {name}={values[name]}>")
        if tag == "link" and values.get("href"):
            self.external.append(f"<link href={values['href']}>")
        if tag == "style":
            self._in_style = True
        inline = values.get("style") or ""
        if re.search(r"url\(|@import", inline):
            self.external.append(f"<{tag} style=...url(...)>")
        if tag == "script" and values.get("id") == "pr-data":
            self._in_data = True
            self.data = ""

    def handle_endtag(self, tag):
        if tag == "script":
            self._in_data = False
        if tag == "style":
            self._in_style = False

    def handle_data(self, data):
        if self._in_data and self.data is not None:
            self.data += data
        if self._in_style:
            self.style += data


def static_check(page: str) -> dict:
    scan = _Scan()
    scan.feed(page)
    errors = []
    if not scan.csp:
        errors.append("the page has no Content-Security-Policy that denies by default")
    if scan.external:
        errors.append(f"the page loads resources: {scan.external[:5]}")
    if re.search(r"@import|url\((?!['\"]?data:)", scan.style):
        errors.append("the style loads a resource")
    data = None
    try:
        data = json.loads(scan.data or "")
    except ValueError as error:
        errors.append(f"the embedded data is not JSON: {error}")
    if data is not None and "</" in (scan.data or ""):
        errors.append("the embedded data holds '</', which could close the script element")
    return {"ok": not errors, "errors": errors, "data": data}


def find_chrome() -> str | None:
    configured = os.environ.get("UNDERSTAND_PR_CHROME")
    if configured:
        return configured
    for candidate in CHROME_CANDIDATES:
        if os.path.isabs(candidate) and os.path.exists(candidate):
            return candidate
        found = shutil.which(candidate)
        if found:
            return found
    return None


HARNESS = """<!DOCTYPE html><html><head><meta charset="utf-8"></head>
<body style="margin:0"><pre id="selftest"></pre>
<iframe id="page" style="border:0;width:{width}px;height:{height}px" src="{url}{hash}"></iframe>
<script>
window.addEventListener("message", function (event) {{
  if (event.data && event.data.understandPrSelftest) {{
    document.getElementById("selftest").textContent = JSON.stringify(event.data.understandPrSelftest);
  }}
}});
</script></body></html>"""


def browser_check(path: Path, chrome: str, screenshots: Path | None = None) -> dict:
    """Chrome's headless window is wider than a phone, so the page is loaded into an iframe of the
    phone's width by a harness page that is only written for the test and reports what the page's
    self test posts to it."""
    results = {}
    for name, width, height, dark in VIEWPORTS:
        with tempfile.TemporaryDirectory(prefix="understand-pr-chrome-") as profile:
            base = [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-first-run",
                f"--user-data-dir={profile}",
                f"--window-size={max(width, 500) + 40},{height}",
                "--virtual-time-budget=5000",
            ]
            if dark:
                base += ["--force-dark-mode", "--blink-settings=preferredColorScheme=0"]
            else:
                base += ["--blink-settings=preferredColorScheme=1"]
            url = path.resolve().as_uri()
            harness = Path(profile) / "harness.html"
            harness.write_text(
                HARNESS.format(width=width, height=height, url=url, hash="#selftest"),
                encoding="utf-8",
            )
            try:
                done = subprocess.run(
                    base + ["--allow-file-access-from-files", "--dump-dom", harness.as_uri()],
                    capture_output=True,
                    text=True,
                    timeout=120,
                )
                stdout, stderr = done.stdout, done.stderr
            except (OSError, subprocess.TimeoutExpired) as error:
                stdout, stderr = "", str(error)
            match = re.search(r'<pre id="selftest">(.*?)</pre>', stdout, re.DOTALL)
            if not match:
                results[name] = {
                    "ok": False,
                    "errors": ["the self test did not report"],
                    "stderr": stderr[-500:],
                }
                continue
            try:
                results[name] = json.loads(html.unescape(match.group(1)))
            except ValueError:
                results[name] = {
                    "ok": False,
                    "errors": ["the self test did not finish: the page script failed before it"],
                    "stderr": stderr[-500:],
                }
                continue
            if results[name]["info"].get("dark") != dark:
                results[name]["ok"] = False
                results[name]["errors"].append(f"color scheme is not {'dark' if dark else 'light'}")
            if results[name]["info"].get("width") != width:
                results[name]["ok"] = False
                results[name]["errors"].append(
                    f"page width {results[name]['info'].get('width')}, not {width}"
                )
            if screenshots is not None:
                screenshots.mkdir(parents=True, exist_ok=True)
                shot = screenshots / f"{name}.png"
                harness.write_text(
                    HARNESS.format(width=width, height=SHOT_HEIGHT, url=url, hash=""),
                    encoding="utf-8",
                )
                tall = [
                    a
                    if not a.startswith("--window-size=")
                    else f"--window-size={max(width, 500) + 40},{SHOT_HEIGHT}"
                    for a in base
                ]
                subprocess.run(
                    tall
                    + ["--allow-file-access-from-files", f"--screenshot={shot}", harness.as_uri()],
                    capture_output=True,
                    timeout=120,
                )
    return results
