"""ナレーションの字幕を焼き込む（2026-12-06）。

文は台本（na.json）のまま。時間は推測しない：
- 各行の始まり＝audio_mix.py と同じ START[カット] + 0.35 秒
- 1行を2〜3枚に分ける時は、その行の声の切れ目（無音）で区切る

置き場所は画面の下・中央。年号のテロップ（左下・下から86px）とは縦に重ならない高さにする。

使い方：
  python3 subtitles.py <完成動画.mp4> <na.json と Cxx.wav のあるフォルダ> <timeline.json> <出力.mp4>
"""
import json
import re
import subprocess
import sys
import pathlib
from playwright.sync_api import sync_playwright

SRC, NA_DIR, TL, OUT = map(pathlib.Path, sys.argv[1:5])
WORK = OUT.parent / "sub_png"
WORK.mkdir(parents=True, exist_ok=True)

tl = json.load(open(TL))
START, acc = {}, 0.0
for k, d in tl:
    START[k] = acc
    acc += d
na = json.load(open(NA_DIR / "na.json"))


def dur(p):
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(p)],
                                capture_output=True, text=True).stdout)


def gaps(p):
    """声の切れ目（-40dB 以下が 0.12 秒以上）の (始まり, 終わり)。先頭・末尾の無音は除く"""
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-af", "silencedetect=noise=-40dB:d=0.12",
                        "-f", "null", "-"], capture_output=True, text=True).stderr
    s = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r)]
    e = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", r)]
    return [(a, b) for a, b in zip(s, e) if a > 0.05]


def _split(sent):
    if len(sent) <= 22 or "、" not in sent:
        return [sent]
    parts = sent.split("、")
    best = min(range(1, len(parts)), key=lambda m: max(len("、".join(parts[:m])), len("、".join(parts[m:]))))
    return _split("、".join(parts[:best])) + _split("、".join(parts[best:]))


def chunks(text):
    """文（。）で分け、22字を超える文は読点のうち長さが釣り合う所で割る。字幕では句読点を落とし、読点は空白にする"""
    out = []
    for sent in [x for x in text.split("。") if x]:
        out += _split(sent)
    return [c.replace("、", "　") for c in out]


cues = []  # (開始, 終わり, 文)
for k, text in na.items():
    wav = NA_DIR / f"{k}.wav"
    d = dur(wav)
    t0 = START[k] + 0.35
    cs = chunks(text)
    n = len(cs)
    g = gaps(wav)
    # 区切り＝字数から見込んだ位置に一番近い声の切れ目（同じ切れ目は2度使わない）。
    # 長い無音から選ぶと「1610年、」の後の間を拾い、0.3秒しか出ない字幕ができた
    tot = sum(len(c) for c in cs)
    bounds, s_, used = [0.0], 0, set()
    for c in cs[:-1]:
        s_ += len(c)
        exp = d * s_ / tot
        cand = [(abs((a + b) / 2 - exp), idx) for idx, (a, b) in enumerate(g) if idx not in used and (a + b) / 2 > bounds[-1] + 0.6]
        if cand and min(cand)[0] < 0.8:
            idx = min(cand)[1]; used.add(idx); bounds.append((g[idx][0] + g[idx][1]) / 2)
        else:
            bounds.append(exp)
    bounds.append(d)
    for i, c in enumerate(cs):
        a = t0 + bounds[i]
        b = t0 + bounds[i + 1] + (0.35 if i == n - 1 else 0.0)  # 最後の1枚は声が終わってから少し残す
        cues.append((round(a, 2), round(b, 2), c))
print("切れ目", k, [round(x, 2) for x in bounds], cs, file=sys.stderr)

# 次の字幕に食い込まない
for i in range(len(cues) - 1):
    if cues[i][1] > cues[i + 1][0] - 0.05:
        cues[i] = (cues[i][0], round(cues[i + 1][0] - 0.05, 2), cues[i][2])

CSS = """html,body{margin:0;width:1920px;height:1080px;background:transparent}
.s{position:absolute;left:0;right:0;bottom:30px;text-align:center}
.t{display:inline-block;font-family:'Hiragino Mincho ProN',serif;font-weight:600;font-size:42px;color:#fff;
 letter-spacing:3px;line-height:1.35;white-space:nowrap;
 -webkit-text-stroke:7px rgba(20,16,12,.92);paint-order:stroke fill;
 text-shadow:0 2px 10px rgba(0,0,0,.45)}"""
with sync_playwright() as p:
    br = p.chromium.launch()
    pg = br.new_page(viewport={"width": 1920, "height": 1080})
    for i, (_, _, c) in enumerate(cues):
        pg.set_content(f"<html><head><meta charset='utf-8'><style>{CSS}</style></head>"
                       f"<body><div class='s'><span class='t'>{c}</span></div></body></html>")
        pg.wait_for_timeout(80)
        pg.screenshot(path=str(WORK / f"s{i:02d}.png"), omit_background=True)
    br.close()

# 字幕の層を1本にする：空の絵と字幕の絵を、concat の尺つきで並べる（入力を1つにまとめる）
pg_blank = WORK / "blank.png"
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black@0.0:s=1920x1080,format=rgba",
                "-frames:v", "1", str(pg_blank)], check=True)
total = dur(SRC)
lst, t = [], 0.0
for i, (a, b, _) in enumerate(cues):
    if a > t:
        lst.append((pg_blank, a - t))
    lst.append((WORK / f"s{i:02d}.png", b - a))
    t = b
lst.append((pg_blank, max(total - t, 0.1)))
cl = WORK / "list.txt"
with open(cl, "w") as f:
    for pth, d in lst:
        f.write(f"file '{pth}'\nduration {d:.3f}\n")
    f.write(f"file '{pg_blank}'\n")
subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(SRC), "-f", "concat", "-safe", "0", "-i", str(cl),
                "-filter_complex", "[1:v]fps=24,format=rgba[s];[0:v][s]overlay=0:0:shortest=0:eof_action=pass[v]",
                "-map", "[v]", "-map", "0:a", "-c:a", "copy", "-c:v", "libx264", "-preset", "slow", "-crf", "22",
                "-pix_fmt", "yuv420p", "-r", "24", "-t", f"{total:.3f}", "-movflags", "+faststart", str(OUT)], check=True)
json.dump(cues, open(OUT.with_suffix(".cues.json"), "w"), ensure_ascii=False, indent=1)
for a, b, c in cues:
    print(f"{a:7.2f}–{b:7.2f}  {c}")
