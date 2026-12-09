"""毎日のショート台本を、オーケストレーターのアカウントで Discord に送る。

スキル「昔話ショート台本」（~/.claude/skills/mukashibanashi-short/）の定期タスクが使う。
本文は標準入力で渡す。送り先は毎朝のリサーチと同じチャンネル（history/gen_settings.json の trend_cid）。

    cd ~/so-portfolio/discord-groupchat && set -a && source .env && set +a && \
      python3 tools/post_short.py <<'EOF'
    （本文）
    EOF

Discord の1通の上限（2000字）を超える時は、コードブロックを割らない位置で分けて送る。
"""
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

API = "https://discord.com/api/v10"
BASE = Path(__file__).resolve().parent.parent
LIMIT = 1900


def _token():
    for k in ("DISCORD_ORCH_TOKEN", "DISCORD_BOT_TOKEN"):
        v = os.getenv(k)
        if v:
            return v.strip()
    sys.exit("トークンがありません（.env を source してから実行してください）")


def _channel():
    v = os.getenv("TREND_CHANNEL_ID")
    if v and v != "0":
        return v
    try:
        d = json.loads((BASE / "history" / "gen_settings.json").read_text())
        if d.get("trend_cid"):
            return str(d["trend_cid"])
    except (OSError, ValueError):
        pass
    sys.exit("送り先のチャンネルが分かりません（trend_cid が未設定）")


def _chunks(text):
    """空行の位置で区切り、コードブロックの途中では切らない。"""
    out, cur = [], ""
    for para in text.split("\n\n"):
        cand = (cur + "\n\n" + para) if cur else para
        if len(cand) <= LIMIT or not cur or cur.count("```") % 2:
            cur = cand
        else:
            out.append(cur)
            cur = para
    if cur:
        out.append(cur)
    return out


def _post(cid, content):
    req = urllib.request.Request(
        f"{API}/channels/{cid}/messages",
        data=json.dumps({"content": content}).encode(),
        headers={"Authorization": f"Bot {_token()}",
                 "Content-Type": "application/json",
                 "User-Agent": "DiscordBot (daily-short, 1.0)"},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30):
            pass
    except urllib.error.HTTPError as e:
        sys.exit(f"送れませんでした（{e.code}）: {e.read().decode(errors='replace')[:200]}")


def main():
    text = sys.stdin.read().strip()
    if not text:
        sys.exit("本文が空です")
    cid = _channel()
    parts = _chunks(text)
    for p in parts:
        _post(cid, p)
    print(f"送りました：{len(parts)}通")


if __name__ == "__main__":
    main()
