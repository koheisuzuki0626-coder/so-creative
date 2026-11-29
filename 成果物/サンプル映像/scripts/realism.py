# -*- coding: utf-8 -*-
"""生成した映像を「実写寄せ」に仕上げる（2026-11-29）。

AI の映像が AI っぽく見える理由の多くは、生成の後で消せる：
  - デジタルのツルッとした質感   → 粒子（明るさだけ・毎コマ変わる）と、ほんの少しのにじみ
  - 暗部が真っ黒・白が飛ぶ         → 黒を少し持ち上げ、白を少し抑える（フィルムの階調）
  - 色が鮮やかすぎる               → 彩度を少し下げる
  - 画面の隅まで均一に明るい       → 周辺をわずかに落とす
  - レンズの癖が無い               → 赤と青をわずかにずらす（色収差）
  - カメラが滑らかすぎる           → 手持ちのような小さな揺れ（--shake を付けたときだけ）
  - カットごとに色がばらばら       → 全カットに同じ設定をかける。LUT（.cube）があれば最後に当てる

⚠️ 生成の段階で崩れたもの（手・顔・文字の溶け）は直せない。それは開始画像と尺の短さで避ける
   （成果物/制作の進め方.md の「動画生成」）。
⚠️ 音は触らない（そのまま通す）。実写らしさには環境音が効くので、音は別に作る（scripts/se.py）。

使い方:
  python3 realism.py 入力.mp4 出力.mp4                 # 既定は light。すべての動画にこれをかける（2026-11-29 本人の決定）
  python3 realism.py 入力.mp4 出力.mp4 --strength medium # 中くらい（本人と決めたときだけ）
  python3 realism.py 入力.mp4 出力.mp4 --strength strong # 強め（MV・回想など、フィルムっぽさを出したいとき）
  python3 realism.py 入力.mp4 出力.mp4 --shake           # 手持ちの揺れを足す（三脚に見せたいカットには付けない）
  python3 realism.py 入力.mp4 出力.mp4 --lut grade.cube  # 最後に LUT を当てる
  python3 realism.py 入力.mp4 比較.jpg --compare 2.0     # 2.0秒のコマを、加工前と後で左右に並べた画像にする

全カットに同じ --strength・--lut をかけること（カットごとに変えると、そこで質感が切り替わって見える）。
light は粒子と階調を整えるだけで色合いはほぼ変えないので、会社紹介・採用・広告・MV のどれにもかけられる。
"""
import argparse
import subprocess
import sys

STRENGTH = {
    #          粒子  にじみ   彩度   黒の持ち上げ 白の抑え 周辺減光  色収差(px)
    "light":  dict(grain=5,  soft=-0.15, sat=0.94, lift=0.02, roll=0.98, vig="PI/10", ca=0),
    "medium": dict(grain=8,  soft=-0.25, sat=0.90, lift=0.03, roll=0.97, vig="PI/8", ca=1),
    "strong": dict(grain=12, soft=-0.35, sat=0.85, lift=0.05, roll=0.95, vig="PI/6", ca=1),
}


def build_filter(strength, shake=False, lut=None, fps=24):
    p = STRENGTH[strength]
    f = []
    if shake:
        # 3% 拡大してから、ゆっくりした正弦波2本の和で切り出し位置を動かす（周期の違う揺れで規則的に見せない）
        f.append("scale=iw*1.03:ih*1.03")
        f.append("crop=iw/1.03:ih/1.03:"
                 "x='(iw-ow)/2+3*sin(t*1.7)+1.5*sin(t*4.3)':"
                 "y='(ih-oh)/2+2*sin(t*1.3+1)+1*sin(t*3.7)'")
    if fps:
        f.append(f"fps={fps}")   # 0 のときは元のコマ数のまま
    # デジタルの輪郭の立ちすぎを、ほんの少し丸める（負の unsharp）
    f.append(f"unsharp=5:5:{p['soft']}:5:5:0")
    # フィルムの階調：黒を少し持ち上げ、白を少し抑える
    f.append(f"curves=all='0/{p['lift']} 0.5/0.5 1/{p['roll']}'")
    f.append(f"eq=saturation={p['sat']}")
    if p["ca"]:
        f.append(f"rgbashift=rh={p['ca']}:bh=-{p['ca']}")
    f.append(f"vignette={p['vig']}")
    if lut:
        f.append(f"lut3d='{lut}'")
    # 粒子は最後に。明るさ（c0）だけ・毎コマ変わる（t）・一様でない（u）
    f.append(f"noise=c0s={p['grain']}:c0f=t+u")
    f.append("format=yuv420p")
    return ",".join(f)


def main():
    ap = argparse.ArgumentParser(description="生成した映像を実写寄せに仕上げる")
    ap.add_argument("src")
    ap.add_argument("out")
    ap.add_argument("--strength", choices=list(STRENGTH), default="light")
    ap.add_argument("--shake", action="store_true", help="手持ちの小さな揺れを足す")
    ap.add_argument("--lut", help="最後に当てる LUT（.cube）")
    ap.add_argument("--fps", type=int, default=24, help="0 で元のコマ数のまま（サイトの既存サンプルの作り直しなど）")
    ap.add_argument("--compare", type=float, metavar="秒",
                    help="その秒のコマを、加工前（左）と後（右）で並べた画像を書き出す")
    a = ap.parse_args()

    vf = build_filter(a.strength, a.shake, a.lut, a.fps)
    if a.compare is not None:
        fc = (f"[0:v]split[o][e];[e]{vf}[p];"
              f"[o]format=yuv420p,scale=960:-2[l];[p]scale=960:-2[r];[l][r]hstack")
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-ss", str(a.compare), "-i", a.src,
               "-filter_complex", fc, "-frames:v", "1", a.out]
    else:
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", a.src, "-vf", vf,
               "-c:v", "libx264", "-preset", "slow", "-crf", "18", "-pix_fmt", "yuv420p",
               "-c:a", "copy", "-movflags", "+faststart", a.out]
    r = subprocess.run(cmd)
    sys.exit(r.returncode)


if __name__ == "__main__":
    main()
