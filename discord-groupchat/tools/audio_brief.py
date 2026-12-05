#!/usr/bin/env python3
"""動画の「音」を文字にする（反証クロードなど、音を聞けないエージェント向け）。

Claude は音声を直接聞けない。そこで 2 段で音を文字に起こす：

1. ffmpeg で【測る】（事実）
   - 音声トラックの有無・コーデック
   - ラウドネス（統合 LUFS / ラウドネスレンジ / トゥルーピーク）
   - 無音区間（-45dB 以下が 0.4 秒以上）
   - 音割れの疑い（トゥルーピークが -0.1dBTP を超える）
   - 2秒ごとの音量（RMS）。冒頭だけ小さい・告知の所だけ静か、などはここで見える
2. whisper（ローカル）で【書き起こす】（機械の聞き取り。画面のテロップと突き合わせること）
   - 同じモデルで正しく起こせる声が多いので、固有名詞だけ崩れる時は読みの誤りを疑う
3. Gemini に動画ごと渡して【聞かせる】（所見。参考程度）
   ⚠️ 2026-12-06 の実測で甘いと分かった：AI音声3本を全部「人の声」と判定し、
      無音の動画（-70 LUFS）に画面のテロップを読んでナレーションを作り上げた。
      「人の声」「問題なし」「同期は良好」は情報にならない。悪いと言った所だけ拾う。
      無音の動画には Gemini をかけない（作り話を防ぐ）
   - ナレーション／セリフの書き起こし（秒つき）
   - 声の自然さ（AI音声っぽさ・抑揚・読み間違い）
   - BGM・効果音の種類と、映像との合い方（カットと音の切れ目のずれ）
   - ミックスの問題（声がBGMに埋もれる・急な音量変化・ノイズ・ブツ切れ）

使い方：
  python3 tools/audio_brief.py 動画.mp4 [動画2.mp4 ...] [--out 出力フォルダ] [--no-ai]

出力：各動画の <名前>.audio.md と、全部をまとめた _audio_all.md。
同じ動画（サイズと更新時刻が同じ）は前の結果を使い回す。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ENV = HERE.parent / ".env"

PROMPT = """この動画の【音】だけを、映像制作のプロ（音響監督）として厳しく聞いてください。
映像の講評は不要です。音と、音と映像の噛み合わせだけを書いてください。日本語で、次の見出しのとおりに。

## 書き起こし
ナレーション・セリフ・歌詞を、[mm:ss] つきで聞こえたとおりに。無ければ「なし」。
聞き取れない所は（聞き取れず）と書く。推測で埋めない。

## 声
- 人の声か、AI音声か（そう判断した根拠：抑揚の平板さ・息継ぎの有無・語尾・アクセントの誤り など）
- 読み間違い・不自然なアクセント・間の悪さがあれば [mm:ss] つきで

## 音楽・効果音
- BGMの曲調・テンポ・楽器、場面に合っているか
- 効果音の有無と、映像の動きと合っているか
- 曲の始まりと終わり（ブツ切れか、フェードか、尺に合わせて終わっているか）

## 映像との噛み合わせ
- カットの切り替わりと音の切れ目・拍がずれている箇所 [mm:ss]
- 口の動きと声のずれ（口が映る場合）
- 画面の出来事に対して音が無い／合っていない箇所

## ミックスの問題
声がBGMに埋もれる・急な音量の上下・ノイズ・音割れ・左右の偏り・無音の抜け など。[mm:ss] つきで。無ければ「目立つ問題なし」。

## 発注者が引く点
この音のせいで「安っぽい」「AIっぽい」と思われる点を、重い順に最大3つ。無ければ「なし」。

