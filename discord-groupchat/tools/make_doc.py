#!/usr/bin/env python3
"""見積書・請求書を PDF で出す。金額は式から計算する（手で打たない）。

    python3 tools/make_doc.py 見積書 --to 株式会社ABC --title 会社紹介動画 \
        --tier 竹 --sec 60 --count 1 --nar ai
    python3 tools/make_doc.py 請求書 --to 株式会社ABC --title 会社紹介動画 \
        --tier 竹 --sec 60 --delivered 2026-10-01

なぜ計算させるか:
    ひな形は「小計（税別）＋消費税10%」で組まれていて、同じ案件で
    サイトより 38,400円 高い見積書が出る状態だった（2026-09-24 に発見）。
    適格請求書発行事業者の登録をしていないので消費税は申し受けない。
    表示額がそのまま総額。式を1か所にして、人が金額を打つ余地を無くす。

    料金 = 120,000 ＋ 秒単価 × 合計秒数 ＋ 80,000 ×（本数 − 1）＋ ナレーション調整
      秒単価 … 梅 4,000 ／ 竹 5,400 ／ 松 8,000
      ナレーション調整（assets/pricing.js の narFee と同じ式にする）
        梅・竹 … 人物 +70,000（何本に入れても1名ぶん）／ AI ±0
        松     … 人物 ±0（秒単価に1名ぶんが溶けている）／
                 人物を使わないなら手配1回ぶん −70,000 を返す（MATSU_TO_AI）
        共通   … ナレーションを入れない本は 1本につき −25,000

    2026-09-24：松で AI／なしを選んだとき、手配1回ぶん（当時 −25,000）を引いておらず
    サイトの計算機より 25,000 円高い見積書が出ていた。サイトが正
    （tests/pricing.mjs で時間単価の下限まで検証しているのはあちら）。
"""
import math
import argparse
import datetime
import pathlib
import re
import sys

BASE = pathlib.Path(__file__).resolve().parent.parent.parent
FMT = BASE / "成果物" / "書類ひな形" / "_書式"
OUT = BASE / "成果物" / "書類ひな形" / "_発行済み"

# 2026-10-04：サイト（assets/pricing.js）の値上げに追いついていなかった。
# 60秒・竹・1本・AI で サイト ¥504,000 のところ ¥384,000 と出ていた（12万円の過少見積り）。
# 9/24 に「サイトより25,000円高い」を直したのと同じ事故の逆向き。
# ⚠️ ここを触るときは assets/pricing.js の PRICE / TIERS と突き合わせること。サイトが正。
#   PRICE = { base: 100000, perExtra: 80000, narrationHuman: 70000,
#             noNarration: 25000, matsuToAi: 25000 }
#   TIERS  rates = [最初の30秒, 31〜90秒, 91秒以降] の1秒あたり
#   合計 = base + 尺ぶん(合計秒数) + perExtra×(本数−1) + narFee
#
# 2026-10-14：秒単価は段ごとに1つ（2026-10-13 の3段の逓減は、お客様から見て
#   分かりにくかったので戻した）。短尺を下げるのは定額の部分で達成している。
#   ⚠️ 秒単価を上げて定額を下げる形にしないこと。複数本×長尺で値上がりする。
PRICE_BASE = 120000                 # サイトの PRICE.base
PLAN_FEE = PRICE_BASE               # 企画・構成費（＝ base そのもの）。表示用
PER_SEC = {"梅": 4000, "竹": 5400, "松": 8000}
EXTRA_CUT = 80000                   # サイトの PRICE.perExtra。2本目以降の1本ぶん
NARRATION_HUMAN = 70000
NO_NARRATION = 25000
# 2026-12-01：社員インタビューを入れる場合だけ撮影する。1日 ¥120,000（サイトの表記と同じ）。
# 機材費はすべて込み。初回の値引きは撮影費にもかける（本人決定 12-01）＝合計に入れてから引く。
SHOOT_DAY = 120000
# 交通費は実費精算（本人決定 12-01）。見積の合計には入れず、備考に1行出す。
SHOOT_TRAVEL_NOTE = "撮影の交通費は実費をご精算いただきます（見積額には含みません）。"
MATSU_TO_AI = 70000                 # 松に込みの「ナレーター手配1回ぶん」を返す額
REVISIONS = {"梅": 2, "竹": 3, "松": 3}
# 初回のご依頼の値引き（2026-11-23・本人の決定）。サイトの assets/pricing.js の PROMO と同じ。
#   1社につき最初の1案件・合計から20%。
#   2026-11-30：期限は未定（本人の決定）。決めたら FIRST_UNTIL に日付を入れれば、
#   見積書の行に「〇年〇月末までのご依頼」が出て、期限後の発行日では付けられなくなる。
#   --first を付けた時だけ行が入る（付け忘れても定価のまま＝高く出る側に倒れる）。
FIRST_RATE = 0.2
FIRST_UNTIL = None
# 長尺割引（2026-12-11・本人の決定）。サイトの assets/pricing.js と同じ。
#   1本ごとに、LONG_FROM 秒を超えた分の尺代を半額。初回の値引きとは重ねない（安いほう）。
LONG_FROM = 60


