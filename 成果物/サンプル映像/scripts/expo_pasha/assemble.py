"""timeline.json の順に24カットを組み、60秒・30fps・無音の mp4 にする（v2：動きあり）。
   python3 assemble.py <作業場所(~/expo_pasha)> <出力.mp4>
   生成動画   <作業場所>/vid/<id>.mp4（先頭0.3秒は飛ばす。ss で使う区間をずらせる。flash で光を足せる）。名乗り・章題の背景は vid/BG.mp4 を往復。
   UI画面     <作業場所>/anim/ui_<id>/%03d.png（render_anim.py の書き出し）
   重ね       anim/telop_<id>・chap_<id>・title1・title3 の連番（出の動きのあと最後のコマを伸ばす）、ui/corner.png
   move=[始めの倍率, 終わりの倍率, 横移動] … 印字のあるカットの寄り・横移動は生成でなくここでかける"""
import json, os, subprocess, sys
W, OUT = os.path.expanduser(sys.argv[1]), sys.argv[2]
HERE = os.path.dirname(os.path.abspath(__file__))
cuts = json.load(open(f"{HERE}/timeline.json"))["cuts"]
FPS = 30; TMP = f"{W}/tmp"; os.makedirs(TMP, exist_ok=True)
NOCORNER = {"T1", "T2", "T3"}
T1_AT = next(i for i, c in enumerate(cuts) if c["id"] == "T1")   # 右上の製品名は最初の名乗りのあとから
def run(c): subprocess.run(c, check=True)
def move(c, n):
    m = c.get("move")
    if not m: return "scale=1920:1080:flags=lanczos"
    z0, z1, pan = m
    z = f"{z0}+({z1}-{z0})*on/{n}"
    x = f"(iw-iw/zoom)*on/{n}" if pan else "iw/2-(iw/zoom/2)"
    y = "ih/2-(ih/zoom/2)"
    if c.get("shake"):   # 手持ちのごく小さな揺れ（生成で揺らすと、足した光がレンズの真下からずれるため）
        x += "+7*sin(on*0.37)+4*sin(on*0.91)"; y += "+5*sin(on*0.29+1)+3*sin(on*1.13)"
    return f"scale=3840:2160:flags=lanczos,zoompan=z='{z}':x='{x}':y='{y}':d=1:s=1920x1080:fps={FPS}"
parts, t = [], 0.0
for i, c in enumerate(cuts):
    d = c["d"]; n = round(d * FPS); k = c["kind"]; src = c.get("src", c["id"])
    seg = f"{TMP}/{i:02d}.mp4"; ins, fc = [], []
    if k == "ui":
        ins += ["-framerate", str(FPS), "-i", f"{W}/anim/ui_{c['id']}/%03d.png"]
        fc.append("[0:v]setsar=1[b]")
    elif k in ("title", "chapter"):
        ins += ["-i", f"{W}/vid/BG.mp4"]
        fc.append(f"[0:v]fps={FPS},split[a][r];[r]reverse[rv];[a][rv]concat=n=2:v=1,trim=end_frame={n},setpts=PTS-STARTPTS,{move(c,n)},setsar=1[b]")
    else:
        ins += ["-ss", str(c.get("ss", 0.3)), "-i", f"{W}/vid/{src}.mp4"]
        fl = c.get("flash")
        if fl:   # 撮影の合図の光：レンズの真下の紙にだけ、ふわっと落として消える
            ins += ["-loop", "1", "-framerate", str(FPS), "-i", f"{W}/{fl['png']}"]
            a, du = fl["at"], fl["dur"]
            fc.append(f"[1:v]format=rgba,fade=in:st={a}:d={du*0.2}:alpha=1,fade=out:st={a+du*0.3}:d={du*0.7}:alpha=1[fl]")
            fc.append(f"[0:v]fps={FPS},trim=end_frame={n},setpts=PTS-STARTPTS,scale=1920:1080:flags=lanczos[g];[g][fl]overlay=0:0:shortest=1,{move(c,n)},setsar=1[b]")
        else:
            sl = c.get("slow")   # 使える区間が短い時だけ、ゆっくり再生して尺を作る（動き補間）
            pre = f"setpts={sl}*PTS,minterpolate=fps={FPS}:mi_mode=mci:mc_mode=aobmc:vsbmc=1," if sl else f"fps={FPS},"
            fc.append(f"[0:v]{pre}trim=end_frame={n},setpts=PTS-STARTPTS,{move(c,n)},setsar=1[b]")
    layers = []
    if k == "title": layers.append(f"{W}/anim/{c['layer']}")
    if k == "chapter" or c.get("chapter"): layers.append(f"{W}/anim/chap_{c['id']}")
    if c.get("t"): layers.append(f"{W}/anim/telop_{c['id']}")
    if i > T1_AT and c["id"] not in NOCORNER: layers.append(f"{W}/ui/corner.png")
    last = "b"; base = 2 if c.get("flash") else 1
    for j, L in enumerate(layers):
        if L.endswith(".png"): ins += ["-i", L]; src_l = f"[{j+base}:v]"
        else:
            ins += ["-framerate", str(FPS), "-i", f"{L}/%03d.png"]
            fc.append(f"[{j+base}:v]tpad=stop_mode=clone:stop_duration=10[l{j}]"); src_l = f"[l{j}]"
        fc.append(f"[{last}]{src_l}overlay=0:0:format=auto:shortest=0[o{j}]"); last = f"o{j}"
    fc.append(f"[{last}]format=yuv420p[v]")
    run(["ffmpeg", "-loglevel", "error", "-y", *ins, "-filter_complex", ";".join(fc), "-map", "[v]",
         "-frames:v", str(n), "-r", str(FPS), "-c:v", "libx264", "-crf", "14", "-preset", "medium", seg])
    parts.append(seg); t += d
lst = f"{TMP}/list.txt"; open(lst, "w").write("".join(f"file '{p}'\n" for p in parts))
run(["ffmpeg", "-loglevel", "error", "-y", "-f", "concat", "-safe", "0", "-i", lst, "-c:v", "libx264", "-crf", "16",
     "-preset", "slow", "-pix_fmt", "yuv420p", "-r", str(FPS), "-movflags", "+faststart", "-an", OUT])
print(OUT)