確信が持てないことには（推測）と付けてください。"""


def run(cmd):
    return subprocess.run(cmd, capture_output=True, text=True)


def probe(path):
    r = run(["ffprobe", "-v", "error", "-show_entries",
             "format=duration:stream=codec_type,codec_name,sample_rate,channels",
             "-of", "json", str(path)])
    j = json.loads(r.stdout or "{}")
    dur = float(j.get("format", {}).get("duration", 0) or 0)
    aud = [s for s in j.get("streams", []) if s.get("codec_type") == "audio"]
    return dur, (aud[0] if aud else None)


def loudness(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-af", "ebur128=peak=true", "-f", "null", "-"])
    t = r.stderr
    summ = t[t.rfind("Summary:"):] if "Summary:" in t else t

    def g(pat):
        m = re.search(pat, summ)
        return float(m.group(1)) if m else None
    return {"I": g(r"I:\s+(-?[\d.]+) LUFS"),
            "LRA": g(r"LRA:\s+(-?[\d.]+) LU"),
            "TP": g(r"Peak:\s+(-?[\d.]+) dBFS")}


def silences(path):
    r = run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
             "-af", "silencedetect=noise=-45dB:d=0.4", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", r.stderr)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", r.stderr)]
    out = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        out.append((max(s, 0.0), e))
    return out


def mmss(x):
    if x is None:
        return "終わりまで"
    return f"{int(x // 60):02d}:{x % 60:04.1f}"


def rms_curve(path, step=2.0, sr=8000):
    """2秒ごとの RMS（dBFS）。生の音を取り出して自分で計算する（astats は窓が戻らないため）"""
    import array
    import math
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", str(sr),
                        "-f", "s16le", "-"], capture_output=True)
    pcm = array.array("h", r.stdout)
    n = int(step * sr)
    out = []
    for i in range(0, len(pcm), n):
        w = pcm[i:i + n]
        if not w:
            break
        ms = sum(x * x for x in w) / len(w)
        out.append(20 * math.log10(math.sqrt(ms) / 32768) if ms > 0 else float("-inf"))
    return out


WHISPER_MODEL = HERE.parent / "history" / "whisper" / "ggml-small.bin"


def whisper_text(path):
    import shutil
    import tempfile
    exe = shutil.which("whisper-cli")
    if not exe or not WHISPER_MODEL.exists():
        return "（未実施：whisper-cli かモデルが無い）"
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "a.wav"
        run(["ffmpeg", "-v", "error", "-y", "-i", str(path), "-ac", "1", "-ar", "16000", str(wav)])
        r = run([exe, "-m", str(WHISPER_MODEL), "-l", "ja", "-f", str(wav), "-np"])
        txt = r.stdout.strip()
        return txt or "（声を拾えなかった）"


def gemini_listen(path):
    if not os.getenv("GEMINI_API_KEY") and ENV.exists():
        for ln in ENV.read_text().splitlines():
            if ln.startswith("GEMINI_API_KEY="):
                os.environ["GEMINI_API_KEY"] = ln.split("=", 1)[1].strip()
    if not os.getenv("GEMINI_API_KEY"):
        return "（未実施：GEMINI_API_KEY が無い）"
    from google import genai
    client = genai.Client()
    f = client.files.upload(file=str(path))
    for _ in range(90):
        f = client.files.get(name=f.name)
        if getattr(f.state, "name", str(f.state)) != "PROCESSING":
            break
        time.sleep(2)
    models = [m.strip() for m in os.getenv(
        "AUDIO_BRIEF_MODELS", "gemini-pro-latest,gemini-3.5-flash,gemini-flash-latest,gemini-3.5-flash-lite"
    ).split(",") if m.strip()]
    errs = []
    try:
        for m in models:
            try:
                r = client.models.generate_content(model=m, contents=[f, PROMPT])
                if r.text:
                    return f"（聞き手：{m}）\n\n" + r.text.strip()
            except Exception as e:  # 枠切れ等は次のモデルへ
                errs.append(f"{m}: {str(e)[:120]}")
        return f"（未実施：全モデル失敗 {' / '.join(errs)}）"
    finally:
        try:
            client.files.delete(name=f.name)
        except Exception:
            pass


def brief(path, use_ai=True):
    dur, a = probe(path)
    lines = [f"# 音の所見：{path.name}", "", f"- 尺：{dur:.1f}秒"]
    if not a:
        lines += ["- 音声トラック：**なし（無音の動画）**"]
        return "\n".join(lines) + "\n"
    lines.append(f"- 音声トラック：{a.get('codec_name')} / {a.get('sample_rate')}Hz / {a.get('channels')}ch")
    L = loudness(path)
    lines.append(f"- ラウドネス：統合 {L['I']} LUFS / レンジ {L['LRA']} LU / トゥルーピーク {L['TP']} dBTP")
    notes = []
    if L["I"] is not None:
        if L["I"] <= -60:
            notes.append("ほぼ無音（音声トラックはあるが中身が無い）")
        elif L["I"] < -20:
            notes.append("小さい（Web配信の目安 -14〜-16 LUFS より静か）")
        elif L["I"] > -10:
            notes.append("大きすぎる（潰れている可能性）")
    if L["TP"] is not None and L["TP"] > -0.1:
        notes.append("トゥルーピークが 0dB 付近＝音割れの疑い")
    if notes:
        lines.append("- 測定からの注意：" + "／".join(notes))
    sil = silences(path)
    if sil:
        lines.append("- 無音区間（-45dB以下・0.4秒以上）：" +
                     "、".join(f"{mmss(s)}〜{mmss(e)}" for s, e in sil[:20]) +
                     (f" ほか{len(sil) - 20}件" if len(sil) > 20 else ""))
    else:
        lines.append("- 無音区間：なし")
    curve = rms_curve(path)
    if curve:
        lines.append("- 2秒ごとの音量（RMS dB）：" + " ".join(
            f"{i * 2}s:{'無音' if v == float('-inf') or v < -80 else round(v)}" for i, v in enumerate(curve)))
    lines += ["", "（ここまでは ffmpeg の実測＝事実）", "", "## whisper の書き起こし（機械の聞き取り。テロップと突き合わせる）", "",
              whisper_text(path) if (L["I"] or -99) > -60 else "（無音なので省略）", ""]
    lines.append("## Gemini の所見（参考程度。「人の声」「問題なし」は当てにならない。悪いと言った所だけ拾う）")
    lines.append("")
    if not use_ai:
        lines.append("（省略）")
    elif (L["I"] or -99) <= -60:
        lines.append("（無音なので省略：かけるとテロップから声を作り上げる）")
    else:
        lines.append(gemini_listen(path))
    return "\n".join(lines) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("videos", nargs="+")
    ap.add_argument("--out", default=None)
    ap.add_argument("--no-ai", action="store_true")
    a = ap.parse_args()
    vids = [Path(v) for v in a.videos]
    out = Path(a.out) if a.out else vids[0].parent / "audio"
    out.mkdir(parents=True, exist_ok=True)
    allmd = []
    for v in vids:
        st = v.stat()
        stamp = f"<!-- v2 {st.st_size} {int(st.st_mtime)} ai={not a.no_ai} -->"
        dst = out / f"{v.stem}.audio.md"
        if dst.exists() and dst.read_text().startswith(stamp):
            md = dst.read_text()[len(stamp) + 1:]
            print(f"[再利用] {v.name}", file=sys.stderr)
        else:
            print(f"[聞く] {v.name}", file=sys.stderr)
            md = brief(v, use_ai=not a.no_ai)
            dst.write_text(stamp + "\n" + md)
        allmd.append(md)
    (out / "_audio_all.md").write_text("\n\n---\n\n".join(allmd))
    print(out / "_audio_all.md")


if __name__ == "__main__":
    main()