def long_discount(tier, sec, count=1):
    """1本 sec 秒を count 本のときの長尺割引の額（正の数）。"""
    return max(0, sec - LONG_FROM) * PER_SEC[tier] // 2 * count
# 人数は主な登場人物だけ数える（背景の人は数えない・2026-12-08）。松は仕上げも作り込む。
TIER_NOTE = {"梅": "梅（標準）／主な登場人物は1人まで",
             "竹": "竹（上）／主な登場人物は2人まで",
             "松": "松（特上）／主な登場人物は3人以上・上限なし・カットごとに仕上げを作り込み・人物ナレーション1名込み"}

# 工数と納期（tests/lib.mjs の hoursModes / leadDays と同じ式）。
#   工数 = 3.0h ＋ 0.15h×倍率×合計秒数 ＋ 1.5h×(本数−1) ＋ 1.0h×ナレーション本数
#   納期（2026-11-25・本人と決めた式）＝ 工程ごとの営業日を足して ÷5 を四捨五入
#     構成案・絵コンテ：こちら各1日 ＋ お客様のご確認各3日
#     制作：（工数 − 1h）÷ 1日5h を切り上げ（最低1日）
#     編集チェック × 上限（梅2・竹3・松3）：1回 ＝ ご確認3日 ＋ 修正1日（合計90秒超は2日）
#     納品：1日
HOUR_MULT = {"梅": 1.0, "竹": 1.22, "松": 1.36}
HOURS = {"base": 3.0, "per_sec": 0.15, "per_extra": 1.5, "narration": 1.0}
LEAD = {"plan": 1, "conte": 1, "review": 3, "day_hours": 5, "deliver": 1,
        "fix_short": 1, "fix_long": 2, "long_over": 90}
REVISIONS = {"梅": 2, "竹": 3, "松": 3}


def yen(n):
    return f"{n:,}"


def nar_tracks(tier, count, nar):
    """工数に乗るナレーションの本数。入れない本は0。
    松で人物を使う時だけ、秒単価に溶けている1本ぶんを引く。"""
    if nar == "none":
        return 0
    return count - (1 if tier == "松" and nar == "human" else 0)


def work_hours(tier, sec, count, nar):
    return (HOURS["base"]
            + HOURS["per_sec"] * HOUR_MULT[tier] * sec * count
            + HOURS["per_extra"] * (count - 1)
            + HOURS["narration"] * nar_tracks(tier, count, nar))


def lead_days(tier, sec, count, nar, rounds=None):
    """納期の営業日。tests/lib.mjs の leadDays と同じ式。sec は1本の秒数。"""
    rounds = REVISIONS[tier] if rounds is None else rounds
    total = sec * count
    make = max(1, math.ceil((work_hours(tier, sec, count, nar) - 1) / LEAD["day_hours"] - 1e-9))
    fix = LEAD["fix_long"] if total > LEAD["long_over"] else LEAD["fix_short"]
    return (LEAD["plan"] + LEAD["conte"] + make + rounds * fix + LEAD["deliver"]
            + LEAD["review"] * (2 + rounds))


def lead_time(tier, sec, count, nar):
    """納期。サイトの計算機と同じ式で出す。

    2026-09-24 まで固定の早見表（300秒以下は一律「約2〜3週間」など）だった。
    63通り中33通りでサイトと食い違い、しかも**見積書の方が短い**という
    守れない約束になっていた（竹300秒×3本で 約3〜4週間 と サイト 約8週間）。
    2026-11-25 にお客様のご確認の日数を工程ごとに数える式へ変えた。
    """
    weeks = int(lead_days(tier, sec, count, nar) / 5 + 0.5)   # JS の Math.round と同じ（四捨五入）
    return f"約{weeks}週間"


