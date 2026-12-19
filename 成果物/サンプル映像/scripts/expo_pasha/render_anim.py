"""ui.html の動き（?anim=1 と window.seek）を 30fps の連番PNGに書き出す。
   UI画面：カットの尺ぶん全コマ（不透明）→ <出力>/ui_<id>/%03d.png
   テロップ・名乗り・章題：出の動きの 1.4 秒ぶんだけ（透過）。組み立てで最後のコマを伸ばす。
   venv/bin/python render_anim.py <出力先>"""
import json, sys, os, urllib.parse
from playwright.sync_api import sync_playwright
OUT = sys.argv[1]; HERE = os.path.dirname(os.path.abspath(__file__)); FPS = 30
tl = json.load(open(f"{HERE}/timeline.json"))["cuts"]
jobs = []
for c in tl:
    if c["kind"] == "ui": jobs.append((f"ui_{c['id']}", {"s": c["id"]}, False, round(c["d"] * FPS)))
    if c.get("t"):
        q = {"s": "telop", "t": c["t"]}
        if c.get("ch"): q["ch"] = c["ch"]
        jobs.append((f"telop_{c['id']}", q, True, 42))
    if c["kind"] == "chapter" or c.get("chapter"):
        jobs.append((f"chap_{c['id']}", {"s": "chapter", "t": c.get("text") or c["chapter"]}, True, 42))
for k in ["title1", "title3"]: jobs.append((k, {"s": k}, True, 42))
only = set(sys.argv[2:])
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1920, "height": 1080}, device_scale_factor=1)
    for name, q, clear, n in jobs:
        if only and name not in only: continue
        d = f"{OUT}/{name}"; os.makedirs(d, exist_ok=True)
        pg.goto(f"file://{HERE}/ui.html?" + urllib.parse.urlencode({**q, "anim": 1})); pg.evaluate("document.fonts.ready"); pg.wait_for_timeout(120)
        for i in range(n):
            pg.evaluate(f"seek({i / FPS})")
            pg.screenshot(path=f"{d}/{i:03d}.png", omit_background=clear)
        print(name, n, flush=True)
    b.close()
