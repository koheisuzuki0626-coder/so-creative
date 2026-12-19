"""ui.html と timeline.json から、画面UI（不透明）・テロップ・名乗り・右上の製品名（透過）を PNG にする。
   venv/bin/python render.py <出力先>"""
import json, sys, urllib.parse, os
from playwright.sync_api import sync_playwright
OUT = sys.argv[1]; HERE = os.path.dirname(os.path.abspath(__file__))
tl = json.load(open(f"{HERE}/timeline.json"))["cuts"]
jobs = []
for c in tl:
    if c["kind"] == "ui": jobs.append((f"ui_{c['id']}", {"s": c["id"]}, False))
    if c.get("t"):
        q = {"s": "telop", "t": c["t"]}
        if c.get("ch"): q["ch"] = c["ch"]
        jobs.append((f"telop_{c['id']}", q, True))
for k in ["corner", "title1", "title3"]: jobs.append((k, {"s": k}, True))
for c in tl:
    if c["kind"] == "chapter" or c.get("chapter"):
        jobs.append((f"chap_{c['id']}", {"s": "chapter", "t": c.get("text") or c["chapter"]}, True))
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
    for name, q, clear in jobs:
        pg.goto(f"file://{HERE}/ui.html?" + urllib.parse.urlencode(q)); pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(150)
        pg.screenshot(path=f"{OUT}/{name}.png", omit_background=clear)
    b.close()
print(len(jobs), "枚")