def calc(tier, sec, count, nar, first=False, shoot_days=0):
    """内訳の行と合計を返す。nar は ai / human / none。
    first=True で初回のご依頼の値引き（合計の20%）を最後の行に足す。"""
    rows, total = [], 0
    # サイトの内訳表示に合わせて、base を「企画・構成費」と「制作費」に割る。
    # 企画・構成費は1案件に1回、制作費は本数ぶん。足すと base + perExtra×(本数−1)。
    rows.append(("企画・構成費", "ヒアリング・企画・進行管理（1案件に1回）", PLAN_FEE))
    total += PLAN_FEE
    if count > 1:
        make = EXTRA_CUT * (count - 1)
        rows.append(("追加の本数",
                     f"{count - 1}本 × ¥{yen(EXTRA_CUT)}"
                     f"（2本目以降。その本の構成案・絵コンテ・ご確認・書き出し）", make))
        total += make
    # 尺は合計秒数にかかる（本ごとではない）。秒単価は段ごとに1つ
    total_sec = sec * count
    head = f"{sec}秒" if count == 1 else f"合計{total_sec}秒（{sec}秒 × {count}本）"
    len_fee = PER_SEC[tier] * total_sec
    rows.append(("尺", f"{head} × ¥{yen(PER_SEC[tier])}（{tier}）", len_fee))
    total += len_fee
    # 長尺割引（2026-12-11・本人の決定）：1本ごとに、60秒を超えた分の尺代を半額。
    # 合計秒数では判定しない（30秒×4本には付かない）。式（定価）はそのまま、行で引く。
    long_off = long_discount(tier, sec, count)
    long_row = None
    if long_off:
        over = sec - LONG_FROM
        long_row = ("長尺割引",
                    f"1本ごとに{LONG_FROM}秒を超えた分の尺代を半額（{over}秒 × ¥{yen(PER_SEC[tier] // 2)}"
                    + (f" × {count}本）" if count > 1 else "）"), -long_off)
    # ナレーション調整。サイトの計算機（assets/pricing.js の narFee）と同じ形にする。
    # 「段による手配ぶん」と「入れない本のぶん」は別勘定で、両方乗ることがある。
    if tier == "松":
        if nar == "human":
            rows.append(("人物ナレーション", "1名（松は料金に含まれています）", 0))
        else:
            rows.append(("ナレーター手配なし",
                         "松に含まれる1名ぶんを お引きします", -MATSU_TO_AI))
            total -= MATSU_TO_AI
    elif nar == "human":
        rows.append(("人物ナレーション", "1名（何本に入れても1名ぶん）", NARRATION_HUMAN))
        total += NARRATION_HUMAN
    if nar == "ai":
        rows.append(("AIナレーション", "原稿・声の選定・速さの調整・配置（料金に含まれます）", 0))
    elif nar == "none":
        back = -NO_NARRATION * count
        rows.append(("ナレーションなし", f"{count}本ぶん お引きします", back))
        total += back
    if shoot_days:
        fee = SHOOT_DAY * shoot_days
        rows.append(("撮影（インタビュー）", f"{shoot_days}日 × ¥{yen(SHOOT_DAY)}（機材費込み）", fee))
        total += fee
    # 初回の20%は長尺割引の前の合計にかけ、長尺割引とは重ねない。安いほうを1つだけ使う。
    first_off = round(total * FIRST_RATE) if first else 0
    until = (f"（{FIRST_UNTIL.year}年{FIRST_UNTIL.month}月末までのご依頼）" if FIRST_UNTIL else "")
    if first and first_off > long_off:
        rows.append(("初回のご依頼の値引き",
                     f"合計から{round(FIRST_RATE * 100)}%" + until
                     + ("（長尺割引より安くなるため、こちらを適用。重ねられません）" if long_off else ""),
                     -first_off))
        total -= first_off
    elif long_row:
        rows.append(long_row)
        total -= long_off
        if first:
            rows.append(("初回のご依頼の値引き",
                         "長尺割引のほうが安くなるため、長尺割引を適用（重ねられません）", 0))
    return rows, total


def rows_html(rows):
    out = []
    for name, detail, amount in rows:
        sign = "−¥" + yen(-amount) if amount < 0 else "¥" + yen(amount)
        out.append(f'\n    <tr><td>{name}</td><td>{detail}</td>'
                   f'<td class="num">{sign}</td></tr>')
    return "".join(out)


