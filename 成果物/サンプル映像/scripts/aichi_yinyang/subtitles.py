"""ナレーションの字幕を焼き込む（2026-12-06）。

文は台本（na.json）のまま。時間は推測しない：
- 各行の始まり＝audio_mix.py と同じ START[カット] + 0.35 秒
- 1行を2〜3枚に分ける時は、その行の声の切れ目（無音）で区切る
- 録り直した行・編集で間を詰めた行は、配置の計画（5番目の引数）に実際の置き方を書く（12-07）。
  計画にある行は、声が出た所から字幕を出す。切れ目で区切れない所（「尾張の真ん中に、名古屋城」のように
  間が無い所）は、計画の splits に動画の秒で書く。秒は、区切った前後の声を whisper にかけて文と合うことを確かめて決める

置き場所は画面の下・中央。年号のテロップ（左下・下から86px）とは縦に重ならない高さにする。

使い方：
  python3 subtitles.py <完成動画.mp4> <na.json と Cxx.wav のあるフォルダ> <timeline.json> <出力.mp4> [配置の計画.json]

配置の計画：{"C17": {"wav": "声.wav", "segs": [[clip_s, clip_e, at, tempo], ...], "splits": [秒, ...]}, ...}
  segs の at はその区間の頭を置く動画の秒（swap_line.py と同じ書き方）。segs が無い行は START+0.35 に置く
"""
import json
import re
import subprocess
import sys
import pathlib
from playwright.sync_api import sync_playwright

SRC, NA_DIR, TL, OUT = map(pathlib.Path, sys.argv[1:5])
PLAN = json.load(open(sys.argv[5])) if len(sys.argv) > 5 else {}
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
    d = dur(p)
    return [(a, b) for a, b in zip(s, e) if a > 0.05 and b < d - 0.05]


def placed(k):
    """計画どおりに置いた声を1本の wav にして (wav, 動画上の先頭の秒) を返す"""
    import numpy as np
    sr = 48000
    spec = PLAN[k]
    segs = spec.get("segs") or [[0, 999, START[k] + 0.35]]
    t0 = min(s[2] for s in segs)
    out = np.zeros(0, np.int32)
    for s in segs:
        cs, ce, at = s[:3]
        tempo = s[3] if len(s) > 3 else 1.0
        af = ["-af", f"atempo={tempo}"] if abs(tempo - 1) > 1e-6 else []
        raw = subprocess.run(["ffmpeg", "-v", "error", "-i", str(spec.get("wav", NA_DIR / f"{k}.wav")), *af, "-ac", "1",
                              "-ar", str(sr), "-f", "s16le", "-"], capture_output=True, check=True).stdout
        a = np.frombuffer(raw, dtype=np.int16).astype(np.int32)
        p = a[int(cs / tempo * sr):int(ce / tempo * sr)]
        i = int(round((at - t0) * sr))
        if len(out) < i + len(p):
            out = np.r_[out, np.zeros(i + len(p) - len(out), np.int32)]
        out[i:i + len(p)] += p
    wav = WORK / f"placed_{k}.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(sr), "-ac", "1", "-i", "-", str(wav)],
                   input=np.clip(out, -32768, 32767).astype(np.int16).tobytes(), check=True)
    return wav, t0


def _sil(p):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(p), "-af", "silencedetect=noise=-40dB:d=0.05",
                        "-f", "null", "-"], capture_output=True, text=True).stderr
    return ([float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r)],
            [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", r)])


def lead(p):
    """先頭の無音の長さ（声が出るまで）"""
    s, e = _sil(p)
    return e[0] if s and s[0] <= 0.05 and e else 0.0


def tail_end(p):
    """末尾の無音を除いた、声の終わり"""
    s, e = _sil(p)
    return s[-1] if s and len(s) > len(e) else dur(p)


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
    cs = chunks(text)
    n = len(cs)
    if k in PLAN:
        wav, t0 = placed(k)
        v0, d = lead(wav), tail_end(wav)
        if "splits" in PLAN[k]:
            bounds = [v0] + [x - t0 for x in PLAN[k]["splits"]] + [d]
            assert len(bounds) == n + 1, f"{k}: splits の数が字幕の枚数と合わない"
            for i, c in enumerate(cs):
                cues.append((round(t0 + bounds[i], 2), round(t0 + bounds[i + 1] + (0.35 if i == n - 1 else 0.0), 2), c))
            print("切れ目", k, [round(x, 2) for x in bounds], cs, "（計画の splits）", file=sys.stderr)
            continue
    else:
        wav = NA_DIR / f"{k}.wav"
        d = dur(wav)
        t0 = START[k] + 0.35
        v0 = 0.0
    g = gaps(wav)
    # 区切り＝字数から見込んだ位置に一番近い声の切れ目（同じ切れ目は2度使わない）。
    # 長い無音から選ぶと「1610年、」の後の間を拾い、0.3秒しか出ない字幕ができた
    tot = sum(len(c) for c in cs)
    bounds, s_, used = [v0], 0, set()
    for c in cs[:-1]:
        s_ += len(c)
        exp = v0 + (d - v0) * s_ / tot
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
