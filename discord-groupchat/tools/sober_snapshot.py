"""禁酒カード（アーティファクト）の記録を、手元の history/ に書き出す。

毎朝6:50に Claude アプリの定期タスクが、カードの記録を読んでここへ渡す。
7:00 にボットがこの書き出しを読み、日数と浮いたお金を朝の声かけに入れる。
（ボットは非対話で動くので、アーティファクトの記録を自分では読めないため）

使い方：
  echo '{"days": {"2026-12-01": "ok"}, "price": 500}' | python3 tools/sober_snapshot.py
history/ は .gitignore 済み（GitHubに上げない）。
"""
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

JST = timezone(timedelta(hours=9))
OUT = Path(__file__).resolve().parent.parent / "history" / "sober_snapshot.json"


def main():
    raw = json.load(sys.stdin)
    days = {str(k): v for k, v in (raw.get("days") or {}).items() if v in ("ok", "slip")}
    try:
        price = max(0, int(float(raw.get("price") or 0)))
    except (TypeError, ValueError):
        price = 0
    data = {"date": datetime.now(JST).date().isoformat(), "days": days, "price": price}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    tmp = OUT.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    tmp.replace(OUT)
    print(f"書き出しました：{len(days)}日分・1晩{price}円 → {OUT}")


if __name__ == "__main__":
    main()
