"""絵コンテ：各カットの静止画（生成の開始画像／UI／光の背景）にテロップ・名乗り・右上の製品名を重ね、5列に並べる。
   venv/bin/python ekonte.py <作業場所(~/expo_pasha)> <出力.png>"""
import json, sys, os
from PIL import Image, ImageDraw, ImageFont
W, OUT = os.path.expanduser(sys.argv[1]), sys.argv[2]
HERE = os.path.dirname(os.path.abspath(__file__))
cuts = json.load(open(f"{HERE}/timeline.json"))["cuts"]
F = lambda n: ImageFont.truetype("/System/Library/Fonts/ヒラギノ角ゴシック W6.ttc", n)
TW, TH, COLS = 576, 324, 5
KIND = {"gen": "生成", "ui": "プログラムで描く", "title": "光の背景＋名乗り", "chapter": "光の背景＋章題"}
title_on = {"T1", "T2", "T3"}
cells, t = [], 0.0
for c in cuts:
    k = c["kind"]; src = c.get("src", c["id"])
    if k == "gen": base = Image.open(f"{W}/gen/{src}.png")
    elif k == "ui": base = Image.open(f"{W}/ui/ui_{c['id']}.png")
    else: base = Image.open(f"{W}/gen/BG.png")
    fr = base.convert("RGBA").resize((1920, 1080), Image.LANCZOS)
    if k == "title": fr.alpha_composite(Image.open(f"{W}/ui/{c['layer']}.png").convert("RGBA"))
    if k == "chapter" or c.get("chapter"): fr.alpha_composite(Image.open(f"{W}/ui/chap_{c['id']}.png").convert("RGBA"))
    if c.get("t"): fr.alpha_composite(Image.open(f"{W}/ui/telop_{c['id']}.png").convert("RGBA"))
    if t >= 15 and c["id"] not in title_on: fr.alpha_composite(Image.open(f"{W}/ui/corner.png").convert("RGBA"))
    cells.append((fr.convert("RGB").resize((TW, TH), Image.LANCZOS), f"{len(cells)+1:02d}  {t:.1f}–{t+c['d']:.1f}秒（{c['d']}秒）", KIND[k]))
    t += c["d"]
rows = (len(cells) + COLS - 1) // COLS
LH, PAD = 64, 20
sheet = Image.new("RGB", (COLS*(TW+PAD)+PAD, 110 + rows*(TH+LH+PAD)), "#F6F3EE")
d = ImageDraw.Draw(sheet)
d.text((PAD, 28), "展示会ブース用ループ「パシャ経費」（架空）絵コンテ　60秒・無音・24カット　※生成カットは開始画像", fill="#1F2A2E", font=F(34))
for i, (im, cap, kind) in enumerate(cells):
    x = PAD + (i % COLS)*(TW+PAD); y = 110 + (i // COLS)*(TH+LH+PAD)
    sheet.paste(im, (x, y))
    d.text((x, y+TH+8), cap, fill="#1F2A2E", font=F(22))
    d.text((x, y+TH+36), kind, fill="#0B9C8F" if kind == "生成" else "#66737A", font=F(20))
sheet.save(OUT); print(OUT, sheet.size)