def fill(template, values):
    out = template
    for k, v in values.items():
        out = out.replace("{{" + k + "}}", str(v))
        left = re.findall(r"\{\{([^}]+)\}\}", out)
    left = re.findall(r"\{\{([^}]+)\}\}", out)
    if left:
        raise SystemExit(f"⚠️ 埋めていない欄があります: {'、'.join(sorted(set(left)))}")
    return out


def render(html, out_pdf):
    import asyncio
    from playwright.async_api import async_playwright

    async def go():
        tmp = FMT / "_tmp_render.html"
        tmp.write_text(html, encoding="utf-8")
        try:
            async with async_playwright() as p:
                b = await p.chromium.launch()
                pg = await b.new_page()
                await pg.goto(tmp.as_uri())
                await pg.wait_for_timeout(500)
                await pg.pdf(path=str(out_pdf), format="A4", print_background=True)
                await b.close()
        finally:
            tmp.unlink(missing_ok=True)
    asyncio.run(go())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("kind",
                    choices=["見積書", "請求書", "納品書",
                             "業務委託契約書", "秘密保持契約書"])
    ap.add_argument("--to", required=True, help="宛先（御中は自動で付きます）")
    ap.add_argument("--title", default="", help="件名")
    ap.add_argument("--tier", default="竹", choices=list(PER_SEC))
    ap.add_argument("--sec", type=int, default=60)
    ap.add_argument("--count", type=int, default=1)
    ap.add_argument("--nar", default="ai", choices=["ai", "human", "none"])
    ap.add_argument("--no", help="番号（省略すると日付から作ります）")
    ap.add_argument("--date", help="発行日 YYYY-MM-DD（既定は今日）")
    ap.add_argument("--delivered", help="納品日 YYYY-MM-DD（請求書の摘要に入ります）")
    ap.add_argument("--bank", default="〔金融機関名・支店名〕")
    ap.add_argument("--account", default="〔普通 1234567〕")
    ap.add_argument("--holder", default="スズキ コウヘイ")
    ap.add_argument("--note", default="", help="備考に1行足す")
    ap.add_argument("--addr", default="〔住所〕", help="契約書：甲の住所")
    ap.add_argument("--rep", default="〔代表取締役 ◯◯ ◯◯〕", help="契約書：甲の代表者")
    ap.add_argument("--handover", default="Google ドライブの共有リンクにてお渡ししました（ダウンロード期限はございません）",
                    help="納品書の『お渡し方法』")
    ap.add_argument("--blank", action="store_true",
                    help="契約書：段・尺・本数・ナレーション・委託料を空欄にする"
                         "（手で埋める用。条文は変わらない）")
    ap.add_argument("--music", action="store_true",
                    help="契約書：第13条（楽曲を扱う場合の特約）を差し込む。"
                         "MV・リリックビデオ・社歌など、甲が楽曲を用意する案件だけ")
    ap.add_argument("--first", action="store_true",
                    help="初回のご依頼の値引き（合計の20%%）を入れる")
    ap.add_argument("--shoot", type=int, default=0,
                    help="インタビュー撮影の日数（1日 ¥120,000）。撮らないなら省略")
    ap.add_argument("--out", help="書き出し先のPDF")
    a = ap.parse_args(argv)

    day = (datetime.date.fromisoformat(a.date) if a.date else datetime.date.today())
    if a.first and FIRST_UNTIL and day > FIRST_UNTIL:
        ap.error(f"初回の値引きは {FIRST_UNTIL} までのご依頼が対象です（発行日 {day}）")
    rows, total = calc(a.tier, a.sec, a.count, a.nar, first=a.first, shoot_days=a.shoot)
    common = {
        "件名": a.title,
    }
    if a.kind in ("見積書", "請求書", "納品書"):
        common |= {"宛先": a.to,
                   "発行日": f"{day.year}年{day.month}月{day.day}日",
                   "合計": yen(total), "内訳": rows_html(rows)}
    if a.kind == "見積書":
        common |= {
            "番号": a.no or f"Q-{day:%Y%m%d}-01",
            "段": TIER_NOTE[a.tier],
            "納期": lead_time(a.tier, a.sec, a.count, a.nar),
            "修正": REVISIONS[a.tier],
            "備考": (f"<li>{SHOOT_TRAVEL_NOTE}</li>" if a.shoot else "")
                    + (f"<li>{a.note}</li>" if a.note else ""),
        }
    elif a.kind == "納品書":
        # 支払の起算は納品日（契約書 第5条2項）。この書面が日付の記録になる。
        # 金額は書かない（請求書の役目）。検収書は作らない（契約書に定めが無い）。
        d = (datetime.date.fromisoformat(a.delivered) if a.delivered else day)
        common |= {
            "番号": a.no or f"D-{day:%Y%m%d}-01",
            "納品日": f"{d.year}年{d.month}月{d.day}日",
            "尺": a.sec, "本数": a.count,
            "修正": REVISIONS[a.tier],
            "渡し方": a.handover,
        }
    elif a.kind == "秘密保持契約書":
        # 契約前（商談段階）に結ぶもの。尺・本数・金額はまだ決まっていないので
        # 差し込む値は相手方と日付だけ。条文は固定。
        common |= {
            "甲": a.to, "甲住所": a.addr, "甲代表": a.rep,
            "締結日": f"{day.year}年{day.month}月{day.day}日",
        }
    elif a.kind == "業務委託契約書":
        NAR = {"ai": "AIナレーションあり（料金に含む）",
               "human": "人物ナレーションあり（1名）", "none": "なし"}
        common |= {
            "甲": a.to, "甲住所": a.addr, "甲代表": a.rep,
            "段": TIER_NOTE[a.tier],
            "尺本数": f"{a.sec}秒 × {a.count}本",
            "ナレーション": NAR[a.nar],
            "納期": lead_time(a.tier, a.sec, a.count, a.nar),
            "修正": REVISIONS[a.tier],
            "委託料": yen(total),
            "締結日": f"{day.year}年{day.month}月{day.day}日",
        }
        # --blank：案件ごとに変わる所を空欄にした「手で埋める用」を出す。
        # 条文は1字も変えない。変わるのは【埋まる値だけ】であることを
        # 示すためのもので、相談に持っていく・紙で埋める用途を想定している。
        # ⚠️ 空欄にするのはこの5つだけ。条文を空欄にしてはいけない。
        if a.blank:
            common |= {
                "段": "〔　　　　　　　〕",
                "尺本数": "〔　　〕秒 × 〔　〕本",
                "ナレーション": "〔　　　　　　　〕",
                "納期": "〔　〕",
                "修正": "〔　〕",
                "委託料": "　　　　　　",
                "締結日": "〔　　年　　月　　日〕",
            }
    else:
        due = day + datetime.timedelta(days=30)
        d = (datetime.date.fromisoformat(a.delivered) if a.delivered else day)
        common |= {
            "番号": a.no or f"I-{day:%Y%m%d}-01",
            "支払期限": f"{due.year}年{due.month}月{due.day}日（納品日から30日以内）",
            "金融機関": a.bank, "口座": a.account, "名義": a.holder,
            "摘要": (f"納品日 {d.year}年{d.month}月{d.day}日／"
                     f"納品物 MP4 {a.count}本（1920×1080・{a.sec}秒）"),
        }
    # 条件付きの条文は【別ファイル】にして差し込む。
    # ⚠️ 契約書をコピーして「MV用の別書式」を作らないこと。2026-10-03 に、
    # Markdown と HTML が食い違って第6条「意図しない類似」の免責が一度も
    # お客様に届いていなかった事故が起きた。共通条文は1本に保つ。
    # {{楽曲特約}} は契約書の書式にしか無いので、他の書類では空で埋める。
    if a.kind == "業務委託契約書":
        common["楽曲特約"] = ((FMT / "_楽曲特約.html").read_text(encoding="utf-8")
                            if a.music else "")
    html = fill((FMT / f"{a.kind}.html").read_text(encoding="utf-8"), common)
    OUT.mkdir(parents=True, exist_ok=True)
    stem = common.get("番号") or (
        f"N-{day:%Y%m%d}-01" if a.kind == "秘密保持契約書" else f"C-{day:%Y%m%d}-01")
    # 納品書は件名が要る（品目名になる）。他は従来どおり。
    out = pathlib.Path(a.out) if a.out else OUT / f"{stem}_{a.kind}_{a.to}.pdf"
    render(html, out)
    print(f"✅ {out}")
    print(f"   {a.title}／{a.tier}・{a.sec}秒×{a.count}本・ナレーション={a.nar}"
          + ("／第13条 楽曲特約つき" if (a.kind == "業務委託契約書" and a.music) else ""))
    for name, detail, amount in rows:
        print(f"     {name:<16} {('−¥'+yen(-amount)) if amount<0 else '¥'+yen(amount):>10}")
    print(f"     {'合計':<16} {'¥'+yen(total):>10}（税込・消費税は申し受けません）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
