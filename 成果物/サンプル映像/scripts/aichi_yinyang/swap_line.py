"""完成した音から、ナレーション1行だけを差し替える（2026-12-07）。

BGM・効果音・ほかの行には触らない。古い声をサンプル単位で合わせて引き、新しい声を同じ声の大きさで足す。
声の位置が変わるぶん、BGM の下げ（ダッキング）の差を audio_mix.py と同じ式で直す（差し替え範囲の中だけ）。
差し替え範囲の外は1サンプルも変えない。

使い方：
  python3 swap_line.py <完成の音.wav> <差し替え計画.json> <出力.wav>

計画（JSON）：
  {"old": {"wav": "古い声.wav", "segs": [[clip_s, clip_e, at], ...]},
   "new": {"wav": "新しい声.wav", "segs": [[clip_s, clip_e, at, tempo], ...]},
   "window": [始まり, 終わり]}
  at は「その区間の頭」を置く動画の秒。old の at はおおよそでよい（±0.05秒をサンプル単位で探し直す）。
  tempo は 1.0 で等速（atempo で音程を変えずに縮める。1.04 までなら聞いて分からない程度）。
"""
import json
import subprocess
import sys

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

SR = 48000
SRC, PLAN, OUT = sys.argv[1:4]
plan = json.load(open(PLAN))


def load(p, ch=1, tempo=1.0):
    af = ["-af", f"atempo={tempo}"] if abs(tempo - 1) > 1e-6 else []
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", p, *af, "-ac", str(ch), "-ar", str(SR), "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype=np.float32).astype(float).reshape(-1, ch)


def piece(a, cs, ce):
    p = a[int(cs * SR):int(ce * SR)].copy()
    f = min(480, len(p) // 2)
    p[:f] *= np.linspace(0, 1, f)
    p[-f:] *= np.linspace(1, 0, f)
    return p


def voiced_rms(p):
    hop = 480
    r = np.array([np.sqrt(np.mean(p[i:i + hop] ** 2)) for i in range(0, len(p) - hop, hop)])
    return np.sqrt(np.mean(r[r > r.max() * 0.1] ** 2))


def duck_of(v):
    env = np.convolve(np.abs(v), np.ones(int(SR * 0.25)) / int(SR * 0.25), mode="same")
    d = 1 - 0.55 * np.clip(env / 0.05, 0, 1)
    return np.convolve(d, np.ones(int(SR * 0.3)) / int(SR * 0.3), mode="same")


y = load(SRC, 2)
n = len(y)
lo, hi = (int(t * SR) for t in plan["window"])
mono = y.mean(1)

# ---- 古い声：区間ごとに位置をサンプル単位で探し、音量を最小二乗で合わせる ----
old = load(plan["old"]["wav"])[:, 0]
olds = []
for cs, ce, at in plan["old"]["segs"]:
    p = piece(old, cs, ce)
    base = int(at * SR)
    i = max(range(base - 2400, base + 2401), key=lambda j: np.dot(mono[j:j + len(p)], p))
    b = np.zeros(n)
    b[i:i + len(p)] = p
    olds.append((b, i, p))
A = np.column_stack([b[lo:hi] for b, _, _ in olds])
g_old = np.linalg.lstsq(A, mono[lo:hi], rcond=None)[0]
v_old = sum(g * b for g, (b, _, _) in zip(g_old, olds))
fit = np.dot(mono[lo:hi], v_old[lo:hi]) / np.sqrt(np.dot(mono[lo:hi], mono[lo:hi]) * np.dot(v_old[lo:hi], v_old[lo:hi]))
print("古い声（位置・音量）：", [(round(i / SR, 4), round(g, 4)) for g, (_, i, _) in zip(g_old, olds)], "一致", round(fit, 3),
      file=sys.stderr)

# ---- 新しい声：古い声の声の大きさに合わせる ----
g_ref = float(np.sqrt(np.mean([(g * voiced_rms(p)) ** 2 for g, (_, _, p) in zip(g_old, olds)])))
new_v = np.zeros(n)
for seg in plan["new"]["segs"]:
    cs, ce, at = seg[:3]
    tempo = seg[3] if len(seg) > 3 else 1.0
    a = load(plan["new"]["wav"], 1, tempo)[:, 0]
    p = piece(a, cs / tempo, ce / tempo)
    p *= g_ref / voiced_rms(p)
    i = int(at * SR)
    new_v[i:i + len(p)] += p

# ---- ダッキングの差：古い声で下がっていた所と新しい声で下がる所の比を、声を引いた残りに掛ける（範囲の中だけ）----
scale = 0.7 / max(np.abs(v_old).max(), 1e-9)   # audio_mix は各行を最大0.7に揃えてから包絡を取る
d_old, d_new = duck_of(v_old * scale), duck_of(new_v * scale)
ratio = np.ones(n)
ratio[lo:hi] = d_new[lo:hi] / np.maximum(d_old[lo:hi], 0.05)
out = (y - np.vstack([v_old, v_old]).T) * ratio[:, None] + np.vstack([new_v, new_v]).T

# ---- 新しい声は山が鋭く、同じ声の大きさでも最大が上がる。元の完成品の最大を超える所だけ先読みリミッターで抑える ----
# （全体を下げると、ほかの場面の音量まで変わるため）
CEIL = float(np.abs(y).max())
g = np.minimum(1.0, CEIL / np.maximum(np.abs(out).max(1), 1e-9))
la = int(SR * 0.005)
gmin = sliding_window_view(np.r_[g, np.ones(la)], la + 1).min(1)[:n]
rel = np.exp(-1 / (SR * 0.05))
sm = np.ones(n)
acc = 1.0
for k in range(lo, hi):
    acc = gmin[k] if gmin[k] < acc else acc * rel + gmin[k] * (1 - rel)
    sm[k] = acc
out *= sm[:, None]
out[:lo] = y[:lo]
out[hi:] = y[hi:]
print("最大", round(float(np.abs(out).max()), 3), "（元", round(CEIL, 3), "）", file=sys.stderr)
pcm = (np.clip(out, -1, 1) * 32767).astype(np.int16)
subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(SR), "-ac", "2", "-i", "-", OUT],
               input=pcm.tobytes(), check=True)
print("ok", OUT)
