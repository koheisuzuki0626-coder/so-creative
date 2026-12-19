"""名乗り・章題の背景（ui.html の ?s=bg）を 30fps で書き出して mp4 にする。
   venv/bin/python render_bg.py <出力.mp4> [秒]"""
import sys, os, subprocess, tempfile
from playwright.sync_api import sync_playwright
OUT = sys.argv[1]; SEC = float(sys.argv[2]) if len(sys.argv) > 2 else 6; HERE = os.path.dirname(os.path.abspath(__file__))
d = tempfile.mkdtemp()
with sync_playwright() as p:
    b = p.chromium.launch(); pg = b.new_page(viewport={"width": 1920, "height": 1080})
    pg.goto(f"file://{HERE}/ui.html?s=bg"); pg.wait_for_timeout(100)
    for i in range(int(SEC * 30)):
        pg.evaluate(f"seek({i/30})"); pg.screenshot(path=f"{d}/{i:03d}.png")
    b.close()
subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-framerate", "30", "-i", f"{d}/%03d.png", "-c:v", "libx264", "-crf", "14", "-pix_fmt", "yuv420p", OUT], check=True)
print(OUT)
