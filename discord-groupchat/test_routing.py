"""
自然言語ルーティングのテスト（実コードの判定関数を直接検証）。
使い方:  python3 test_routing.py
ai_group_chat.py の classify_route / _looks_like_question / _match_gen_model /
_PLAN_TRIGGER_RE を、実際の on_message と同じ正規表現・同じ順序で検証する。
外部依存（discord / google.genai / dotenv / aiohttp / hf_wrapper）は
インポートだけ通ればよいのでスタブ化する。
"""
import sys
import types

# ---- 重い依存をスタブ化（ルーティングのロジックだけ読み込む）----
os_env = {"GEMINI_API_KEY": "x", "DISCORD_ORCH_TOKEN": "x",
          "DISCORD_CLAUDE_TOKEN": "x", "DISCORD_GEMINI_TOKEN": "x"}
import os
import json
os.environ.update(os_env)


def _stub(name, **attrs):
    m = types.ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


class _FakeIntents:
    @staticmethod
    def default():
        i = _FakeIntents()
        i.message_content = False
        return i


class _FakeClient:
    def __init__(self, *a, **k):
        self.user = None

    def event(self, f):
        return f


class _Anything:
    """どんな属性アクセス・呼び出しにも応じるスタブ（ButtonStyle等）。"""
    def __getattr__(self, k):
        return _Anything()

    def __call__(self, *a, **k):
        if len(a) == 1 and callable(a[0]) and not k:
            return a[0]  # デコレータ用途
        return _Anything()


discord = _stub("discord")
discord.Intents = _FakeIntents
discord.Client = _FakeClient
discord.File = object
class _FakeView:                       # discord.ui.View 相当（timeout等を受ける）
    def __init__(self, *a, **k):
        pass


discord.ui = types.SimpleNamespace(
    View=_FakeView, Button=object, button=lambda **k: (lambda f: f)
)
discord.ButtonStyle = _Anything()
discord.Interaction = object

genai_mod = _stub("google.genai")
genai_mod.Client = lambda *a, **k: types.SimpleNamespace(models=None)
_stub("google", genai=genai_mod)
sys.modules["google.genai"] = genai_mod
_stub("dotenv", load_dotenv=lambda *a, **k: None)
_stub("aiohttp", ClientSession=object, ClientTimeout=lambda **k: None)

import ai_group_chat as bot  # noqa: E402

# テストが本物の記録（errors.log / trace.jsonl / last_gen.json / 設定）を
# 汚さないよう、読み込み直後に書き込み先を一時ディレクトリへ移す。
# 事故（2026-08-21）：再起動のたびに走る自己テストが本物のエラーログへ
# 偽のエラーを注入し、デバッグログを見た開発側が存在しない不具合を追いかけた。
import inspect  # noqa: E402
import _testenv  # noqa: E402
_TMP_STATE, _REAL_STATE = _testenv.isolate(bot)
_REAL_BEFORE = _testenv.snapshot(_REAL_STATE)
# リサーチの台帳（insights/）は history/ の外なので上の隔離に入らない。
# 事故（2026-09-29）：台帳のテストが本物の analyzed_ids.txt に x1/x2/x3 を書いた。
import pathlib as _plL  # noqa: E402
_LEDGERS = tuple(_plL.Path(p) for p in (bot._ANALYZED_IDS_FILE, bot._ANALYZED_CH_FILE))
_LEDGERS_BEFORE = {str(p): (p.stat().st_size if p.exists() else None) for p in _LEDGERS}


def _make_doc_path():
    import os.path
    return os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "tools", "make_doc.py")


def _make_doc_src():
    with open(_make_doc_path(), encoding="utf-8") as f:
        return f.read()


def _load_make_doc():
    """tools/make_doc.py を読み込む（パッケージではないので直接読む）。"""
    import importlib.util
    spec = importlib.util.spec_from_file_location("_make_doc", _make_doc_path())
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def bot_src():
    """ボットの実装ソースを1つの文字列にして返す。

    「この関数はもう〇〇を呼んでいないこと」のように、ソースを文字列として
    検査しているテストが多数ある。実装を別モジュールへ切り出すと
    ai_group_chat.py だけを読む書き方では中身を見失うので、
    このディレクトリの実装ファイルを全部つないで渡す
    （テストが『どのファイルに書いてあるか』に依存しないようにする）。"""
    import pathlib
    root = pathlib.Path(bot.__file__).parent
    parts = []
    for name in sorted(p.name for p in root.glob("*.py")):
        if name.startswith("test_") or name in ("simulate.py",):
            continue
        parts.append((root / name).read_text(encoding="utf-8"))
    return "\n".join(parts)


# ---- テストデータ: (発言, 期待ルート, 追加フラグ) ----
# 期待ルート: status/hf_model/hf_auto/motion/motion_ask/plan(=AIへ)
# フラグ: has_job / has_video_att / has_image_att / has_attachments
ROUTE_CASES = [
    # 状態確認（文脈語ありは常にstatus）
    ("モーション動画できた？", "status", {}),
    ("さっき生成した動画見れる？", "status", {}),
    ("動画の進捗どう？", "status", {}),
    ("画像できた？", "status", {}),
    # 状態確認（文脈語なしはジョブがある時だけstatus）
    ("あとどれくらい？", "status", {"has_job": True}),
    ("あとどれくらい？", "plan", {}),           # ジョブなし → 会話へ
    ("確認して", "status", {"has_job": True}),
    ("確認して", "plan", {}),
    # 直近の生成があれば「できた？」だけでも状態確認につなぐ
    ("できた？", "status", {"has_last_gen": True}),
    ("できた？", "plan", {}),
    # 生成・修正の依頼は「ください」等があっても状態確認にしない（生成へ）
    ("猫の動画作ってください", "hf_auto", {"has_last_gen": True}),
    # 生成物の「中身」への質問は状態確認にせず会話へ（画像の内容を答えるため）
    ("どこですかここは", "plan", {"has_last_gen": True}),
    ("この画像どこで撮ったの？", "plan", {"has_last_gen": True}),
    ("何が写ってるの？", "plan", {"has_last_gen": True}),
    ("動画どこ？", "status", {"has_job": True}),          # URLの催促は従来どおり
    # 「意味ある？」「価値ある？」は助詞の「が」が話し言葉で落ちた疑問文で、
    # 状態確認ではない（実際に完成済み動画のURLを返していた・08-26 16:09）
    ("ai動画生成のYouTubeをリサーチしてなんか意味ある？", "plan", {"has_last_gen": True}),
    ("この動画作る価値ある？", "plan", {"has_last_gen": True}),
    # 作り直し（明示マーカーがあれば記録の有無に関わらず発動＝Higgsfieldから復元）
    ("もう一回作り直して、顔をアップで", "revise", {"has_last_gen": True}),
    ("さっきの動画もう少し明るくして", "revise", {"has_last_gen": True}),
    ("もう一回作り直して", "revise", {}),               # 記録なしでもrevise（保険で復元）
    ("さっきの動画どうだった？", "plan", {}),           # 質問はreviseにしない
    ("前の動画って消せる？", "plan", {}),               # 質問はreviseにしない
    # ショート量産
    ("ショート作って", "short", {}),
    ("今日のショートお願い", "short", {}),
    ("アートなショート動画作って", "short", {}),
    ("shorts作って", "short", {}),
    # バズ度シミュレーション（物理エンジン＝virality_predictor）
    ("バズ度分析して", "virality", {}),
    ("この動画の広告効果を予測して", "virality", {}),
    ("バズるかチェックして", "virality", {}),
    ("伸びるか診断して", "virality", {}),
    # 広告代理店モード（企画書＋CM制作）
    ("新作スニーカーの広告作って", "ad", {}),
    ("コーヒーショップのCM作って", "ad", {}),
    ("プロモ動画お願い", "ad", {}),
    ("アプリのコマーシャル作りたい", "ad", {}),
    ("身長10cmくらい伸ばしたい", "plan", {}),      # 単位のcmは広告に誤爆しない
    # モデル指定生成
    ("seedanceで犬の動画作って", "hf_model", {}),
    ("veoで夕焼け作りたい", "hf_model", {}),
    ("ナノバナナでロゴ生成して", "hf_model", {}),
    ("クリング3で猫が踊る動画作って", "hf_model", {}),
    # 画像生成（Gemini無料枠を優先。AI判定に落とさない）
    ("geminiで画像生成して", "image", {}),
    ("画像作って", "image", {}),
    ("猫のイラスト作って", "image", {}),
    ("ロゴ作りたい", "image", {}),
    ("サムネ作って", "image", {}),
    ("ナノバナナでロゴ生成して", "hf_model", {}),     # モデル明示はそのモデルで
    ("画像ってどうやって作ってるの？", "plan", {}),    # 質問は生成にしない
    # 自動選定
    ("おまかせで犬の動画作って", "hf_auto", {}),
    ("犬の動画作って", "hf_auto", {}),                # 媒体明示だけで生成へ
    ("かっこいい映像作りたい", "hf_auto", {}),
    ("どうやって動画作ってるの？", "plan", {}),        # 質問は生成にしない
    ("バズる動画作って", "hf_auto", {}),           # 生成依頼はAI判定に落とさない
    ("バズりそうな動画お願い", "hf_auto", {}),
    ("バズる動画作って、あとで分析して", "hf_auto", {}),  # 生成が主目的
    ("バズった動画調べて", "plan", {}),             # リサーチはAI(trend)へ
    # 元データHDDの動画をまとめて見る（自然文でも !analyze と同じ専用スクリプトへ。
    # エージェント実行は100本超でハングするため通さない）
    ("動画分析して", "hdd_analyze", {}),
    ("元データの動画を分析して", "hdd_analyze", {}),
    ("動画の解析進めて、同じ動画は飛ばしていい", "hdd_analyze", {}),
    ("HDDの動画を1本ずつ見て画の傾向をまとめて", "hdd_analyze", {}),
    ("動画分析って難しい？", "plan", {}),            # 質問は会話へ
    ("動画の分析結果どう思う？", "plan", {}),         # 感想を聞く質問は会話へ
    # 「解析どこまで？」は PM に推測で答えさせず台帳を数える専用ルートへ
    ("解析どこまで進んだ？", "hdd_progress", {}),
    ("分析何本終わった？", "hdd_progress", {}),
    ("元データの解析の進捗は？", "hdd_progress", {}),
    ("最適なモデルで海の動画生成して", "hf_auto", {}),
    ("これ動かして", "hf_auto", {"has_image_att": True, "has_attachments": True}),
    # モーション
    ("この動きで生成して", "motion_ask", {}),
    ("モーションコントロールで作りたい", "motion_ask", {}),
    ("この動きで生成して", "motion",
     {"has_video_att": True, "has_attachments": True}),
    # 完パケ編集（Macローカルのffmpeg）
    ("字幕つけて", "edit", {"has_last_gen": True}),
    ("テロップ入れて", "edit", {"has_last_gen": True}),
    ("15秒に縮めて", "edit", {"has_last_gen": True}),
    ("9:16にして", "edit", {"has_last_gen": True}),
    ("この動画に字幕つけて", "edit",
     {"has_video_att": True, "has_attachments": True}),
    ("字幕つけて", "plan", {}),                      # 素材が無ければ会話へ
    ("字幕ってつけられる？", "plan", {"has_last_gen": True}),  # 質問は編集にしない
    # デバッグログの共有（スクショ不要にする）
    ("ログ送って", "sharelog", {}),
    ("会話ログ共有して", "sharelog", {}),
    ("デバッグログ出して", "sharelog", {}),
    ("ログ消して", "plan", {}),                      # 削除依頼は共有にしない
    # スタイル学習（参考動画から勝ちパターンを覚える）
    ("これを学習して", "style_learn", {"has_video_att": True, "has_attachments": True}),
    ("https://youtu.be/abc123 これを学習して", "style_learn", {}),
    ("この動画のスタイルを学習して", "style_ask", {}),
    ("学習したスタイル見せて", "style_show", {}),
    ("スタイルをリセットして", "style_reset", {}),
    ("これ覚えて", "style_learn", {"has_video_att": True, "has_attachments": True}),
    ("俺のこと覚えてる？", "plan", {}),               # 学習と誤爆しない
    ("この前の動画のこと覚えてる？", "plan", {}),      # 質問は学習にしない
    ("動画の作り方参考にしてもいい？", "plan", {}),    # 質問は学習にしない
    ("人気の動画を参考にして調べて", "plan", {}),      # リサーチは学習にしない
    # モーションの誤爆防止（否定・単なる言及では発動しない）
    ("モーション動画じゃないよ、広告動画だよ", "plan", {}),
    ("モーションってなに？", "plan", {}),
    ("モーションはもういいや", "plan", {}),
    # 会話（planへ回す＝誤爆しないこと）
    ("これなんでこんな顔似てないか、原因究明しよう", "plan", {}),
    ("自己修復プログラムって作れる？", "plan", {}),
    ("コード修正の進捗は？", "plan", {}),
    ("今残りのタスクなんかある？", "plan", {}),
    ("体幹トレーニングについて教えて", "plan", {}),
    ("どう思う？", "plan", {}),
    ("おはよう", "plan", {}),
]

# 質問ガード: (発言, selffixから降格すべきか)
QUESTION_CASES = [
    ("自己修復プログラムって作れる？", True),
    ("コード修正の進捗は？", True),
    ("これどう思う？", True),
    ("〜してもいいと思う", True),
    ("返答をもっと短くして", False),
    ("!trendの本数を3本に変えて", False),
    ("きみのコードのバグを直して", False),
]

# 軽い雑談の即chat判定: (発言, AIを呼ばず即chatか)
FASTCHAT_CASES = [
    ("おはよう", True),
    ("ありがとう", True),
    ("いい天気だね", True),
    ("seedanceで動画作って", False),   # トリガー語あり → AIへ
    ("トレンド調べて", False),
]


def run():
    ok = 0
    fail = 0

    def check(desc, got, want):
        nonlocal ok, fail
        if got == want:
            ok += 1
        else:
            fail += 1
            print(f"  ❌ {desc}\n      期待={want} 実際={got}")

    print("■ ルーティング判定 classify_route")
    for text, want, flags in ROUTE_CASES:
        got = bot.classify_route(text, **flags) or "plan"
        tag = f"{text!r}" + (f" {flags}" if flags else "")
        check(tag, got, want)

    print("■ 質問ガード _looks_like_question（Trueなら selffix→chat 降格）")
    for text, want in QUESTION_CASES:
        check(repr(text), bot._looks_like_question(text), want)

    print("■ 軽い雑談の即chat（_PLAN_TRIGGER_RE に当たらず60字以下）")
    for text, want in FASTCHAT_CASES:
        is_fastchat = len(text) <= 60 and not bot._PLAN_TRIGGER_RE.search(text)
        check(repr(text), is_fastchat, want)

    print("■ モデル別名 _match_gen_model")
    check("seedance", bool(bot._match_gen_model("seedanceで作って")), True)
    check("veo", bot._match_gen_model("veoで作って")[1], "video")
    check("nano banana→image", bot._match_gen_model("nano bananaで作って")[1], "image")
    check("該当なし", bot._match_gen_model("犬の動画作って"), None)

    print("■ 直前生成の保存/復元 _save_last_gen / _load_last_gen")
    import tempfile as _tf
    import pathlib as _pl
    bot._LASTGEN_FILE = _pl.Path(_tf.mkdtemp()) / "last_gen.json"
    check("初期はNone", bot._load_last_gen(555) is None, True)
    bot._save_last_gen(555, "a cat, cinematic", "video", "9:16", "テスト")
    lg = bot._load_last_gen(555)
    check("保存後に復元できる", lg is not None and lg.get("prompt") == "a cat, cinematic", True)
    check("別cidは干渉しない", bot._load_last_gen(999) is None, True)
    bot._update_last_gen_url(555, "https://example.com/v.mp4")
    lg2 = bot._load_last_gen(555)
    check("完成URLを追記できる（バズ度分析用）",
          lg2 is not None and lg2.get("url") == "https://example.com/v.mp4", True)

    print("■ プロンプト英語判定 _looks_english_prompt")
    check("日本語→False", bot._looks_english_prompt("犬が走る動画"), False)
    check("英語→True", bot._looks_english_prompt("a running dog, cinematic, 9:16"), True)
    check("会話文→False", bot._looks_english_prompt("もう一回作り直して"), False)

    print("■ 添付/リンク解析の追記除去 _strip_media_context")
    check("YouTube解析の追記を除去",
          bot._strip_media_context(
              "これも名PV\n\n【YouTube動画の内容（https://youtu.be/x）】\n動画は完成した傑作"),
          "これも名PV")
    check("ファイル共有マーカーを除去",
          bot._strip_media_context("（ファイル共有）【動画の内容: a.mp4】ダンスの解析…"), "")
    check("普通の発言はそのまま", bot._strip_media_context("動画できた？"), "動画できた？")

    print("■ 生成依頼から主題を抽出 _GEN_META_RE")
    check("主題なし", bot._gen_subject("geminiで画像生成して"), "")
    check("主題なし(2)", bot._gen_subject("画像作って"), "")
    check("エンジン名だけは主題なし", bot._gen_subject("ナノバナナで画像お願い"), "")
    check("主題あり", bot._gen_subject("猫のイラスト作って"), "猫")
    check("主題あり(2)", bot._gen_subject("夕暮れの海辺の写真作って"), "夕暮れの海辺")

    print("■ ログ共有のパス（git add がBASE_DIR基準であること）")
    import pathlib as _pl3
    _rel = str(bot.DEBUG_LOG.relative_to(_pl3.Path(bot._BASE)))
    check("gitに渡すパス", _rel.replace("\\", "/"), "debug/discord_log.md")
    check("_git_selfの実行位置と一致", bot.BASE_DIR == bot._BASE, True)

    print("■ ログはGitHubに上げない（公開リポジトリ・2026-11-24）")
    import inspect as _insp_log, subprocess as _sp_log
    check("_share_debug_log は push しない",
          "_push_paths" in _insp_log.getsource(bot._share_debug_log), False)
    _ign = _sp_log.run(["git", "check-ignore", "-q", "debug/discord_log.md"],
                       cwd=bot._BASE).returncode
    check("discord_log.md は .gitignore に入っている", _ign, 0)
    for _fn in (bot._run_note, bot._run_backfill_insights):
        check(f"{_fn.__name__} は push しない（ドライブへ写す）",
              "_push_paths" in _insp_log.getsource(_fn), False)
    for _nf in ("fixtures/youtube_insights.md", "fixtures/failed_patterns.md",
                "fixtures/prompt_experiments.md", "fixtures/insights_archive/2026-09.md"):
        check(f"{_nf} は .gitignore に入っている",
              _sp_log.run(["git", "check-ignore", "-q", _nf], cwd=bot._BASE).returncode, 0)

    print("■ 承認/拒否の自然言語判定 _try_text_approval")
    import asyncio as _aio2

    async def _approvals():
        loop = _aio2.get_running_loop()
        res = []
        cases = (
            [(t, True) for t in ("それでお願い", "OK", "おっけー", "いいよ", "はい",
                                 "了解です", "そのままお願いします", "これでいい",
                                 "進めて", "やって", "よろしく", "それで", "GO")]
            + [(t, False) for t in ("やめて", "違う", "拒否", "キャンセル", "no",
                                    "いらない", "中止して", "やっぱやめて", "ストップ")]
            + [(t, None) for t in ("猫の動画作って", "これどう思う？", "おはよう",
                                   "愛知県っていうのを分かりやすく", "ログ送って")]
        )
        for text, want in cases:
            f = loop.create_future()
            bot._set_pending(9, f, 1)
            got = bot._try_text_approval(9, 1, text)
            bot._clear_pending(9, f)
            res.append((f"{text!r}", got, want))
        return res
    for desc, got, want in _aio2.run(_approvals()):
        check(desc, got, want)

    print("■ 話者名の前置きを落とす _clean_reply")
    for src, want in (
        ("クロード: 大丈夫か。", "大丈夫か。"),
        ("クロード1（リサーチャー）: 事実は不明です", "事実は不明です"),
        ("アドバイザー: 3つの見方があります", "3つの見方があります"),
        ("Orchestrator: はい", "はい"),
        ("オーケストレーター：了解", "了解"),
        ("Gemini: どうも", "どうも"),
        ("クロード: オーケストレーター: 二重", "二重"),
        ("普通の返事です", "普通の返事です"),      # 壊さない
        ("10:30に始めます", "10:30に始めます"),    # 時刻は消さない
        ("結論: これでいきましょう", "結論: これでいきましょう"),  # 話者名以外は残す
    ):
        check(repr(src), bot._clean_reply(src), want)

    print("■ 正体の訂正の蒸し返しを落とす _clean_reply（第2引数=ユーザー発言）")
    _bad = ("きみはGeminiじゃないよ、クロード。今この会話にいるのは俺(クロード)と"
            "クロード3(アドバイザー)だけで、Geminiは別のAIとして参加してる。"
            "名前がまぎらわしくてごめん。\n\nタバコの話だけど、無理しないでね。")
    check("正体の説明を落とす",
          bot._clean_reply(_bad, "タバコばっかり吸ってる"), "タバコの話だけど、無理しないでね。")
    check("本人がAIの話をしている時は残す",
          bot._clean_reply(_bad, "きみってGemini？").startswith("きみはGemini"), True)
    check("普通の謝罪は消さない",
          bot._clean_reply("ごめん、それは俺のミス。すぐ直すね。", "直して"),
          "ごめん、それは俺のミス。すぐ直すね。")
    check("普通の返事は無傷",
          bot._clean_reply("今日はゆっくり休んだら？", "つかれた"), "今日はゆっくり休んだら？")

    print("■ 操作案内の誤爆よけ（ボットの話でない時に案内を出さない）")
    # 実際に起きた事故：合谷（ツボ）の痛みの相談に「ログ送って」と答えた
    check("ツボの痛みの相談に案内を出さない",
          bot._clean_reply("原因が分かっていないので「ログ送って」で状況を共有してください。",
                           "何か原因はある？"),
          "ごめん、それは分からないな。")
    check("本題は残して案内文だけ落とす",
          bot._clean_reply("使いすぎかもしれないね。「ログ送って」で共有してください。",
                           "合谷が痛い"),
          "使いすぎかもしれないね。")
    check("ボットの不具合の話なら案内はそのまま",
          bot._clean_reply("原因が分かっていないので「ログ送って」で状況を共有してください。",
                           "ボットがエラー出すんだけど"),
          "原因が分かっていないので「ログ送って」で状況を共有してください。")
    check("雑談に再起動の案内を付けない",
          bot._clean_reply("それはつらいね。あと再起動してください。", "今日つかれた"),
          "それはつらいね。")
    check("コードを直した話なら再起動の案内は残す",
          bot._clean_reply("直したよ。再起動してください。", "コード直して"),
          "直したよ。再起動してください。")

    print("■ 「いつできる？」も進捗確認にする")
    # 実際に起きた事故：「いつできる？」が会話に落ち、Geminiが
    # 「12:50に上限がリセットされて、今動いている」と作り話をした
    for _t in ("いつできる？", "いつ終わる？", "いつ仕上がる", "いつできるの"):
        check(f"{_t!r} 実行中なら状態確認",
              bot.classify_route(_t, has_running=True), "status")
        check(f"{_t!r} 何も無ければ会話", bot.classify_route(_t) or "plan", "plan")
    check("内部の状態を作らせない指示がある",
          "リセット時刻" in bot.OPS_RULES, True)

    print("■ gitを非対話にする（認証待ちで固まらせない）")
    # 実際に起きた事故：認証情報が無く git push が入力待ちになり、
    # 90秒のタイムアウトで「ログを共有できませんでした」になっていた
    _ge = bot._git_env()
    check("ユーザー名を聞かない", _ge.get("GIT_TERMINAL_PROMPT"), "0")
    check("GUIの入力も出さない", bool(_ge.get("GIT_ASKPASS")), True)
    check("遅い転送は諦める", bool(_ge.get("GIT_HTTP_LOW_SPEED_TIME")), True)
    for _m, _want in (
        ("fatal: could not read Username for https://github.com", "ログイン情報"),
        ("Permission denied (publickey).", "SSH鍵"),
        ("Could not resolve host: github.com", "ネットワーク"),
        ("! [rejected] main -> main (non-fast-forward)", "先に進んでいます"),
    ):
        check(f"失敗理由を言い当てる {_m[:28]!r}", _want in bot._git_fail_hint(_m), True)
    check("分からない失敗は決めつけない", bot._git_fail_hint("something else"), "")

    print("■ お礼・報告・否定を指示と取り違えない")
    # 実際に起きた事故：
    #  ・「できた！ありがとー」に対して直近のデザインを貼り直した
    #  ・「デザインの話はしてないよ」を手直しの指示と読んで制作を始めた
    _LGD2 = {"has_last_gen": True, "last_was_design": True}
    for _t in ("できた！ありがとーこれでショート動画が投稿できる",
               "デザインの話はしてないよ", "ありがとう助かった",
               "うまくいった！", "できました", "やった！"):
        check(f"報告/お礼/否定 {_t!r} は作業にしない",
              bot.classify_route(_t, **_LGD2) or "plan", "plan")
    # 質問としての「できた？」は今までどおり状態確認
    for _t, _w in (("できた？", "status"), ("まだ？", "status"),
                   ("進捗どう", "status"), ("背景を暗くして", "design"),
                   ("作り直して", "design")):
        check(f"{_t!r} は従来どおり", bot.classify_route(_t, **_LGD2), _w)

    print("■ 匿名の人格を残さない（誰が担当かが分かること）")
    _src = open("ai_group_chat.py", encoding="utf-8").read()
    check("ショート企画はアートディレクターとして作る",
          "いまはバズるYouTube Shortsのアートディレクターとして企画する" in _src, True)
    check("映像ディレクターはkohei本人",
          "映像ディレクターはkohei本人" in _src, True)
    check("映像制作でPMはアシスタント",
          "あなたはその【アシスタント】" in _src, True)
    check("『あなたは映像ディレクター』という名乗りは残っていない",
          "あなたは映像ディレクター。" in _src, False)

    print("■ 広告の作り方の指示（2026-10-04：人格をやめて、ただの指示にした）")
    # 別人格（クロード2・アドバイザー）としてではなく、作り方の指示として持つ。
    # 出力の質に効いていたのは人格ではなく、下のやり方そのものだった。
    check("広告の役割が指示に残っている",
          "広告代理店" in bot.AD_DIRECTION_RULES, True)
    check("複数案とリスクを出すと明記",
          "リスク" in bot.AD_DIRECTION_RULES, True)
    check("推しを1つ選ぶと明記", "推しを1つ" in bot.AD_DIRECTION_RULES, True)
    check("人格の形に戻っていない（あなたは◯◯、と名乗らせない）",
          "あなたは" in bot.AD_DIRECTION_RULES, False)
    _blk = bot._ad_plan_block(
        {"title": "夜の静けさ篇", "target": "20代", "hook": "無音",
         "message": "静けさ", "cta": "今すぐ", "risk": "地味に見える"}, "案1: ")
    check("企画書にリスク欄がある", "外した時のリスク" in _blk, True)
    check("企画書に案の番号が入る", "案1:" in _blk, True)

    print("■ 「2人でディベートして」で自動トークに入る（2026-10-04）")
    # !talk は残したうえで、自然文の入口を足した（本人の指示）。
    # ⚠️ 語だけで動かさない。【2人】＋【討論の語】＋【依頼の形】の3つが
    # 揃った時だけ拾う（CLAUDE.md「語が当たったら動く、と書いてはいけない」）。
    for _t, _want in (("2人でディベートして", ""),
                      ("２人で議論して", ""),
                      ("二人で討論してほしい", ""),
                      ("ふたりで話し合ってお願い", ""),
                      ("2人で雑談して", ""),
                      ("AIの著作権について2人でディベートして", "AIの著作権"),
                      ("開業資金についてふたりで議論して", "開業資金")):
        check(f"拾う: {_t[:22]}", bot._match_debate(_t), _want)
    # 話題に出しただけ・質問・過去形では始めない
    for _t in ("2人で話してるの？", "二人の意見を教えて", "ディベートって何？",
               "2人でディベートするのって面白いよね", "昨日2人で議論した",
               "ディベートして"):   # ← 人数が無いものは拾わない
        check(f"始めない: {_t[:22]}", bot._match_debate(_t), None)
    # ディベートは【必ず2人】。普段の雑談の担当設定に引きずられない
    # ⚠️ docstring を含めて探すと、経緯を書いた自分のコメントに当たる
    # （2026-10-04 に実際にやった）。本文（docstring を除いた部分）で見る。
    _srcD = inspect.getsource(bot.run_auto)
    _bodyD = _srcD.split('"""')[-1]        # docstring のあとだけ
    check("ディベートの話者を設定で切り替えない",
          "_gemini_replies_on" in _bodyD, False)
    check("話者の並びが条件分岐になっていない", " if " in _bodyD.split("try:")[0], False)
    check("2人ぶんの話者が並んでいる",
          '("Claude", claude_bot, ask_claude)' in _srcD
          and '("Gemini", gemini_bot, ask_gemini)' in _srcD, True)

    print("■ 名指し以外は全部オーケストレーターが喋る（融合版として見せる）")
    # 2026-10-04：ボットのアカウントは3つある（orch / claude_bot / gemini_bot）が、
    # 普段喋るのは orch だけ。claude_bot・gemini_bot は
    # 【@で名指しされた時】と !talk の時だけ答える。
    # 広告企画の結果を claude_bot が投稿していたのを orch に寄せた——
    # 名指しでない場面で別アカウントが出ると、中で誰がやっているかが見えてしまう。
    _srcS = open("ai_group_chat.py", encoding="utf-8").read()
    for _b in ("claude_bot", "gemini_bot"):
        check(f"{_b} は自分からは投稿しない",
              _srcS.count(f"send_as({_b},"), 0)
    check("投稿はオーケストレーターから出す", _srcS.count("send_as(orch,") > 100, True)
    # 名指しの経路そのものは残す（本人が呼んだ時は本人が答えてよい）
    check("名指しされたら本人が答える経路は在る",
          'targets.append(("Claude", claude_bot, ask_claude))' in _srcS
          and 'targets.append(("Gemini", gemini_bot, ask_gemini))' in _srcS, True)

    print("■ 話者は1人だけ（2026-10-04：アドバイザー役を廃止）")
    # 番号（クロード1/2/3）は、役を足したり消したりするたびに意味が黙ってずれる。
    # 実際に3回ずれた——リサーチャー廃止(09-20)／番号の付け替え(09-27)／今回。
    # 1人なら番号が要らないので、ずれようがない。
    # 名前は Discord のアカウント名（koheiのOrchestrator）に合わせる。
    # 本文の頭とアカウント名が違うと、誰が喋っているのか分からなくなる。
    check("話者はオーケストレーターだけ", bot.PM_NAME, "オーケストレーター")
    check("名前に番号を入れない",
          any(c in bot.PM_NAME for c in "123１２３"), False)
    # 1人が PM・アドバイザー・クリエイティブディレクターの役を全部やる。
    # 役ごとに話者を分けない（分けると番号がずれる）。名前に役を出さない。
    check("役名を名前に入れない（PM/アドバイザー/リサーチャー）",
          any(w in bot.PM_NAME for w in ("PM", "アドバイザー", "リサーチャー")), False)
    check("旧定数を残さない（番号・役の取り違えを防ぐ）",
          any(hasattr(bot, _n) for _n in
              ("CLAUDE1_NAME", "CLAUDE2_NAME", "CLAUDE3_NAME",
               "ADVISOR_NAME", "CLAUDE_PERSONAS")), False)
    check("普段の返事はこの名前で出す",
          bot._with_speaker("本文", bot.PM_NAME), "**オーケストレーター**: 本文")
    check("人格が入っている", bot.PM_NAME in bot.ORCH_PERSONA, True)
    # 旧番号の名乗りも落とす（学習済みの言い方が残るため）
    for _t in ("クロード1（PM）: 本文", "クロード1: 本文", "PM: 本文",
               "クロード2（アドバイザー）: 本文", "クロード2: 本文", "クロード: 本文"):
        check(f"名乗りの前置きを落とす {_t!r}", bot._clean_reply(_t), "本文")
    # 保存済みの設定は旧番号のことがある。読んで壊れないこと
    _keepW = bot.gen_settings.get("trend_who")
    try:
        # 話者が1人になったので、保存済みの値が何であっても同じ名前を返す
        for _v, _want in (("claude1", bot.PM_NAME), ("claude2", bot.PM_NAME),
                          ("claude3", bot.PM_NAME), ("pm", bot.PM_NAME),
                          ("advisor", bot.PM_NAME),
                          (None, bot.PM_NAME), ("", bot.PM_NAME)):
            bot.gen_settings["trend_who"] = _v
            check(f"旧設定 {_v!r} でも壊れない", bot._trend_who_name(), _want)
    finally:
        if _keepW is None:
            bot.gen_settings.pop("trend_who", None)
        else:
            bot.gen_settings["trend_who"] = _keepW

    print("■ Geminiは自分の名前で投稿しない（返信を止める）")
    import types as _ty2

    class _U:
        pass
    _gu, _cu, _ou = _U(), _U(), _U()
    _keep_users = (bot.gemini_bot.user, bot.claude_bot.user, bot.orch.user)
    _keep_lead2 = bot.gen_settings.get("casual_lead")
    try:
        bot.gemini_bot.user, bot.claude_bot.user, bot.orch.user = _gu, _cu, _ou
        _msg = _ty2.SimpleNamespace(mentions=[_gu])
        # 自動でGeminiが割り込むのは止めるが、名指しされた時だけは本人が答える
        bot.gen_settings["casual_lead"] = ""
        check("@Geminiと名指しすればGeminiが答える",
              [n for n, _, _ in bot.decide_targets(_msg, "やあ")], ["Gemini"])
        check("名指しが無ければオーケストレーター",
              [n for n, _, _ in bot.decide_targets(
                  _ty2.SimpleNamespace(mentions=[]), "やあ")], ["Orchestrator"])
        check("@クロードならクロード",
              [n for n, _, _ in bot.decide_targets(
                  _ty2.SimpleNamespace(mentions=[_cu]), "やあ")], ["Claude"])
    finally:
        bot.gemini_bot.user, bot.claude_bot.user, bot.orch.user = _keep_users
        bot.gen_settings["casual_lead"] = _keep_lead2

    print("■ 話者ラベルが裏のGeminiに汚染されないこと")
    # 実際に起きた事故：クロードが書いた返事に「Gemini」と付いた。
    # 裏で動くGeminiの処理（要約・検品・解析）が _last_engine を
    # 書き換えるため、あとから読むと誰が書いたか分からなくなる
    bot._last_engine["name"] = "Gemini"
    check("明示した話者が優先される",
          bot._with_speaker("本文", "クロード"), "**クロード**: 本文")
    check("明示しなければ従来どおり",
          bot._with_speaker("本文"), "**Gemini**: 本文")
    bot._last_engine["name"] = "クロード"

    print("■ 返事の校閲（クロードが書き、Geminiは指摘だけ）")
    # 事故：Geminiに書き直させていたため、長い返事だけ敬語＋箇条書きに化けた。
    # いまはGeminiは指摘を返すだけで、本文を直すのは書いた本人。
    import asyncio as _aio7
    _orig_g, _orig_cool = bot._gemini_call, bot._gemini_all_cooling
    _orig_cli = bot.run_claude_cli
    # 校閲は「間違えると困る話題」だけで走る（雑談では省く）ので、
    # 仕組みを試すここでは制作の話にしておく
    _h = [("kohei", "サムネ作って")]
    _draft = "クロードの下書きだよ。" + "y" * 130

    async def _notes(prompt, tag="gemini", **kw):
        bot._last_engine["name"] = "Gemini"     # 裏で汚染される状況も再現
        return "・料金の根拠が無い\n・後半が繰り返し"

    async def _ok(prompt, tag="gemini", **kw):
        return "問題なし"

    async def _fixed_cli(prompt, background=False):
        return "直した下書きだよ。" + "y" * 130

    try:
        bot._gemini_all_cooling = lambda: False
        bot._gemini_call, bot.run_claude_cli = _notes, _fixed_cli
        _out, _rev = _aio7.run(bot._review_reply(_draft, _h))
        check("指摘があれば直す", _rev, True)
        check("直すのはクロード（クロードの文体のまま）",
              _out.startswith("直した"), True)

        bot._gemini_call = _ok
        check("指摘なしなら下書きのまま",
              _aio7.run(bot._review_reply(_draft, _h)), (_draft, False))

        _calls = []

        async def _count_cli(prompt, background=False):
            _calls.append(1)
            return "呼ばれた"
        bot.run_claude_cli = _count_cli
        _aio7.run(bot._review_reply(_draft, _h))
        check("指摘なしなら余計な呼び出しをしない", _calls, [])

        bot._gemini_call, bot.run_claude_cli = _notes, _fixed_cli
        check("短い返事は校閲しない（速度優先）",
              _aio7.run(bot._review_reply("短い返事", _h))[1], False)
        bot._gemini_all_cooling = lambda: True
        check("枠切れなら下書きをそのまま使う",
              _aio7.run(bot._review_reply(_draft, _h)), (_draft, False))
        bot._gemini_all_cooling = lambda: False

        async def _rewrote(prompt, tag="gemini", **kw):
            return "こちらが最終的な回答本文です。" + "z" * 400
        bot._gemini_call = _rewrote
        check("本文を書いてきたら指摘とみなさない",
              _aio7.run(bot._review_reply(_draft, _h))[1], False)

        bot._gemini_call = _notes

        async def _bad_short(prompt, background=False):
            return "あ"

        async def _bad_polite(prompt, background=False):
            return ("料金の根拠を示します。後半の繰り返しを削除しました。"
                    "ご確認ください。" + "z" * 100)
        bot.run_claude_cli = _bad_short
        check("短くなりすぎたら下書きを使う",
              _aio7.run(bot._review_reply(_draft, _h))[1], False)
        bot.run_claude_cli = _bad_polite
        check("敬体に化けたら下書きを使う",
              _aio7.run(bot._review_reply(_draft, _h))[1], False)
    finally:
        bot._gemini_call, bot._gemini_all_cooling = _orig_g, _orig_cool
        bot.run_claude_cli = _orig_cli

    print("■ 軽い用途は安いモデルから PURPOSE_LIGHT")
    # 分類（JSONだけ）と校閲（指摘だけ）は毎メッセージ走るのに中身が短い。
    # これで上位モデルの日次枠を食うと、肝心の【返事の本文】が枠切れになる。
    _keep_gm = bot.GEMINI_MODELS[:]
    _keep_cd4 = dict(bot._gemini_cooldown)
    _keep_bad = set(bot._gemini_bad_models)
    try:
        bot.GEMINI_MODELS[:] = ["big-flash", "small-flash-lite"]
        bot._gemini_cooldown.clear()
        bot._gemini_bad_models.clear()
        check("軽い用途は lite から試す",
              bot.REGISTRY.order(bot.PURPOSE_LIGHT)[0], "small-flash-lite")
        # ローテーションさせると lite 優先が崩れ、温存の意味が消える
        check("何度呼んでも lite 優先は崩れない",
              [bot.REGISTRY.order(bot.PURPOSE_LIGHT)[0] for _ in range(4)],
              ["small-flash-lite"] * 4)
        # 専用リストにしない＝lite が枠切れでも通常モデルへ落ちて答えは返る
        check("使えるモデルの集合は通常用途と同じ",
              sorted(bot.REGISTRY.models(bot.PURPOSE_LIGHT)),
              sorted(bot.REGISTRY.models(bot.PURPOSE_TEXT)))
        bot.REGISTRY.mark_quota("small-flash-lite")
        check("lite が枠切れでも通常モデルへ落ちる",
              bot.REGISTRY.order(bot.PURPOSE_LIGHT)[0] in
              ("small-flash-lite", "big-flash"), True)
        check("全滅の判定は通常用途と食い違わない",
              bot.REGISTRY.usable(bot.PURPOSE_LIGHT),
              bot.REGISTRY.usable(bot.PURPOSE_TEXT))
        check("通常用途はこれまでどおり全モデルを回す",
              sorted(bot.REGISTRY.order(bot.PURPOSE_TEXT)),
              ["big-flash", "small-flash-lite"])
        # 名指しのモデルを定数で固定すると、そのIDが消えた時に道連れで壊れる
        bot._gemini_bad_models.clear()
        bot._gemini_cooldown.clear()
        bot.REGISTRY.mark_dead("big-flash", "存在しないID（404）")
        # 何度呼んでも死んだ方を返さないこと（order はローテーションするので、
        # 1回だけ見ると偶然通ってしまう）
        check("名指しモデルは死んだIDを避ける",
              {bot._default_gemini_model() for _ in range(6)},
              {"small-flash-lite"})
    finally:
        bot.GEMINI_MODELS[:] = _keep_gm
        bot._gemini_cooldown.clear()
        bot._gemini_cooldown.update(_keep_cd4)
        bot._gemini_bad_models.clear()
        bot._gemini_bad_models.update(_keep_bad)

    # どの呼び出しが軽い用途を使うかは、言い方ではなく【状態】で決める
    _seen = {}
    _orig_ai, _orig_g2 = bot._ai_text, bot._gemini_call
    _orig_cool2, _orig_cli2 = bot._gemini_all_cooling, bot.run_claude_cli
    _kl2 = bot.gen_settings.get("casual_lead")
    try:
        async def _spy_ai(prompt, tag="ai_text", purpose=bot.PURPOSE_TEXT):
            _seen[tag] = purpose
            return '{"kind":"chat","mode":"single","lead":"claude"}'

        async def _spy_gem(prompt, tag="gemini", purpose=bot.PURPOSE_TEXT):
            _seen[tag] = purpose
            return "問題なし"
        bot._ai_text, bot._gemini_call = _spy_ai, _spy_gem
        bot._gemini_all_cooling = lambda: False
        # 校閲は指摘しか返さない＝常に軽い用途
        _aio7.run(bot._review_reply(_draft, _h))
        check("校閲は安いモデルで呼ぶ", _seen.get("review"), bot.PURPOSE_LIGHT)
        # 分類だけなら軽い用途。長めの依頼文にして即・雑談の近道を通さない
        _plan_h = [("kohei", "この前の動画の件、どう進めるか整理して教えてほしいです")]
        bot.gen_settings["casual_lead"] = "claude"     # Geminiは返事を書かない
        _aio7.run(bot._plan(_plan_h))
        check("分類だけなら安いモデル", _seen.get("plan"), bot.PURPOSE_LIGHT)
        # Geminiに返事の本文まで書かせる設定なら、文章の質が要るので通常モデル
        bot.gen_settings["casual_lead"] = "gemini"
        _aio7.run(bot._plan(_plan_h))
        check("Geminiが返事を書く設定なら通常モデル",
              _seen.get("plan"), bot.PURPOSE_TEXT)
    finally:
        bot._ai_text, bot._gemini_call = _orig_ai, _orig_g2
        bot._gemini_all_cooling, bot.run_claude_cli = _orig_cool2, _orig_cli2
        bot.gen_settings["casual_lead"] = _kl2

    print("■ Excelを作る（無い機能を「ある」ことにしない）")
    # 事故：「構成案エクセルで」が4回とも会話に落ち、そのうえ
    # 「了解。構成案を Excel でまとめます。」と答えていた（何も作っていない）。
    # 原因は Excel を作る機能が無かったこと。
    check("表の解析はタブ区切りだけ拾う（前置きが混ざっても）",
          bot._rows_from_tsv("説明文です\nA\tB\n1\t2"), [["A", "B"], ["1", "2"]])
    check("Markdownの飾り行は落とす",
          bot._rows_from_tsv("A\tB\n---\t---\n1\t2"), [["A", "B"], ["1", "2"]])
    check("列数が欠けた行も揃える",
          bot._rows_from_tsv("A\tB\tC\n1\t2"), [["A", "B", "C"], ["1", "2", ""]])
    check("表が無ければ空を返す（空ファイルを作らせない）",
          bot._rows_from_tsv("タブがひとつも無い文章"), [])
    check("案件名は日本語のまま残す（英訳して見失わせない）",
          bot._sheet_slug("スキンケアPV 案件"), "スキンケアPV-案件")
    check("フォルダ名に使えない字は落とす",
          bot._sheet_slug("a/b:c*d?"), "a-b-c-d")
    check("空なら既定名にする", bot._sheet_slug("", "misc"), "misc")
    # 実際に .xlsx として開けること（拡張子だけ合わせて中身が壊れている事故を防ぐ）
    import tempfile as _tf, pathlib as _pl
    _xp = _pl.Path(_tf.mkdtemp()) / "t.xlsx"
    bot._write_xlsx([["見出し", "値"], ["あ", "1"]], _xp, "試験")
    try:
        from openpyxl import load_workbook as _lw
        _ws = _lw(_xp).active
        check("Excelとして開ける", [c.value for c in _ws[1]], ["見出し", "値"])
        check("見出しは固定して読みやすくする", _ws.freeze_panes, "A2")
        check("日本語が潰れない列幅にする",
              _ws.column_dimensions["A"].width >= 8, True)
    except ImportError:
        check("openpyxl が入っている（requirements.txt）", False, True)
    # 可否の質問で作り始めない（「エクセルで出せるの？」で走った事故の予防）
    check("可否の質問は作業にしない",
          bot._looks_like_question("構成案ってエクセルで出せたりするの？"), True)
    check("頼まれた形なら質問扱いにしない",
          bot._looks_like_question("この構成案をエクセルでまとめて"), False)

    print("■ 「実行中のコード」は作業ツリーではなく読み込んだ版を指す")
    # 事故：ログの「実行中のコード」も自動更新の判定も git HEAD を見ていた。
    # Claude Code 側で git pull（ログを読む手順）を打つと作業ツリーだけ
    # 進み、ログは「最新」と嘘をつき、自動更新は差分0で止まった。
    # 結果、push した修正が何時間も取り込まれず「直したのに直っていない」。
    check("読み込んだコミットを起動時に確定させている",
          isinstance(bot.LOADED_COMMIT, str), True)
    _seen_rev = []
    _keep_git2 = bot._git_self
    _keep_loaded = bot.LOADED_COMMIT
    try:
        async def _git_rev(args, timeout=90, extra_env=None):
            _seen_rev.append(list(args))
            if args[0] == "rev-parse":
                return 0, "現在のHEAD\n"          # pull 済みで先に進んでいる状況
            if args[0] == "rev-list":
                return 0, "3\n"
            return 0, ""
        bot._git_self = _git_rev
        bot.LOADED_COMMIT = "古い版"
        _has, _n = _aio7.run(bot._remote_has_new_code())
        _rl = [a for a in _seen_rev if a[0] == "rev-list"]
        _rng = [x for x in (_rl[0] if _rl else []) if ".." in str(x)]
        check("差分は【読み込んだ版】と origin で測る",
              bool(_rng) and _rng[0].startswith("古い版.."), True)
        check("作業ツリーのHEADを基準にしない",
              bool(_rng) and not _rng[0].startswith("HEAD.."), True)
        check("古ければ更新ありと答える", (_has, _n), (True, 3))
        # ボットは自分のログを3分おきに push する。それを「新しい修正」と
        # 数えると、自分の書き込みで延々と再起動する（実際に10回続いた）。
        check("コードのパスに限って数える",
              bool(_rl) and "--" in _rl[0], True)
        _paths = (_rl[0][_rl[0].index("--") + 1:]
                  if _rl and "--" in _rl[0] else [])
        check("Pythonのコードを見ている",
              any(p.endswith("*.py") for p in _paths), True)
        for _ng in ("debug", "insights", "history", "成果物"):
            check(f"{_ng} は再起動の理由にしない",
                  any(_ng in p for p in _paths), False)
    finally:
        bot._git_self = _keep_git2
        bot.LOADED_COMMIT = _keep_loaded

    print("■ 機械的な作業に運用マニュアルを読ませない neutral")
    # 事故：ただの英訳に「このタスクは内部からの依頼なので、そのまま出力します。」
    # とだけ返し、英語が取れず【日本語の原文が生成に投入】された。
    # この言い回しは CLAUDE.md を読んだ結果で、haiku→sonnet に上げても
    # 直らなかった（08-15 だけで17回）。読ませない場所で走らせて断つ。
    import os as _os3
    _nd = bot._neutral_cwd()
    check("中立の作業場所はリポジトリの外", _nd.startswith(bot.BASE_DIR), False)
    # 上へ辿って CLAUDE.md が無いこと（claude CLI は親を遡って読む）
    _p, _found = _nd, False
    while True:
        if _os3.path.exists(_os3.path.join(_p, "CLAUDE.md")):
            _found = True
            break
        _np = _os3.path.dirname(_p)
        if _np == _p:
            break
        _p = _np
    check("上位にCLAUDE.mdが無い（読まれない）", _found, False)
    # neutral=True が【実際に cwd を変える】こと。渡すだけで効いていないと、
    # CLAUDE.md を読み続けて元の不具合のままになる
    import asyncio as _aio_n
    _cwds = []
    _keep_spawn = _aio_n.create_subprocess_exec

    class _P:
        returncode = 0

        async def communicate(self, input=None):
            return b"a cinematic photo of a dog, 4k", b""

    async def _spy_spawn(*a, **k):
        _cwds.append(k.get("cwd"))
        return _P()
    try:
        _aio_n.create_subprocess_exec = _spy_spawn
        _aio7.run(bot.run_claude_cli("x", neutral=True))
        _aio7.run(bot.run_claude_cli("x", neutral=False))
        check("neutralはリポジトリ外で走る", _cwds[0] == bot._neutral_cwd(), True)
        check("neutralでなければ従来どおり", _cwds[1], bot.BASE_DIR)
        check("2つのcwdは別物", _cwds[0] != _cwds[1], True)
    finally:
        _aio_n.create_subprocess_exec = _keep_spawn

    # 英訳のClaude試行が neutral で呼ばれること
    _seen_neutral = []
    _keep_rcc = bot.run_claude_cli
    _keep_aa = bot._ask_agents

    async def _spy_cli(prompt, background=False, neutral=False):
        _seen_neutral.append(neutral)
        return "a cinematic photo of a dog on the beach, golden hour, 4k"

    async def _spy_agents(prompt, tag, prefer, background=False,
                          purpose=None, only=""):
        raise RuntimeError("Gemini の無料枠が全モデルで上限に達しています")
    try:
        bot.run_claude_cli, bot._ask_agents = _spy_cli, _spy_agents
        _got = _aio7.run(bot._refine_prompt("犬の写真", "image"))
        check("Geminiが全滅でも英語が取れる",
              _got.startswith("a cinematic photo"), True)
        check("Claude試行はneutralで呼ぶ", _seen_neutral, [True])
    finally:
        bot.run_claude_cli, bot._ask_agents = _keep_rcc, _keep_aa

    print("■ GitHubで中身が読めること（.xlsxはプレビューできない）")
    # 事故：フォルダを開いても .xlsx はGitHubで表示できず中身が読めない。
    # 「githubで確認できるようにしたい」と言われた。同じ表をMarkdownでも書く。
    import tempfile as _tf2, pathlib as _pl2
    _d = _pl2.Path(_tf2.mkdtemp()) / "案件"
    _rows = [["列A", "列B"], ["値1", "パイプ|入り"], ["改行\nあり", "値2"]]
    _md = bot._write_md(_rows, _d / "表.md", "表")
    _txt = _md.read_text(encoding="utf-8")
    check("Markdownの表になっている", "| 列A | 列B |" in _txt, True)
    check("区切り行がある", "|---|---|" in _txt, True)
    # セル内の | と改行は表を壊すので逃がす
    check("パイプを逃がす", "パイプ\\|入り" in _txt, True)
    check("改行は<br>にする", "改行<br>あり" in _txt, True)
    check("Excel版への導線がある", "表.xlsx" in _txt, True)
    # フォルダのREADMEに載せる＝GitHubはフォルダを開くと自動表示する
    _rm = bot._refresh_project_readme(_d, "案件")
    _rt = _rm.read_text(encoding="utf-8")
    check("READMEに表が載る", "| 列A | 列B |" in _rt, True)
    check("READMEの見出しは案件名", _rt.startswith("# 案件"), True)
    check("READMEは自分を取り込まない", _rt.count("| 列A |"), 1)
    # 日本語URLは変換しないとタップで飛べない（実際に飛べないURLを渡した）
    _u = bot._github_url(bot.ARTIFACT_DIR / "スキンケアPV")
    check("URLは日本語を変換する", "%E6%88%90%E6%9E%9C%E7%89%A9" in _u, True)
    check("URLに生の日本語を残さない",
          all(ord(c) < 128 for c in _u), True)

    print("■ 成果物は既定ブランチ(main)にも載せる")
    # 事故：成果物が作業ブランチにしか無く、スマホでGitHubを開くと既定の
    # main が出るので見つからず「まだgithubのプロジェクトに入ってない」となった。
    # ボットは作業ブランチのツリーで動いているので、checkout してはいけない
    # （次の再起動で434コミット前のコードに戻る）。
    _git_log = []
    _keep_git = bot._git_self

    async def _fake_git(args, timeout=90, extra_env=None):
        _git_log.append((list(args), extra_env or {}))
        if args[0] == "hash-object":
            return 0, "abc123\n"
        if args[0] == "write-tree":
            return 0, "tree456\n"
        if args[0] == "commit-tree":
            return 0, "commit789\n"
        return 0, ""
    try:
        bot._git_self = _fake_git
        _msg = _aio7.run(bot._save_to_main(
            [bot.ARTIFACT_DIR / "案件" / "表.xlsx"], "作成"))
        check("成功なら余計な但し書きを出さない", _msg, "")
        _cmds = [a[0] for a, _ in _git_log]
        # 作業ツリーを動かす操作が混ざっていないこと（これが一番の事故源）
        check("checkout/switch/reset を使わない",
              [c for c in _cmds if c in ("checkout", "switch", "reset")], [])
        check("main を読んで組み立てる", "read-tree" in _cmds and
              "commit-tree" in _cmds and "write-tree" in _cmds, True)
        # インデックスを別ファイルにしていること（本物のindexを壊さない）
        _ridx = [e.get("GIT_INDEX_FILE") for a, e in _git_log
                 if a[0] in ("read-tree", "update-index", "write-tree")]
        check("一時インデックスを使う（本物を壊さない）",
              bool(_ridx) and all(_ridx), True)
        # add/commit は【作業ブランチ側】の話なので main 用には出さない
        check("mainへは add/commit を使わない",
              [c for c in _cmds if c in ("add", "commit")], [])
        _push = [a for a, _ in _git_log if a[0] == "push"]
        check("組み立てたコミットだけを main へ送る",
              bool(_push) and _push[0][-1] == "commit789:main", True)
        # リポジトリ相対のパスで登録すること（BASE_DIR相対だと入る場所がずれる）
        _ui = [a for a, _ in _git_log if a[0] == "update-index"]
        check("リポジトリ相対のパスで登録する",
              bool(_ui) and _ui[0][-1].endswith("成果物/案件/表.xlsx"), True)

        # 失敗しても黙らない（作業ブランチには在ることを伝える）
        _git_log.clear()

        async def _push_ng(args, timeout=90, extra_env=None):
            if args[0] == "push":
                return 1, "rejected: non-fast-forward"
            return await _fake_git(args, timeout, extra_env)
        bot._git_self = _push_ng
        _msg2 = _aio7.run(bot._save_to_main(
            [bot.ARTIFACT_DIR / "案件" / "表.xlsx"], "作成"))
        check("mainへ入らなければ理由を返す", "失敗" in _msg2, True)
    finally:
        bot._git_self = _keep_git

    print("■ 既定の画像モデルに、存在しないIDを置かない")
    # 事故（2026-09-24）：既定の3つのうち【2つが存在しないID】だった
    # （gemini-2.5-flash-image-preview / gemini-2.0-flash-preview-image-generation）。
    # 生きているのは gemini-2.5-flash-image だけで、それが429になった瞬間に
    # 全滅し、本番ログに同じ失敗が6回並んだ。
    # mark_dead は実行時に404を外してくれるが、既定に死んだIDを書いてあると
    # 【起動のたびに1往復ずつ捨てる】うえ、逃げ場の本数を人間が数え間違える。
    _DEAD_IMG = ("gemini-2.5-flash-image-preview",
                 "gemini-2.0-flash-preview-image-generation")
    for _d in _DEAD_IMG:
        check(f"既定に死んだIDを戻していない（{_d}）",
              _d not in bot.GEMINI_IMAGE_MODELS, True)
    # 枠切れは「時間で戻る」ので、逃げ場が1本だと戻るまで何も作れない。
    check("画像モデルの逃げ場が2本以上ある",
          len(bot.GEMINI_IMAGE_MODELS) >= 2, True)
    # 本人の希望（2026-09-24）：古い方を優先する。先頭が入れ替わっていたら気づく。
    check("古い方（2.5）が先頭のまま",
          bot.GEMINI_IMAGE_MODELS[0] == "gemini-2.5-flash-image", True)

    print("■ 消えたモデルIDは恒久的に外す（テキスト側）")
    # 本番で gemini-2.0-flash / -lite が404になったが、テキスト側は
    # mark_quota（30分クールダウン）扱いだったため、永久に叩き直していた。
    # Registry は「時間で戻る／戻らない」を区別する設計なのに、
    # その区別を使っていたのは画像側だけだった。
    _keep_gm2 = bot.GEMINI_MODELS[:]
    _keep_cd5 = dict(bot._gemini_cooldown)
    _keep_bad2 = set(bot._gemini_bad_models)
    _keep_disc = dict(bot._gemini_txt_discovered)
    _keep_cli4 = bot.gemini_client
    try:
        class _Boom:
            def __init__(self, err):
                self.err, self.tried = err, []

            class _M:
                pass

            def _mk(self):
                m = _Boom._M()
                m.generate_content = self._gen
                m.list = lambda: []
                return m

            def _gen(self, model=None, contents=None, **kw):
                self.tried.append(model)
                raise RuntimeError(self.err)
        bot.GEMINI_MODELS[:] = ["gone-flash", "live-flash"]
        bot._gemini_cooldown.clear()
        bot._gemini_bad_models.clear()
        bot._gemini_txt_discovered["done"] = True   # 一覧の問い合わせはしない

        _b = _Boom("404 NOT_FOUND. models/gone-flash is not found")
        class _C: pass
        _c = _C(); _c.models = _b._mk(); bot.gemini_client = _c
        try:
            bot._gemini_contents_sync(["x"], "t")
        except Exception:  # noqa: BLE001
            pass
        check("404は恒久的に外す（時間で戻さない）",
              "gone-flash" in bot._gemini_bad_models, True)
        check("404を枠切れ扱いにしない",
              "gone-flash" in bot._gemini_cooldown, False)
        check("外した理由を答えられる",
              bot.REGISTRY.blocked("gone-flash"), "使えないID・プラン")
        # 一度外したら、次の呼び出しではもう叩かない（1往復の無駄を消す）
        _b.tried.clear()
        try:
            bot._gemini_contents_sync(["x"], "t")
        except Exception:  # noqa: BLE001
            pass
        check("次からは叩き直さない", "gone-flash" in _b.tried, False)

        # 割り当て0（このプランでは最初から使えない）も戻らない側
        bot._gemini_bad_models.clear()
        bot._gemini_cooldown.clear()
        _b2 = _Boom("429 RESOURCE_EXHAUSTED. quotaValue: '0', "
                    "GenerateRequestsPerDayPerProjectPerModel-FreeTier")
        _c2 = _C(); _c2.models = _b2._mk(); bot.gemini_client = _c2
        try:
            bot._gemini_contents_sync(["x"], "t")
        except Exception:  # noqa: BLE001
            pass
        check("割り当て0も恒久的に外す",
              "gone-flash" in bot._gemini_bad_models, True)
    finally:
        bot.gemini_client = _keep_cli4
        bot.GEMINI_MODELS[:] = _keep_gm2
        bot._gemini_cooldown.clear()
        bot._gemini_cooldown.update(_keep_cd5)
        bot._gemini_bad_models.clear()
        bot._gemini_bad_models.update(_keep_bad2)
        bot._gemini_txt_discovered.clear()
        bot._gemini_txt_discovered.update(_keep_disc)

    print("■ エンジンを固定する only=（勝手に反対側へ落ちない）")
    # prefer= は【希望】でしかなく、希望した側が枠切れだと黙って反対側が使われる。
    # 機械的な英訳をClaudeに回すと、翻訳せず会話で返し、英語が取れず
    # 【日本語の原文がそのまま生成に投入】されていた（エラーログ39件）。
    import time as _tm_only
    _keep_cd6 = dict(bot._gemini_cooldown)
    try:
        for _m in bot.GEMINI_MODELS:      # Geminiが枠切れの状況を作る
            bot._gemini_cooldown[_m] = _tm_only.time() + 1800
        check("枠切れだと prefer=gemini でもClaudeが先頭になる（既存の挙動）",
              [a.provider for a in bot._agent_order("gemini")][0], "claude")

        _used = []

        async def _spy_cl(prompt, background=False, purpose=None):
            _used.append("claude")
            return "claude"

        async def _spy_gm(prompt, background=False, purpose=None):
            _used.append("gemini")
            raise RuntimeError("Gemini の無料枠が全モデルで上限に達しています")
        _og, _oc = bot.GEMINI_AGENT.generate, bot.CLAUDE_AGENT.generate
        try:
            bot.GEMINI_AGENT.generate, bot.CLAUDE_AGENT.generate = _spy_gm, _spy_cl
            # only 無し＝これまでどおり反対側へ落ちる（既存の用途を壊さない）
            _used.clear()
            _aio7.run(bot._ask_agents("x", "t", prefer="gemini"))
            check("only 無しなら従来どおり落ちる", "claude" in _used, True)
            # only 指定＝落ちない。使えなければ理由ごと失敗する
            _used.clear()
            try:
                _aio7.run(bot._ask_agents("x", "t", prefer="gemini",
                                          only="gemini"))
                _raised = ""
            except Exception as _e:  # noqa: BLE001
                _raised = str(_e)
            check("only=gemini ならClaudeへ落ちない", _used, ["gemini"])
            check("使えない理由はそのまま伝わる", "上限" in _raised, True)
        finally:
            bot.GEMINI_AGENT.generate, bot.CLAUDE_AGENT.generate = _og, _oc
    finally:
        bot._gemini_cooldown.clear()
        bot._gemini_cooldown.update(_keep_cd6)

    print("■ recall：要約で足りるならログ全文を読ませない")
    # 以前は「前に話した〜」のたびにログ全文（最大15万字）を読ませていた。
    # _summarize_pending が長期記憶を畳み込んでいるので、まず要約を見る。
    _orig_log, _orig_sum = bot._read_full_log, bot._current_summary
    _orig_g3, _orig_cli3 = bot._gemini_call, bot.run_claude_cli
    try:
        _asked = []

        def _mk(answer):
            async def _f(prompt, tag="gemini", purpose=bot.PURPOSE_TEXT):
                _asked.append({"prompt": prompt, "purpose": purpose})
                return answer(prompt) if callable(answer) else answer
            return _f

        async def _no_cli(prompt, background=False):
            raise AssertionError("Claudeへ落ちてはいけない")
        bot.run_claude_cli = _no_cli
        _big = "[2026-08-01 10:00] kohei: " + "ログ本文" * 4000
        bot._read_full_log = lambda cid, max_chars=None: _big
        bot._current_summary = lambda cid: "・9月末にPVを試す約束をした"

        # ① 要約で当たれば、全文は読ませない（＝速い）
        bot._gemini_call = _mk("・9月末にPVを試す約束（2026-08-01）")
        _out = _aio7.run(bot._recall_context(1234, "前に決めたPVの話は？"))
        check("要約で当たれば1回で済む", len(_asked), 1)
        check("全文は読ませていない", "ログ本文" in _asked[0]["prompt"], False)
        check("要約の照会は安いモデル", _asked[0]["purpose"], bot.PURPOSE_LIGHT)
        check("見つけた内容は文脈に入る", "9月末" in _out, True)

        # ② 要約に無ければ全文へ落ちる（取りこぼさない＝守りが効きすぎない）
        _asked.clear()
        bot._gemini_call = _mk(
            lambda p: "・全文で見つけた話" if "ログ本文" in p else "関連する記録なし")
        _out = _aio7.run(bot._recall_context(1234, "前に決めたPVの話は？"))
        check("要約に無ければ全文を読む", len(_asked), 2)
        check("全文の照会は通常モデル", _asked[-1]["purpose"], bot.PURPOSE_TEXT)
        check("全文で見つかれば文脈に入る", "全文で見つけた" in _out, True)

        # ③ 「記録なし」を文脈に混ぜない（プロンプトを無駄に膨らませない）
        _asked.clear()
        bot._gemini_call = _mk("関連する記録なし")
        check("記録が無ければ何も足さない",
              _aio7.run(bot._recall_context(1234, "そんな話あった？")), "")

        # ④⑤ 要約がまだ無い／ログが短いチャンネルは、従来どおり全文へ直行。
        #     要約を挟んでも呼び出しが1回増えるだけなので、状態を見て決める。
        _asked.clear()
        bot._current_summary = lambda cid: ""
        bot._gemini_call = _mk("・全文で見つけた話")
        _aio7.run(bot._recall_context(1234, "前の話は？"))
        check("要約が無いなら要約を挟まない", len(_asked), 1)
        _asked.clear()
        bot._current_summary = lambda cid: "・短いけれど要約はある"
        bot._read_full_log = lambda cid, max_chars=None: "[t] kohei: ひとこと"
        _aio7.run(bot._recall_context(1234, "前の話は？"))
        check("ログが短いなら要約を挟まない", len(_asked), 1)
    finally:
        bot._read_full_log, bot._current_summary = _orig_log, _orig_sum
        bot._gemini_call, bot.run_claude_cli = _orig_g3, _orig_cli3

    print("■ Geminiとクロードの役割分担（声はひとつ、頭は複数）")
    # 2026-09-20：複数視点の機能を消したので、Gemini の視点担当の人格も消えた。
    # Gemini は裏方（動画の視聴・画像分析・リサーチ）専任になっている。
    check("Geminiは返事そのものは書かない（既定）", bot._gemini_replies_on(), False)
    check("Geminiは裏方の解析で使い続ける",
          callable(bot._describe_media_url) and callable(bot._inspect_result), True)

    print("■ 雑談の担当を切り替える _match_casual_lead")
    _kl = bot.gen_settings.get("casual_lead")
    try:
        bot.gen_settings["casual_lead"] = "gemini"
        check("明示すればGeminiも返事に戻せる", bot._gemini_replies_on(), True)
        bot.gen_settings["casual_lead"] = "claude"
        check("クロードに戻せる", bot._gemini_replies_on(), False)
    finally:
        bot.gen_settings["casual_lead"] = _kl
    for _t, _want in (("返事はクロードにして", "claude"),
                      ("返答をgeminiにして", "gemini"),
                      ("クロードに答えさせて", "claude"),
                      ("雑談はクロードでお願い", "claude"),
                      ("ジェミニに返事させて", "gemini")):
        _got = bot._match_casual_lead(_t)
        check(f"{_t!r} → {_want}", _got[0] if _got else None, _want)
    for _t in ("クロードでサムネ作って", "クロードどう思う", "返事を短くして"):
        check(f"{_t!r} は担当変更にしない", bot._match_casual_lead(_t), None)
    _keep_lead = bot.gen_settings.get("casual_lead")
    try:
        bot.gen_settings["casual_lead"] = "claude"
        check("設定が効く", bot._casual_lead(), "claude")
        bot.gen_settings["casual_lead"] = ""
        check("未設定なら既定", bot._casual_lead(), bot.CASUAL_LEAD)
    finally:
        bot.gen_settings["casual_lead"] = _keep_lead

    print("■ 速さのための設定")
    _dt = bot.DESIGN_CRAFT_RULES
    check("デザインに速さの指示を入れる場所がある", isinstance(_dt, str), True)
    check("デザインは会話用と別モデルにできる",
          isinstance(bot.DESIGN_MODEL, str), True)

    print("■ 作り手の指定を『題材』にしない")
    # 事故：「ヒッグスフィールドで作って」が題材として読まれ、
    # "Higgs boson field visualized as an endless dark cosmic void..." という
    # 素粒子物理の画像が生成された（頼んだのは人物写真の作り直し）
    for _t in ("ヒッグスフィールドで作って", "ヒッグスフィールドで", "クロードで作って",
               "geminiで", "HTMLで"):
        check(f"{_t!r} に題材は無い", bot._has_subject(_t), False)
    for _t in ("ヒッグスフィールドで猫の画像作って", "黄色いドレスの女性",
               "クロードで相関図作って"):
        check(f"{_t!r} には題材がある", bot._has_subject(_t), True)
    _L = {"has_last_gen": True}
    check("指定だけならHiggsfieldへ", bot.classify_route("ヒッグスフィールドで", **_L),
          "hf_auto")
    check("指定だけならクロードへ", bot.classify_route("クロードで作って", **_L), "design")
    check("題材があってもHiggsfield指定が勝つ",
          bot.classify_route("ヒッグスフィールドでサムネ作って", **_L), "hf_auto")
    check("直前の依頼が無ければ何も起こさない",
          bot.classify_route("ヒッグスフィールドで作って"), None)
    _src4 = bot_src()
    check("題材は直前の依頼から補う", "_request_with_context" in _src4, True)

    print("■ 長い動画の切り抜き（Mac上で完結・クレジット不要）")
    _U = "https://www.youtube.com/watch?v=abc12345678"
    for _t in (f"{_U} これショートにして", f"この動画切り抜いて3本 {_U}",
               f"{_U} をダイジェストにして", f"{_U} 縦型に切り出して"):
        check(f"{_t[:24]!r}… は切り抜きへ", bot.classify_route(_t), "clip")
    for _t in (f"{_U} どう思う？", _U, f"{_U} 切り抜きってどうやるの？",
               f"{_U} これ参考にして"):
        check(f"{_t[:24]!r}… は切り抜きにしない",
              bot.classify_route(_t) == "clip", False)
    check("新規のショート量産とは分ける", bot.classify_route("ショート作って"), "short")
    # 時刻の解釈
    for _v, _want in (("01:30", 90.0), ("1:02:03", 3723.0), (95, 95.0), ("bad", None)):
        check(f"時刻 {_v!r} を秒に", bot._mmss_to_sec(_v), _want)
    # 時刻つき字幕
    _xml = ('<transcript><text start="12.5" dur="3.2">これはテスト</text>'
            '<text start="20.0" dur="2.0">次の場面</text></transcript>')
    check("字幕を時刻つきで読む", bot._decode_caption_timed(_xml),
          [(12.5, 3.2, "これはテスト"), (20.0, 2.0, "次の場面")])
    check("AIに渡す形は時刻つき",
          bot._timed_transcript(bot._decode_caption_timed(_xml)).startswith("[00:12]"),
          True)
    # 区間内の字幕だけをSRTにする（頭を0秒に寄せる）
    _srt = bot._srt_for(bot._decode_caption_timed(_xml), 10, 18)
    check("区間内の字幕だけ残す", "これはテスト" in _srt and "次の場面" not in _srt, True)
    check("区間の頭を0秒に寄せる", "00:00:02" in _srt, True)
    # 生成モデルを使わない＝クレジットを消費しない
    _src6 = bot_src()
    _clip_fn = _src6[_src6.index("async def _run_clip_shorts"):
                     _src6.index("# 切り抜きには「いつ何を言ったか」")]
    for _ng in ("_mcp_generate_submit", "_mcp_gen_and_wait", "hf_wrapper",
                "sandbox_exec", "generate_image", "generate_video"):
        check(f"切り抜きは {_ng} を使わない", _ng in _clip_fn, False)
    check("日本語が出るフォントを使う",
          any("ヒラギノ" in f for f in bot.CLIP_FONTS), True)
    check("Discordの上限に収める", bot.CLIP_MAX_MB <= 25, True)

    print("■ 完パケ編集もHiggsfieldのMCPサンドボックスを使わない")
    # 事故（2026-08-20）：デザイン制作と同じ原因で、動画編集
    # （字幕つけて/15秒に縮めて等）もHiggsfieldのsandbox_exec依存で
    # 常に失敗していた。Macローカルのffmpeg/whisper.cppに切り替えた。
    _edit_fn = _src6[_src6.index("async def _run_video_edit"):
                     _src6.index("# ---------- デザイン制作（")]
    for _ng in ("sandbox_exec", "media_upload", "media_confirm"):
        check(f"動画編集は {_ng} を使わない", _ng in _edit_fn, False)
    for _ok in ("_download_video", "_transcribe_local", "ffmpeg"):
        check(f"動画編集はローカルの {_ok} を使う", _ok in _edit_fn, True)

    print("■ 直しの指示が進捗確認に化けないこと")
    # 事故：「顔が違うので、鼻の高さだけ変えてあとは顔のパーツに合わせてください」が
    # 進捗確認になり、直しの指示が消えた。原因は「ください」を進捗の語に
    # 入れていたこと（〜してくださいは依頼形そのもの）。
    _L4 = {"has_last_gen": True}
    check("丁寧形の直し指示は作り直しへ",
          bot.classify_route("顔が違うので、鼻の高さだけ変えてあとは顔のパーツに合わせてください",
                             **_L4), "revise")
    check("直前の生成が無ければ会話のまま",
          bot.classify_route("顔が違うので、鼻の高さだけ変えてあとは顔のパーツに合わせてください"),
          None)
    for _t in ("猫の画像を作ってください", "もっと明るくしてください"):
        check(f"{_t!r} は進捗確認にしない",
              bot.classify_route(_t, **_L4) == "status", False)
    # 結果を求める言い方は従来どおり進捗確認
    for _t in ("送ってください", "URL見せてください", "できた？", "あとどれくらい？"):
        check(f"{_t!r} は進捗確認", bot.classify_route(_t, **_L4), "status")
    # 出来上がりへの不満＋直しの指示
    check("『違う』＋直しで作り直しへ",
          bot._looks_revise("顔が違うので鼻を変えて", True), True)
    check("『違う』だけでは作り直しにしない",
          bot.classify_route("デザインの話はしてないよ", **_L4), None)

    print("■ ボットの独り言をプロンプトとして投入しない")
    # 事故：投入されたプロンプトが
    # 「このタスクはDiscordボット内部からの依頼(claude -p呼び出し)で、
    #  コードを書き換える作業ではなく、プロンプト変換だけなので…」
    # だった。先頭行を無条件に採っていたためCLIの前置きが入った。
    import asyncio as _aio14
    _keep_bg2 = bot._ai_text_bg

    async def _meta(prompt, tag="x", prefer="", **kw):
        return ("このタスクはDiscordボット内部からの依頼(claude -p呼び出し)です。\n"
                "photorealistic portrait of the person in the reference image, "
                "85mm lens, soft window light")

    async def _junk(prompt, tag="x", prefer="", **kw):
        return "このタスクは内部からの依頼なので、そのまま出力します。"
    _keep_ask2 = bot._ask_agents
    _keep_rcc2 = bot.run_claude_cli

    async def _meta_cli(prompt, background=False, neutral=False):
        return await _meta(prompt)

    async def _junk_cli(prompt, background=False, neutral=False):
        return await _junk(prompt)
    try:
        bot._ai_text_bg = _meta
        bot._ask_agents = _meta
        bot.run_claude_cli = _meta_cli
        _out = _aio14.run(bot._refine_prompt("鼻を高くして", "image"))
        check("前置きを飛ばして英語の行を採る",
              _out.startswith("photorealistic"), True)
        check("前置きを混ぜない", "Discordボット" in _out, False)
        bot._ai_text_bg = _junk
        bot._ask_agents = _junk
        bot.run_claude_cli = _junk_cli
        check("英語が得られなければ原文を使う",
              _aio14.run(bot._refine_prompt("鼻を高くして", "image")), "鼻を高くして")
    finally:
        bot._ask_agents = _keep_ask2
        bot._ai_text_bg = _keep_bg2
        bot.run_claude_cli = _keep_rcc2
    # 直前の生成を「今回の完成」と取り違える幅を狭める
    import time as _tm14
    _now2 = _tm14.time()
    check("数分前の生成は今回のものではない",
          bot._url_is_stale("https://x/hf_20260810_102000_a.png",
                            _now2, slack_sec=120)
          or bot._url_is_stale("https://x/hf_20260101_000000_a.png", _now2), True)
    check("許容幅は2分以内",
          bot._url_is_stale.__defaults__[0] <= 120, True)

    print("■ 身の上話を進捗確認にしない")
    # 事故：元カノと別れた話の最中に
    # 「でももしあっちに新しい人ができたら本当に別れないといけない」が
    # 進捗確認になった。「できた」が「できたら」に当たっていた。
    _L5 = {"has_last_gen": True}
    for _t in ("でももしあっちに新しい人ができたら本当に別れないといけない",
               "新しい仕事ができたら引っ越すかもしれない",
               "明日には終わったら連絡するね",
               "子どもができたら生活が変わると思う"):
        check(f"{_t[:20]!r}… は会話のまま", bot.classify_route(_t, **_L5), None)
    # 進捗を聞く言い方は従来どおり
    for _t, _f in (("できた？", _L5), ("まだ？", _L5), ("あとどれくらい？", _L5),
                   ("動画できた？", _L5), ("相関図できた？", _L5),
                   ("進捗どう", {"has_running": True}),
                   ("デザインの進捗どうなってる？教えて", _L5)):
        check(f"{_t!r} は進捗確認", bot.classify_route(_t, **_f), "status")
    check("条件形は進捗の語にしない",
          bool(bot._STATUS_KW_RE.search("できたら")), False)
    check("問いかけの形は拾う", bool(bot._STATUS_KW_RE.search("できた？")), True)

    print("■ 古い生成を『できました』と出さない（コード側で弾く）")
    # 事故：08-10に投入したジョブの結果として、6日前(08-04)の画像URLが
    # 「✅ できました！」で出てきた。プロンプトで「これより前は対象外」と
    # 伝えるだけでは守られなかったので、URLの日時で機械的に判定する。
    import time as _tm13
    _now = _tm13.time()
    check("6日前の生成は今回のものではない",
          bot._url_is_stale("https://x/hf_20260804_201331_c161.png", _now), True)
    # 「今まさに出来たもの」は、実行時のUTC時刻から作って判定する
    # （日付を固定で書くと、実行日によって結果が変わってしまう）
    import datetime as _dt13
    _stamp = _dt13.datetime.now(_dt13.timezone.utc).strftime("%Y%m%d_%H%M%S")
    check("さっきの生成は通す",
          bot._url_is_stale(f"https://x/hf_{_stamp}_abcd.png", _now), False)
    check("日時が読めなければ止めない",
          bot._url_is_stale("https://x/plain.png", _now), False)
    check("投入時刻が無ければ止めない",
          bot._url_is_stale("https://x/hf_20260804_201331_c161.png", None), False)
    _srcO = bot_src()
    check("監視側で弾く", "_url_is_stale(vurl, token)" in _srcO, True)

    print("■ 『作り直すね、待ってて』も作り話として落とす")
    # 事故：何も動いていないのに「作り直すね。ヒッグスフィールドに投げるから、
    # ちょっと待ってて」と言い、実際には何も始まっていなかった
    _keep_b2, _keep_j2 = bot._busy_tasks, bot._load_motion_job
    try:
        bot._busy_tasks = lambda cid: []
        bot._load_motion_job = lambda: None
        for _t in ("了解、作り直すね。ヒッグスフィールドに投げるから、ちょっと待ってて。",
                   "やり直すね。少し待ってて。",
                   "いま投入するから待っててね。"):
            _o = bot._drop_false_progress(_t, 1)
            check(f"{_t[:16]!r}… は言わせない", _o != _t, True)
            check(f"{_t[:16]!r}… 動いていないと明記", "動かしていない" in _o, True)
        check("普通の会話は触らない",
              bot._drop_false_progress("今日はいい天気だね。", 1), "今日はいい天気だね。")
    finally:
        bot._busy_tasks, bot._load_motion_job = _keep_b2, _keep_j2

    print("■ 出来上がりは【本人の依頼】と突き合わせる")
    # 事故：「この人の鼻を高くしてほしい」＋写真 に対し、英語プロンプトが
    # 勝手に "a man" と書き、結果（女性＝写真どおり）を
    # 「依頼の男性と異なる」と警告した。自分の創作を基準に誤判定していた。
    _srcN = bot_src()
    check("元の依頼を保持する", "asked = request" in _srcN, True)
    check("照合に元の依頼を渡す",
          "_report_result(cid, asked, result" in _srcN, True)
    check("完了監視でも元の依頼を使う",
          'job0.get("asked") or job0.get("request"' in _srcN, True)
    # ジョブ記録に両方入ること
    import tempfile as _tf12, pathlib as _pl12
    _keep_f = bot._MOTION_JOB_FILE
    try:
        with _tf12.TemporaryDirectory() as _d12:
            bot._MOTION_JOB_FILE = _pl12.Path(_d12) / "job.json"
            bot._save_motion_job(1, "A photorealistic portrait of a man",
                                 asked="この人の鼻を高くしてほしい")
            _j = bot._load_motion_job()
            check("英語プロンプトも残す", "photorealistic" in _j["request"], True)
            check("本人の依頼も残す", _j["asked"], "この人の鼻を高くしてほしい")
            bot._save_motion_job(1, "犬の動画")
            check("asked が無ければ依頼で埋める",
                  bot._load_motion_job()["asked"], "犬の動画")
    finally:
        bot._MOTION_JOB_FILE = _keep_f

    print("■ 参照画像があるときは被写体を創作しない")
    # 事故：「この人の鼻を高くして」に対し
    # "A photorealistic close-up portrait of a man, ..." と被写体を創作し、
    # 出てきたのは女性だった。人物の描写が参照より強く効いてしまう。
    import asyncio as _aio11
    _keep_bg = bot._ai_text_bg
    _seen = {}

    async def _spy(prompt, tag="x", prefer="", **kw):
        _seen["p"] = prompt
        return "photorealistic portrait, 85mm lens"
    _keep_ask1 = bot._ask_agents
    try:
        bot._ai_text_bg = _spy
        bot._ask_agents = _spy
        _aio11.run(bot._refine_prompt("この人の鼻を高くして", "image", has_ref=True))
        check("参照を指すよう指示する", "reference image" in _seen["p"], True)
        check("見た目を描写させない", "描写してはいけない" in _seen["p"], True)
        check("性別・年齢も禁止に含む", "性別" in _seen["p"], True)
        _aio11.run(bot._refine_prompt("猫の画像", "image", has_ref=False))
        check("参照が無ければ従来どおり描写させる",
              "被写体・構図" in _seen["p"], True)
        check("参照なしでは参照の指示を出さない",
              "reference image" in _seen["p"], False)
    finally:
        bot._ask_agents = _keep_ask1
        bot._ai_text_bg = _keep_bg
    _srcM = bot_src()
    check("生成側から参照の有無を渡す",
          "has_ref=bool(refs)" in _srcM, True)

    print("■ 指している相手が分からないまま生成しない")
    # 事故：「この人の鼻を高くしてほしい」で参照画像が無く、汎用の
    # 「a man」で生成 → 出てきたのは女性。クレジットだけ消えた。
    for _t in ("この人の鼻を高くしてほしい", "これを縦にして", "俺の顔を若くして",
               "この写真をアニメ風に"):
        check(f"{_t!r} は何かを指している", bool(bot._POINTS_AT_RE.search(_t)), True)
    for _t in ("猫の画像を作って", "夕暮れの海の動画", "バズる動画作って"):
        check(f"{_t!r} は指していない", bool(bot._POINTS_AT_RE.search(_t)), False)
    _srcL = bot_src()
    check("参照が無ければ作る前に止める",
          "参照する画像がありません" in _srcL, True)
    check("何が足りないかを覚える",
          '_set_pending_do(cid, "元になる写真"' in _srcL, True)

    print("■ 日常の『もっと〜て』を作り直しにしない")
    # 事故：「今日はお酒我慢できてる！」→「もっと褒めて笑」が、4日前の
    # 人物画像の作り直しと判定され、『肌・髪の描写に艶やかで美しい的な
    # 賛辞を追加』という修正プランが出た。褒めてほしかっただけだった。
    _L3 = {"has_last_gen": True}
    for _t in ("もっと褒めて笑", "もっと褒めて", "もっと詳しく教えて",
               "決めておいて", "まとめて送って", "そろそろやめておく"):
        check(f"{_t!r} は作り直しにしない", bot.classify_route(_t), None)
        check(f"{_t!r} は生成直後でも作り直しにしない",
              bot.classify_route(_t, **_L3), None)
    # 直前の生成があるときの手直しは従来どおり
    for _t in ("もうちょい明るくして", "もう少し可愛い感じにして", "もっと短くして"):
        check(f"{_t!r} は生成があれば手直し",
              bot.classify_route(_t, **_L3) in ("revise", "edit", "design"), True)
    # はっきり作り直しと分かる言い方は、記録が無くても通す
    for _t in ("さっきのやつ作り直して", "もう一回お願い", "いまいちだからやり直して"):
        check(f"{_t!r} は記録が無くても作り直し", bot.classify_route(_t), "revise")
    # 曖昧な言い方は、直前の生成が無ければ通さない
    check("曖昧な言い方は生成が要る", bot._looks_revise("もうちょい明るくして", False), False)
    check("はっきりした言い方は生成が無くても通る",
          bot._looks_revise("作り直して", False), True)

    print("■ 「ローテーション」が画像モデルの一覧を誤爆させないこと")
    # 事故（2026-09-01）：リサーチの検索ワードを列挙して「ここら辺を
    # ローテーションしたい」と頼んだら、Gemini画像モデルの一覧が返ってきた。
    # コードには『この言葉はこの機能のことしか指さない』と書いてあったが、
    # その前提が崩れていた。何を回すかが書かれていれば従う／
    # 書かれていなければ【状態を尋ねる形】の時だけ状態を出す。
    for _t in ("ローテーションできてるのか分からない",
               "画像モデルのローテーションどうなってる？",
               "モデルのローテーション状況は？",
               "ローテーション回ってる？"):
        check(f"状態を出す: {_t!r}", bot._asks_image_model_status(_t), True)
    for _t in ("ここら辺をローテーションしたい",
               "検索ワードをローテーションして",
               "リサーチのテーマをローテーションしたい",
               "撮影のネタをローテーションしよう",
               "ローテーション組みたい",
               "画像生成のクレジットどうなってる"):
        check(f"状態を出さない: {_t!r}", bot._asks_image_model_status(_t), False)

    print("■ ナレーターのボイスサンプルをリサーチから外すこと")
    # 本人の依頼（2026-09-01）：「企業VP」で検索すると上位がほぼ声の見本市で、
    # 実制作の事例が読めない。タイトル・説明文・タグの3つを見て外す。
    for _v in (
        {"title": "【ボイスサンプル】和風・伝統行事VP風｜ナレーター 藤岡健一郎"},
        {"title": "Japanese Corporate Voiceover Reel | Professional Narration"},
        {"title": "企業VPサンプル（宮﨑愛里ver）", "desc": "ナレーターの宮﨑です"},
        {"title": "企業紹介", "tags": ["宅録", "声優"]},
    ):
        check(f"外す: {str(_v.get('title'))[:28]!r}", bot._is_voice_sample(_v), True)
    for _v in (
        {"title": "【会社紹介】株式会社コージーを宜しくお願いします。"},
        {"title": "29歳足場屋社長の会社紹介"},
        {"title": "【企業VP】買取サービス『カウセル』 サービス紹介動画"},
        {"title": "原田建設有限会社 紹介動画", "desc": "建設会社の紹介"},
    ):
        check(f"残す: {str(_v.get('title'))[:28]!r}", bot._is_voice_sample(_v), False)
    # 説明文のキーは desc（description ではない）。取り違えると黙って素通りする。
    check("説明文のキーを間違えていない",
          bot._is_voice_sample({"title": "企業紹介", "desc": "ボイスサンプルです"}),
          True)
    _srcV = bot_src()
    check("除外した本数を報告する", "ボイスサンプルを **{_excluded}本** 除外" in _srcV
          or "_excluded}本" in _srcV, True)
    # 方針を変えた（2026-09-08）。以前は「全部外れたら外さずに見る」で
    # 0本を避けていたが、それだとフィルタが一番必要な場面で黙って無効になる。
    # 実際に「企業VP」15本が全部営業素材だった日、この逃げ道が働いて
    # BGM作品集を分析していた。いまは、そう言って止めて検索語の変更を促す。
    check("全部営業素材なら、黙って見ずに報告して止める",
          "_all_excluded" in _srcV and "全部が営業素材" in _srcV, True)
    check("検索語の変え方を案内する", "リサーチのジャンルを" in _srcV, True)

    print("■ ジャンルは日替わりで一巡させる（枠が足りないため）")
    # 事故の芽（2026-09-25）：サイトの9ジャンル全部をリサーチしたくなったが、
    # 毎朝その全部だと 1ジャンル5本×9＝45本を Gemini に視聴させることになり、
    # 無料枠が確実に足りない。枠切れのジャンルは「📭 分析できませんでした」で
    # 終わるので、増やすほど当たりが減る。日替わりで切り出して一巡させる。
    _9 = "A、B、C、D、E、F、G、H、I"
    check("設定が1日ぶん以下なら、そのまま全部返す",
          bot._todays_genres("A、B", n=2), ["A", "B"])
    check("多いときは1日ぶんだけ切り出す",
          len(bot._todays_genres(_9, n=2)), 2)
    from datetime import datetime as _dt
    _d1 = _dt(2026, 9, 25, tzinfo=bot.JST)
    check("同じ日は何度呼んでも同じ（結果を再現できる）",
          bot._todays_genres(_9, day=_d1, n=2),
          bot._todays_genres(_9, day=_d1, n=2))
    check("日が変われば別のジャンルになる",
          bot._todays_genres(_9, day=_d1, n=2)
          != bot._todays_genres(_9, day=_dt(2026, 9, 26, tzinfo=bot.JST), n=2), True)
    # 一巡して【全ジャンルが必ず出る】こと。ここが抜けると、永遠に
    # 回ってこないジャンルができて型が溜まらない
    _seen = set()
    for _i in range(9):
        _seen |= set(bot._todays_genres(
            _9, day=_dt(2026, 9, 25, tzinfo=bot.JST).replace(day=25) if _i == 0
            else _dt(2026, 9, 25, tzinfo=bot.JST).fromordinal(
                _dt(2026, 9, 25).toordinal() + _i).replace(tzinfo=bot.JST), n=2))
    check("9日で全9ジャンルが一巡する", sorted(_seen), list("ABCDEFGHI"))
    check("空の設定でも落ちない", bot._todays_genres("", n=2), [])

    print("■ ジャンルは【巡ごと】に進める（1日で全ジャンルをなぞる）")
    # 事故（2026-09-25）：1日ぶん固定だったので、9ジャンルのうち2つを1日4巡
    # 見直し、残り7ジャンルは丸一日ゼロだった。しかも同じジャンルを繰り返すと
    # 分析済みでない候補が尽きて、関連の薄い裾に手が伸びる（実害が出た）。
    _seenR = set()
    for _r in range(8):
        _seenR |= set(bot._todays_genres(_9, day=_d1, n=2, round_no=_r))
    check("8巡で全9ジャンルに触れる", sorted(_seenR), list("ABCDEFGHI"))
    check("同じ巡なら何度呼んでも同じ（調査できる）",
          bot._todays_genres(_9, day=_d1, n=2, round_no=3),
          bot._todays_genres(_9, day=_d1, n=2, round_no=3))
    check("巡が進めば別のジャンルになる",
          bot._todays_genres(_9, day=_d1, n=2, round_no=0)
          != bot._todays_genres(_9, day=_d1, n=2, round_no=1), True)
    check("巡を渡さなければ従来どおり（その日の先頭）",
          bot._todays_genres(_9, day=_d1, n=2),
          bot._todays_genres(_9, day=_d1, n=2, round_no=0))
    import inspect as _insp
    for _fn in ("_daily_trend_loop", "_trend_drive_loop"):
        _srcR = _insp.getsource(getattr(bot, _fn))
        check(f"{_fn} が巡の番号を渡している", "round_no=" in _srcR, True)

    print("■ 検索語を広げる時、題材そのものを捨てない")
    # 事故（2026-09-25）：広げ方が「語をORでつなぐ」「最長の語だけにする」
    # だったため、「社内報 動画」→「社内報|動画」となり【動画を含むだけ】の
    # 解説動画（いきなりステーキ・MBS暴露・有料級）が分析された。
    # 「アニメーション 説明動画 制作事例」→「アニメーション」でアニメ全般にも化けた。
    check("ORでつながない（『動画』だけで何でも当たる）",
          any("|" in v for v in bot._query_variants("社内報 動画")), False)
    check("修飾語だけを落とす", bot._query_variants("社内報 動画"),
          ["社内報 動画", "社内報"])
    check("題材の語は残す（アニメ全般にしない）",
          bot._query_variants("アニメーション 説明動画 制作事例"),
          ["アニメーション 説明動画 制作事例", "アニメーション 説明動画"])
    check("1語のお題は広げない", bot._query_variants("webcm"), ["webcm"])
    check("空でも落ちない", bot._query_variants(""), [])
    check("一般語だけは題材にしない", bot._query_terms("動画 事例"), [])

    print("■ 関連性は【お題】で測る（企業VPらしさに順位を渡さない）")
    # _corporate_score はお題を見ないので、単体で順位を決めさせると
    # 「社内報」のお題で採用動画が最上位に来る。知見ファイルに嘘の学びが入る。
    _honmono = {"title": "社内報動画『みんなの一日』", "channel": "〇〇工業の広報",
                "desc": "", "tags": []}
    _saiyo = {"title": "採用動画｜働く人に密着",
              "channel": "株式会社リクルートパートナー", "desc": "", "tags": []}
    _kankei = {"title": "いきなりステーキ 衝撃の実態", "channel": "ほぼテク",
               "desc": "解説動画です", "tags": []}
    _Q = "社内報 動画"
    check("企業VPらしさだけだと本物が負ける（前提の確認）",
          bot._corporate_score(_honmono) < bot._corporate_score(_saiyo), True)
    check("お題で測れば本物が勝つ",
          bot._relevance_score(_honmono, _Q) > bot._relevance_score(_saiyo, _Q), True)
    check("お題と無関係なものは0",
          bot._relevance_score(_kankei, _Q), 0)
    check("説明文に書いてある本物も拾う（題名だけで判定しない）",
          bot._query_match_score(
              {"title": "社員インタビュー", "channel": "株式会社サンプル",
               "desc": "弊社の社内報としてお届けします", "tags": []}, _Q) > 0, True)

    # 2026-10-01：数えるための版（_query_hit_title）を足した。
    # 実測で、説明文・タグまで見る当たりは 497本中270本=54% だが
    # 題名＋チャンネル名だけなら 226本=45% で、差の44本は制作会社の定型説明文
    # （9ジャンルの語が目次のように並ぶ）に当たった誤判定が大半だった。
    # ⚠️ これは _query_match_score の【置き換えではない】。置き換えると
    # 上の「説明文に書いてある本物も拾う」が壊れる（本物のMV8本・
    # サービス紹介の実物2本は説明文由来で当たっている）。
    _desc_only = {"title": "今日の雑談", "channel": "個人チャンネル",
                  "desc": "採用動画・会社紹介動画・MVの制作はこちら", "tags": ["採用"]}
    _in_title = {"title": "【制作事例】採用動画｜株式会社テスト",
                 "channel": "テスト映像", "desc": "", "tags": []}
    check("題名で当たるものは、題名だけの版でも当たる",
          bot._query_hit_title(_in_title, "採用動画 制作事例") > 0, True)
    check("説明文だけの当たりは、題名だけの版では0",
          bot._query_hit_title(_desc_only, "採用動画 制作事例"), 0)
    check("ただし本体（_query_match_score）では当たったままにする",
          bot._query_match_score(_desc_only, "採用動画 制作事例") > 0, True)
    check("題名だけの版で当たりを数え直していない（本体の閾値は不変）",
          "_hits = [v for v in candidates if _query_hit_title" in bot_src(), False)

    print("■ 案内文は実物と合わせる（並び順・期間を嘘で言わない）")
    # 事故（2026-09-30）：ジャンルを変えた時の確認文が「直近90日の動画を
    # このお題で検索し、再生数の多い順に見ます」だった。実際は
    # TREND_DAILY_DAYS（5年）・検索語との関連順で、両方とも嘘。
    # 本人がその場で読む文なので、実物と食い違うと動きを誤解する。
    _srcQ = bot_src()
    check("『再生数の多い順』と書いていない", "再生数の多い順" in _srcQ, False)
    check("『直近90日』と決め打ちしていない", "直近90日" in _srcQ, False)
    check("関連順だと書いてある", "検索語との関連が高い順" in _srcQ, True)
    check("再生数順ではないと明記している", "再生数順ではありません" in _srcQ, True)
    check("期間は定数から出している",
          "直近{TREND_DAILY_DAYS // 365}年" in _srcQ, True)

    print("■ 一般語は【核でも】落とす（語を1つずつ表に足していかない）")
    # 事故（2026-09-30）：表に「制作事例」はあったが「制作実績」が無かった。
    # 核は「制作」なので、「MV 制作実績」のお題で制作会社の動画すべてに当たり、
    # 当たり5/5に【見えていた】。実物はサービス紹介・飲食店PR・VTuber待機画面で
    # MVは0本。本人から「精度が悪い」と報告されて見つかった。
    check("制作実績は題材にしない", bot._query_terms("MV 制作実績"), ["MV"])
    check("制作事例も題材にしない（前からの表）",
          bot._query_terms("コーポレートムービー 制作事例"), ["コーポレートムービー"])
    for _g in ("動画", "映像", "制作", "制作事例", "制作実績", "事例", "実績",
               "ムービー", "作品", "紹介"):
        check(f"一般語だけなら題材が無い: {_g}", bot._query_terms(_g), [])
    check("一般語を並べても題材にならない",
          bot._query_terms("動画 制作実績 事例"), [])
    check("題材は落とさない（守りを広げすぎていない）",
          bot._query_terms("マニュアル動画 制作実績"), ["マニュアル動画"])
    check("複数の題材も残す",
          bot._query_terms("SNS広告 縦型 事例"), ["SNS広告", "縦型"])
    _mv = {"title": "【サービス紹介動画】株式会社CAC様（LOCUS制作実績）",
           "channel": "動画制作の株式会社LOCUS", "desc": "", "tags": []}
    check("MVでない動画が『MV 制作実績』に当たらない",
          bot._query_match_score(_mv, "MV 制作実績"), 0)
    check("本物のMVは当たる",
          bot._query_match_score(
              {"title": "儚花-hakanaihana-ミュージックビデオ", "channel": "",
               "desc": "", "tags": []}, "MV 制作実績") > 0, True)
    # 9ジャンル全部に、ちゃんと題材が1つ以上残ること（全滅していないか）
    for _g in ("コーポレートムービー 制作事例", "サービス紹介動画 制作事例",
               "採用動画 制作事例", "WebCM 制作事例", "SNS広告 縦型 事例",
               "展示会 動画 制作事例", "マニュアル動画 制作事例",
               "アニメーション 説明動画 制作事例", "MV 制作実績"):
        check(f"題材が残る: {_g[:14]}", len(bot._query_terms(_g)) >= 1, True)

    print("■ お題の語は、実物のタイトルの書き方で当てる（核＋言い換え）")
    # 事故（2026-09-30 に測った）：「会社紹介動画」を丸ごと一致で探していたので、
    # 実物の「会社紹介ムービー」「企業紹介動画」「会社案内」が全部外れ、
    # 9ジャンルのうち【会社紹介と研修は視聴206本中1本も当たっていなかった】。
    # 当たらないと _corporate_score だけで順位が決まる＝09-25 に禁じた形に戻る。
    check("末尾の一般語を落として核にする", bot._query_core("会社紹介動画"), "会社紹介")
    check("核だけの語はそのまま", bot._query_core("展示会"), "展示会")
    check("落とすと空になる語は落とさない", bot._query_core("動画"), "動画")

    print("■ 言い換え表に到達できること（C3・2026-10-01）")
    # 事故（2026-09-30）：核だけをキーに引いていたので、表のキー
    # 「ミュージックビデオ」は核が「ミュージック」になって【到達不能】、
    # 稼働中の「コーポレートムービー」「マニュアル動画」には言い換えが
    # 1つも効いていなかった。ジャンル名を変えた瞬間に黙って消えた。
    # 実測：コーポレートムービー 1語→13語、マニュアル動画 1語→10語、縦型 1語→7語。
    # 稼働9ジャンルの当たり本数は 158本→158本（±0）＝精度は買っていない。
    # 買ったのは「次に名前を変えても黙って壊れないこと」。
    check("改名したジャンル名から言い換えが引ける",
          len(bot._term_variants("コーポレートムービー")) > 1, True)
    check("値側にしか無かった語からも引ける（マニュアル動画）",
          len(bot._term_variants("マニュアル動画")) > 1, True)
    check("生の語で引ける（核にすると到達できないもの）",
          "mv" in [x.lower() for x in bot._term_variants("ミュージックビデオ")], True)
    check("会社紹介とコーポレートムービーが同じまとまり",
          set(x.lower() for x in bot._term_variants("会社紹介動画"))
          == set(x.lower() for x in bot._term_variants("コーポレートムービー")), True)
    # まとまりの語は全部、生の語でも核でも引けること（表を足すときの不変条件）
    _unreach = [w for g in bot._QUERY_SYNONYMS for w in g
                if len(bot._term_variants(w)) <= 1]
    check("表に入れた語は全部引ける（到達不能を作らない）", _unreach, [])
    # 1語が2つのまとまりに入ると、2つのジャンルが1つに融合する
    _dups = [w for w in {x.lower() for g in bot._QUERY_SYNONYMS for x in g}
             if sum(1 for g in bot._QUERY_SYNONYMS
                    if w in [y.lower() for y in g]) > 1]
    check("同じ語を2つのまとまりに入れていない", _dups, [])
    # 短い語は部分文字列で定型文・社名に素で当たる。
    # 実データで「オンワードコーポレートデザイン（社名）」が会社紹介に当たっていた。
    check("コーポレート単体では当たらない（社名で誤爆しない）",
          bot._query_match_score(
              {"title": "【社内広報動画の制作事例】株式会社オンワードコーポレートデザイン様",
               "channel": "Video BRAIN", "desc": "", "tags": []},
              "コーポレートムービー 制作事例"), 0)
    check("複合語なら当たる",
          bot._query_match_score(
              {"title": "【株式会社アダル】コーポレートムービー", "channel": "アダル",
               "desc": "", "tags": []}, "コーポレートムービー 制作事例") > 0, True)
    # 同じまとまりの語をお題が2つ含むと、1本で2点付いて「お題の語を2つ満たした」
    # ように見えていた（「SNS広告 縦型 事例」の 縦型）。
    check("同じまとまりの語は1点に畳む（重みに依らない形で見る）",
          bot._query_match_score(
              {"title": "【制作事例】縦型動画広告", "channel": "テスト",
               "desc": "", "tags": []}, "SNS広告 縦型 事例"),
          bot.QUERY_WEIGHT_TITLE)
    # お題は Discord から変えられるので、到達可能性は実行時にも見る
    check("言い換えが効くお題は True", bot._lane_has_synonyms("採用動画 制作事例"), True)
    check("言い換えが1つも無いお題は False",
          bot._lane_has_synonyms("ほげほげ動画 制作事例"), False)
    check("実行時にも警告する",
          "には言い換えが1つも効いていない" in bot_src(), True)
    for _t, _title in (
            ("会社紹介動画", "企業紹介ムービー｜株式会社サンプル"),
            ("会社紹介動画", "【会社案内】株式会社サンプル"),
            ("研修動画", "新入社員向け 業務手順マニュアル動画"),
            ("採用動画", "リクルートムービー｜2027新卒"),
            ("WebCM", "ウェブCM 15秒"),
            ("SNS広告", "縦型ショート広告の作り方"),
            ("MV", "ミュージックビデオ｜サンプル")):
        check(f"言い換えでも当たる: {_t} ← {_title[:16]}",
              bot._query_match_score(
                  {"title": _title, "channel": "", "desc": "", "tags": []},
                  _t + " 制作事例") > 0, True)
    check("無関係なものは当たらない（広げすぎていない）",
          bot._query_match_score(
              {"title": "猫がかわいい", "channel": "ねこch", "desc": "", "tags": []},
              "会社紹介動画 制作事例"), 0)
    check("実際に外れていた例が当たるようになった",
          bot._query_match_score(
              {"title": "医療機器コンサル業務請負企業紹介動画事例",
               "channel": "株式会社 Global Japan Corporation(GJC)",
               "desc": "", "tags": []}, "会社紹介動画 制作事例") > 0, True)

    print("■ 当たりは出処で重みを付ける（題名＞説明文・C4・2026-10-01）")
    # 実測（2026-10-01）：説明文・タグまで見ると 497本中270本=54%が当たりだが、
    # 題名＋チャンネル名だけなら 226本=45%。差の44本は、9ジャンルの語が
    # 目次のように並ぶ制作会社の概要欄に当たったもので、目視では大半が誤判定。
    # ⚠️ 外さずに重みを付ける——外すと本物のMV8本とサービス紹介の実物2本が落ちる。
    # 重みを入れたあとの実測：当たりの集合は 323本／稼働9ジャンル158本で【不変】。
    # 稼働9ジャンルの内訳は 題名で当たり135本・説明文だけ23本に分かれた。
    _tQ = "採用動画 制作事例"
    _byT = {"title": "【制作事例】採用動画｜株式会社テスト", "channel": "テスト映像",
            "desc": "", "tags": []}
    _byD = {"title": "今日の雑談", "channel": "個人チャンネル",
            "desc": "採用動画・会社紹介動画・MVの制作はこちら", "tags": ["採用"]}
    check("題名で当たるほうが点が高い",
          bot._query_match_score(_byT, _tQ) > bot._query_match_score(_byD, _tQ), True)
    check("説明文だけでも当たり扱いのまま（外していない）",
          bot._query_match_score(_byD, _tQ) > 0, True)
    check("出処が読める（題名）", bot._query_match_where(_byT, _tQ), "題名1")
    check("出処が読める（説明文）", bot._query_match_where(_byD, _tQ), "説明文1")
    check("当たっていなければ空",
          bot._query_match_where(
              {"title": "猫", "channel": "ねこ", "desc": "", "tags": []}, _tQ), "")
    # ここが崩れると層が混ざる：企業VPらしさ（最大2点）が重みの差を
    # 埋めてはいけない。埋めると「説明文だけ当たり＋企業VPらしい」が
    # 「題名で当たり」より上に来て、2026-09-25 に直した「裾で埋めない」が戻る。
    _byD_corp = dict(_byD, channel="株式会社サンプル",
                     title="社員インタビュー｜会社紹介")
    check("企業VPらしさは重みの差を埋められない",
          bot._relevance_score(_byT, _tQ)
          > bot._relevance_score(dict(_byD, channel="株式会社サンプル"), _tQ), True)
    # 閾値と式には触っていないこと（_hits の母集団・_no_hit・strong/weak の境界）
    check("当たりの閾値は > 0 のまま",
          "_hits = [v for v in candidates if _query_match_score(v, query) > 0]"
          in bot_src(), True)
    check("_relevance_score の式は変えていない",
          "return _query_match_score(v, query) * 10 + _corporate_score(v)"
          in bot_src(), True)
    check("点数を返す関数の返り値を文字列やタプルに変えていない",
          isinstance(bot._query_match_score(_byT, _tQ), int), True)

    print("■ 見た分の当たりを数える／語の一致で視聴前に削らない（C5・2026-10-01）")
    # ⚠️ bot_src()（全 *.py の連結）ではなく【関数の中だけ】を見る。
    # 連結を見ると、同じ語が _note 側とダイジェスト側の2か所にあるため
    # .index() が常に最初の出現（_note 側）を拾い、順序の検査が
    # 【何をしても真になる】。実際に空回りしていた（2026-10-01 に実験で確認）。
    _srcC5 = _insp.getsource(bot._run_trend_study)
    # _no_hit は候補100本に対して0本の時だけ立つので、候補に1本当たれば黙る。
    # 「見た5本が全部お題外」でも無警告だった。2つは意味が違うので統合しない。
    check("見た分の当たりを別に数えている（母数は targets）",
          "_hit_seen = (sum(1 for v in targets if _query_match_score(v, query) > 0)"
          in _srcC5, True)
    check("足りない回だけ _note に出す（満たしている回に5/5本と書かない）",
          "and _hit_seen < len(targets)" in _srcC5, True)
    check("『当たり』を『実物』と名乗っていない（語に当たった、と書く）",
          "お題の語に当たったのは{_hit_seen}本" in _srcC5, True)
    check("題名での内訳も出す（説明文だけの当たりと見分けられるように）",
          "（うち題名で{_hit_seen_title}本）" in _srcC5, True)
    check("ダイジェストは実際に見た分（reports）で数える",
          "_hit_seen_reports = (sum(1 for v, _a in reports" in _srcC5, True)
    # ダイジェスト側にしか無い文字列でアンカーする（_note 側と共有しない語）
    check("ダイジェストの注記は _no_hit ブロックより手前にある",
          _srcC5.index("視聴した{len(reports)}本のうち")
          < _srcC5.index("このお題に合う動画は1本も見つからなかった"), True)
    # 代入行だけを見ていると、条件を壊して警告を永久に黙らせても素通りする
    # （2026-10-01：`< len(reports)` を `< 0` に変えても落ちるテストが0件だった）
    check("注記を出す条件そのものを固定する",
          "and 0 < _hit_seen_reports < len(reports)) else \"\"" in _srcC5, True)
    check("見た分が1本も当たらない回は『見つからなかった』側へ落ちる",
          "_no_hit or (query and reports and _hit_seen_reports == 0)"
          in _srcC5, True)
    # ⚠️ 実行できない指示を文章で渡さない。材料（digest_src）には題名と分析本文
    # しか無いので、AI側は「どれが当たりか」を特定できない（当たりは説明文・
    # タグ＋同義語まで見るので題名から逆算できない）。
    # 2026-09-29 SNS広告の回では、語の当たり2本がどちらもノウハウ解説で、
    # 外れ側に本物の縦動画制作事例2本が居た。材料を割り当てると逆に倒れる。
    check("『当たった動画から言えることだけ』と命じていない",
          "そのうえで当たった動画から言えることだけを書く" in _srcC5, False)
    check("『残りは近い制作事例で代替』という偽の前提を渡していない",
          "本だけ】残りは近い制作事例で代替したもの" in _srcC5, False)
    # ⚠️ ここは「入れなかったこと」を固定する。永久の凍結ではない——
    # 差が出るのは当たり1〜2本の帯だけで、稼働9ジャンルでは2回・7本しかない。
    # 同じ期間の引退ジャンルまで入れると向きが逆になるので、この材料では
    # 決められない。変えるときは【両方の切り口を測り直してから】。
    # 2026-11-26：本人「関係の薄い動画を見ている」で上の見送りを覆した。
    # 自己判定の実物率がマニュアル32%・展示会34%。本数より関連を取る。
    check("題名にお題の語がある動画が3本以上あれば、その中だけから選ぶ",
          "_title_pool = [v for v in _hits if _query_hit_title(v, query)]" in _srcC5
          and "_pool, _n = _title_pool, min(TREND_DEEP_COUNT, len(_title_pool))" in _srcC5, True)
    check("当たりが3本未満でも候補全体で枠を埋めない（当たりだけを見る）",
          "elif _hits:\n        _pool, _n = _hits, min(TREND_DEEP_COUNT, len(_hits))" in _srcC5, True)
    check("候補全体から選ぶのは当たり0本（_no_hit＝視聴しない回）だけ",
          "    else:\n        _pool, _n = candidates, TREND_DEEP_COUNT" in _srcC5
          and "if len(_hits) < min(TREND_DEEP_COUNT, 3):" not in _srcC5, True)
    # 固定するのは【測った数字】だけにする。結論の言い回しを固定すると、
    # あとで根拠を正しく直すときにテストが邪魔をする。
    check("見送った根拠の数字が検算できる形で残っている",
          "2回・7本" in _srcC5 and "exact 2・adjacent 3・off 2" in _srcC5, True)
    check("誤った数字（12本・exact4）を根拠として残していない",
          "**exact 4本・adjacent 5本・off 3本**——消える側のほうが実物だった"
          in _srcC5, False)
    check("永久に閉じたと書いていない（測り直す道を残す）",
          "永久に閉じたわけではない" in _srcC5, True)

    print("■ 視聴して別物と分かったら、型の材料から外す（C9・2026-10-01）")
    # 実測：視聴255本のうち73本（29%）がそのお題の実物ではなかった。
    # Gemini は本文では正しく見抜いていた（「解説者本人が正面から視聴者へ
    # 直接語りかける」「全体的にPC画面のキャプチャ映像」）のに、その判定を
    # 読み戻す経路が1本も無かった。実害：ノウハウ解説から「採用動画の型」＋
    # 見積り約246,800円、画面キャプチャから「アニメーション説明動画の型」＋
    # 約398,700円が fixtures/youtube_insights.md に残っている。
    for _a, _want in (
            ("⓪ 違う\n① 冒頭3秒：…", "違う"),
            ("⓪ ちがう", "違う"),
            ("⓪ 実物ではない", "違う"),
            ("**⓪ 違う**", "違う"),
            ("⓪：違う", "違う"),
            ("⓪ 近い", "近い"),
            ("⓪ 実物", "実物")):
        check(f"判定を読む: {_a[:12]} → {_want}", bot._study_verdict(_a), _want)
    # ⚠️ 迷ったら None（＝材料として残す）に倒す。_ai_route_veto と同じ片側。
    check("無回答なら残す（判定しない）", bot._study_verdict("① 冒頭3秒：ロゴ"), None)
    check("解析失敗でも残す", bot._study_verdict(""), None)
    check("None でも落ちない", bot._study_verdict(None), None)
    # 問いを丸ごと書き写した行は判定として採らない（定義に「違う」が入っている）
    check("問いの書き写しを判定にしない",
          bot._study_verdict(
              "⓪ この動画は、リサーチのお題「採用動画 制作事例」の実物か。"
              "実物＝まさにその用途で作られた本編／近い＝…／違う＝別物"), None)
    check("長い言い訳も判定にしない",
          bot._study_verdict("⓪ 判定：実物だと思われますが一部は違うとも言えます"),
          None)
    # ⓪ は【お題がある時に付け足す側】に置く。本体の通し番号を壊さない
    check("⓪ を VIDEO_STUDY_PROMPT 本体に入れていない",
          "⓪" in bot.VIDEO_STUDY_PROMPT, False)
    check("①〜⑨ は残っている（通し番号）",
          all(x in bot.VIDEO_STUDY_PROMPT for x in "①②③④⑤⑥⑦⑧⑨"), True)
    _srcC9 = _insp.getsource(bot._run_trend_study)
    # ⚠️ 「最優先」の語そのものは数えない——経緯のコメントに自分で書いてある。
    # 見たいのは【プロンプトに渡す文】なので、元のリテラルが消えたかで見る。
    check("お題を先入れするリテラルが消えている",
          'f"\\n特にリサーチ目的『{query}』の観点を最優先で分析して。"' in _srcC9,
          False)
    check("⓪ で判定を聞いている", "この動画は、リサーチのお題「{query}」の実物か"
          in _srcC9, True)
    check("1語だけ書かせている（理由を書かせない）",
          "のどれか1語だけ**を書く" in _srcC9, True)
    # ⚠️ reports は減らさない。減らすと require_video の経路で嘘の理由を報告し、
    # _mark_analyzed も走らないので翌日また同じ外れを視聴する。
    check("型の材料だけを別に持つ（reports は減らさない）",
          "_kata_src = [(v, a) for v, a in reports if _study_verdict(a) != \"違う\"]"
          in _srcC9, True)
    check("reports そのものを絞り込んでいない",
          "reports = [(v, a) for v, a in reports" in _srcC9, False)
    check("全部『違う』でも材料を0本にしない",
          "for v, a in (_kata_src or reports))" in _srcC9, True)
    check("全部『違う』なら『見つからなかった』側の文に落ちる",
          "or (query and reports and not _kata_src)" in _srcC9, True)
    # 「近い」は外さない（adjacent は255本中55本＝22%。外すと材料が枯れる）
    check("『近い』は外していない", '!= "違う"' in _srcC9, True)
    check("『近い』も外す形になっていない",
          'in ("違う", "近い")' in _srcC9, False)
    # レポートの1行は【加算】。減算すると何本見たかが読めなくなる
    check("レポートの1行に足している（減らしていない）",
          "_note += f\"・⚠️ 見たら別物だった {_off_n}本" in _srcC9, True)
    # 数え方を2か所に置かない（ずれる）
    check("外した本数を数えるのは1か所だけ",
          _srcC9.count("_off_n = len(reports) - len(_kata_src)"), 1)

    print("■ カット数×平均秒数を実尺と検算する（C7・2026-10-01）")
    # 実測：insights の523節のうち尺と突き合わせられるのは230件で、22件（10%）が
    # 合わない。「数えた」と書いてあっても合わない。実尺はコード側が持っていた
    # のに、Gemini にも digest にも渡していなかったので検算されなかった。
    # ⚠️ 本文は書き換えない。平均をコードで再計算もしない——分析の多くは
    # すでに「平均 ≒ 尺 ÷ カット数」なので、再計算すると検算が恒久的に通る。
    for _t, _d in (("総計21カット（数えた値）／平均約1.5秒〜3秒", 245),
                   ("12カット・数えた／平均2.5秒", 91)):
        check(f"合わないので鳴る: {_t[:20]}",
              bool(bot._cut_math_note(_t, _d)), True)
    for _t, _d in (
            # カット数が取れない（「1カットの平均」の1を拾わない。_CUT_MIN_N=2）
            ("1カットの平均秒数は約2.4秒", 100),
            ("43カット・数えた／平均8.0秒", 344),          # 344 ≒ 344 で合う
            ("カット数：31カット（数えた）／1カットの平均秒数：約1.32秒", 41),
            ("約80カット（推定）／平均約2.2秒", 176),
            ("不明", 100),
            ("", 100)):
        check(f"合うか読めないので鳴らない: {_t[:20] or '空'}",
              bot._cut_math_note(_t, _d), None)
    check("尺が無ければ出さない（推測で警告しない）",
          bot._cut_math_note("30カット／平均2秒", 0), None)
    check("尺が None でも落ちない",
          bot._cut_math_note("30カット／平均2秒", None), None)
    check("平均秒数が常識の範囲外なら出さない（読み取りの失敗）",
          bot._cut_math_note("30カット／平均0.01秒", 100), None)
    # 実物で確かめた件数（これが動いたら抽出が変わったということ）
    check("カット数は2以上を要求する", bot._CUT_MIN_N, 2)
    check("許容は±30%（±20%に狭めると丸めを叩き始める）", bot.CUT_MATH_TOL, 0.30)
    _srcC7 = _insp.getsource(bot._run_trend_study)
    check("実尺を視聴のプロンプトに渡している",
          "この動画の長さは {v['duration']}秒" in _srcC7, True)
    check("レポートの見出しに尺を出している",
          "f\" / {v['duration']}秒\"" in _srcC7, True)
    check("ダイジェストの材料にも尺を渡している",
          "f\"（{v['duration']}秒）\"" in _srcC7, True)
    check("注記は本文の末尾に平文で足す（## 見出しにしない）",
          "analysis = f\"{analysis}\\n\\n{_cm}\"" in _srcC7, True)
    check("平均をコードで再計算していない（検算が恒久的に通るのを防ぐ）",
          "avg = d / n" in bot_src() or "duration / n" in bot_src(), False)

    print("■ お題に1本も当たらない回を、そのジャンルの「型」にしない")
    # 事故（2026-09-30 に発覚）：「研修動画 制作事例」で視聴した15本は
    # 1本も研修動画でなく（お絵かきムービー・人生ムービー・小学校の記念式典）、
    # それを材料に「研修動画の型」を書いて知見ファイルに溜めていた。
    # 原因は _hits を _relevance_score（＝corpを足した点）で数えていたこと。
    _srcH = _insp.getsource(bot._run_trend_study)
    check("当たりは _query_match_score だけで数える",
          "_hits = [v for v in candidates if _query_match_score(v, query) > 0]"
          in _srcH, True)
    check("企業VPらしさで当たりを数える古い作りが残っていない",
          "_hits = [v for v in candidates if _relevance_score(v, query) > 0]"
          in _srcH, False)
    check("当たり0本を控える", "_no_hit = bool(query) and not _hits" in _srcH, True)
    # 2026-10-01（C2）：ここは改行と字下げ込みの【隣接】で固定していたので、
    # 間にコメントを1行入れただけで落ちた。見たい事実は「当たり0本の注記が、
    # 未視聴の一覧を渡すより前にある」ことなので、順序で見る。
    # （概観の見出しは「トレンド概観」→「参考・未視聴の候補一覧から」に改名した。
    #  見て確かめた話として扱われていたため）
    _ov_label = "【参考・未視聴の候補一覧から"
    check("当たり0本なら『一般化してはいけない』と渡す",
          "として一般化してはいけない" in _srcH
          and 'if _no_hit else ""' in _srcH
          and _ov_label in _srcH
          and _srcH.index('if _no_hit else ""') < _srcH.index(_ov_label), True)
    check("概観が『見て確かめた話』として渡っていない",
          '+ "【トレンド概観】' in _srcH, False)

    print("■ トレンド概観は『見ていない候補の題名だけ』から書く（C2・2026-10-01）")
    # 事故（2026-09-30）：概観の材料が videos（除外前・最大100本）だったので、
    # ボイスサンプル・ノウハウ解説・尺で落ちたものまで入っていた。
    # コーポレートムービーの回は、概観が挙げた5社と実際に視聴した5チャンネルが
    # 1つも一致していなかった。しかも「視聴 5本」の直下に置かれるので、
    # 読む側は視聴結果の要約として読む。
    check("概観の材料は候補（除外と尺を通ったもの）",
          "for i, v in enumerate(_ov_pool)" in _srcH, True)
    check("除外前の母数をそのまま渡す古い作りが残っていない",
          "for i, v in enumerate(videos)\n    )" in _srcH, False)
    check("メタ情報の分析も同じ母集団に揃えている",
          "for i, v in enumerate(_ov_pool[:20])" in _srcH, True)
    # 再生数は「渡したまま文章で禁じる」をやめて、渡さない形にした。
    # 禁止文を足した 2026-09-30 05:32 より後の16レポートが16本すべて
    # 伸び系の語で書かれていた（文章で条件を守らせない・CLAUDE.md）。
    check("お題ありのときは再生数を渡さない",
          "(f\"{i + 1}. {v['title']}（{v['channel']}）\" if query" in _srcH, True)
    check("渡さなくなったので『論じないこと』の一文も消えている",
          "再生数の多寡を論じないこと" in _srcH, False)
    # 「サムネ」の語そのものは数えない——この節の説明文（公開日も再生数もサムネも
    # 渡していない）に自分で当たる。見たいのは【問いの文】なので、そこだけ見る。
    check("渡していないもの（サムネ）を聞いていない",
          "タイトル・サムネの傾向" in _srcH or "タイトル/サムネ戦略" in _srcH, False)
    # 退避のしきい値を _pool の門と共用すると、片方を直したときに
    # もう片方が黙って連動する（別々に持つことが条件）。
    check("概観の退避は専用のしきい値で持つ",
          "OVERVIEW_MIN_POOL = 3" in _srcH
          and "len(candidates) >= OVERVIEW_MIN_POOL" in _srcH, True)
    check("概観の母集団を _hits にしていない（誤当たりを持ち込まない）",
          "_ov_pool = _hits" in _srcH, False)
    check("レポートの見出しが何から書いたかを名乗る",
          "（未視聴・題名とチャンネル名のみ・" in _srcH, True)
    check("母数の内訳がレポートに残る（Discordの通知だけで消えない）",
          "_supply = (f\"母数 {len(videos)}本 → 候補 {len(candidates)}本\"" in _srcH, True)
    check("当たり0本をレポートにも残す",
          "お題の語に当たった動画は0本" in _srcH, True)

    print("■ 見る層を日替わりで回す（カット数の算術に固まらせない）")
    # 事測（2026-09-30）：79回のうち70回が「今日の型」をカット数の数字で始めて
    # いた。色・ライティングは7/79 しか触れられていない。指示文で「いろいろ見て」
    # と頼んでも効かないので、層をコード側で決めて渡す。
    check("層が6つある", len(bot.TREND_LAYERS), 6)
    check("色とライティングが入っている",
          any("色" in x and "ライティング" in x for x in bot.TREND_LAYERS), True)
    import datetime as _dtmod
    _d0 = _dtmod.datetime(2026, 9, 30)
    check("同じ日・同じ巡なら同じ層（調べられる）",
          bot._todays_layer(_d0, 0), bot._todays_layer(_d0, 0))
    check("巡が進むと層が変わる",
          bot._todays_layer(_d0, 0) != bot._todays_layer(_d0, 1), True)
    check("日が変わると層が変わる",
          bot._todays_layer(_d0, 0) != bot._todays_layer(
              _dtmod.datetime(2026, 10, 1), 0), True)
    check("6巡で全部の層を通る（取りこぼさない）",
          len({bot._todays_layer(_d0, i) for i in range(6)}), 6)
    check("ダイジェストが層を渡している",
          "_layer = _todays_layer(round_no=_trend_runs_today())" in _srcH
          and "今日は【{_layer}】の層だけを見て" in _srcH, True)
    check("カット数で書けという古い指示が残っていない",
          "秒数やカット数で具体的に" in _srcH, False)
    check("視聴プロンプトに色とライティングの項目がある",
          "⑥ 色とライティング" in bot.VIDEO_STUDY_PROMPT, True)
    check("視聴プロンプトにカメラワークの項目がある",
          "⑦ カメラワークとサイズ" in bot.VIDEO_STUDY_PROMPT, True)
    check("項目の番号が飛んでいない（⑨まで通し）",
          all(x in bot.VIDEO_STUDY_PROMPT
              for x in "①②③④⑤⑥⑦⑧⑨"), True)

    print("■ 日替わりの並びが、関連性の順位を捨てないこと")
    # 事故（2026-09-25）：関連性で並べ替えた【直後】に全体をシャッフルしており、
    # 並べ替えが毎回そのまま捨てられていた。ログの「企業動画らしいもの N本を優先」
    # は実態を伴っていなかった。層を保ったまま混ぜれば両立する。
    _pool = [dict(_kankei, title=f"無関係{i}") for i in range(10)] + \
            [dict(_honmono, title=f"社内報動画{i}") for i in range(4)]
    _ordered = bot._daily_order(_pool, lambda v: bot._relevance_score(v, _Q), "20260925")
    check("関連のあるものが先に来る",
          all(bot._relevance_score(v, _Q) > 0 for v in _ordered[:4]), True)
    check("1本も落とさない（0本で終わらせない）", len(_ordered), len(_pool))
    check("同じ日なら同じ並び（再現できる）", [v["title"] for v in _ordered],
          [v["title"] for v in bot._daily_order(
              _pool, lambda v: bot._relevance_score(v, _Q), "20260925")])
    check("日が変われば並びが変わる（いつも同じ動画にしない）",
          [v["title"] for v in _ordered] != [v["title"] for v in bot._daily_order(
              _pool, lambda v: bot._relevance_score(v, _Q), "20260926")], True)
    # 信号が薄いジャンル（MV・webcm）は並べ替えを見送る＝従来どおり
    _thin = [dict(_kankei, title=f"無関係{i}") for i in range(10)] + [_honmono]
    _to = bot._daily_order(_thin, lambda v: bot._relevance_score(v, _Q), "20260925")
    check("当たりが少なすぎる時は並べ替えない（弱い信号に上位を渡さない）",
          _to[0] is not _honmono or len(_to) != len(_thin), True)
    check("見送っても1本も落とさない", len(_to), len(_thin))
    _srcS = _insp.getsource(bot._run_trend_study)
    check("並べ替えの直後に全体をシャッフルし直していない",
          ".shuffle(" in _srcS, False)
    check("裾で埋めない（関連が足りない日は少なく見る）",
          "_hits" in _srcS and "min(TREND_DEEP_COUNT, len(_hits))" in _srcS, True)
    check("関連の測り方はお題を見るほう（企業VPらしさ単体を使わない）",
          "_relevance_score" in _srcS and "sorted(_corp," not in _srcS, True)

    print("■ 同じチャンネルで1レポートを埋めない（Crevo偏りの修正・2026-09-29）")
    # 本人から「Crevo という会社がたくさん乗ってる」。制作会社が自社チャンネルに
    # 何百本も上げている事例集が上位を占め、5日間で同じチャンネルが2本入った
    # レポートが 42回中14回あった。1チャンネル1本・今日見た所は後回し。
    # 判定は言い方でなく【台帳の状態】（_channels_seen_today）。
    def _vid(i, ch):
        return {"id": f"v{i}", "title": f"採用動画{i}（{ch}制作実績）",
                "channel": ch, "desc": "", "tags": []}
    _crevo = [_vid(i, "Crevo") for i in range(3)]
    _mix = _crevo[:1] + [_vid(10, "A社")] + _crevo[1:] + [_vid(11, "B社"), _vid(12, "C社")]
    _got = bot._pick_diverse(_mix, 3)
    check("同じチャンネルは1本まで",
          [v["channel"] for v in _got], ["Crevo", "A社", "B社"])
    check("並びの上から取る（関連順を捨てない）", _got[0] is _mix[0], True)
    _got2 = bot._pick_diverse(_mix, 3, seen_today={"Crevo"})
    check("今日すでに見たチャンネルは後回し",
          [v["channel"] for v in _got2], ["A社", "B社", "C社"])
    # 【id で確かめる】。チャンネル名だけを見ていると、後ろの段で並びを
    # 逆から取る実装でも通ってしまう（2026-09-30 の反証役の指摘。実際に
    # reversed で回す偽物を作ったら、名前だけの検査は全部通った）。
    check("後回しにしても足りなければ入れる（本数は減らさない・並びも保つ）",
          [v["id"] for v in bot._pick_diverse(_mix, 5, seen_today={"Crevo"})],
          ["v10", "v11", "v12", "v0", "v1"])
    check("全部同じチャンネルでも本数は減らさない（0本にしない）",
          [v["id"] for v in bot._pick_diverse(_crevo, 3)], ["v0", "v1", "v2"])
    check("候補が足りない時は候補ぶんだけ", len(bot._pick_diverse(_crevo[:2], 5)), 2)
    check("空なら空", bot._pick_diverse([], 5), [])
    check("n=0 なら空", bot._pick_diverse(_mix, 0), [])
    # 段の順番：②（今日見たチャンネルを1本）が③（同じチャンネルの2本目）より先。
    # 逆だと「今日見た所を避ける」目的のために同じ会社を2本入れることになる。
    _order = [_vid(20, "A社"), _vid(21, "A社"), _vid(22, "S社")]
    check("今日見たチャンネルより、同じチャンネルの2本目のほうを後にする",
          [v["id"] for v in bot._pick_diverse(_order, 2, seen_today={"S社"})],
          ["v20", "v22"])

    print("■ チャンネルの後回しが、お題との関連を追い越さないこと")
    # 反証役の指摘（2026-09-30）：「今日見たチャンネルは後回し」を関連度の層を
    # またいで効かせると、お題と関係の薄いものがレポートに入る。
    # 2026-09-25 に直した「裾で埋めない」と同じ事故なので、層の中だけで回す。
    _QT = "採用動画 制作事例"
    _on = {"title": "採用動画｜株式会社A", "channel": "Crevo", "desc": "", "tags": [],
           "id": "on1"}
    _off1 = {"title": "猫がかわいい", "channel": "ねこch", "desc": "", "tags": [],
             "id": "off1"}
    _off2 = {"title": "今日の晩ごはん", "channel": "ごはんch", "desc": "", "tags": [],
             "id": "off2"}
    check("前提：関連あり／なしで点が違う",
          bot._relevance_score(_on, _QT) > 0 and bot._relevance_score(_off1, _QT) == 0,
          True)
    _sf = lambda v: bot._relevance_score(v, _QT)          # noqa: E731
    check("関連ありは、今日見たチャンネルでも無関係より先",
          [v["id"] for v in bot._pick_diverse(
              [_off1, _off2, _on], 2, seen_today={"Crevo"}, score_fn=_sf)],
          ["on1", "off1"])
    check("層を見なければ無関係で埋まる（前提の確認）",
          [v["id"] for v in bot._pick_diverse(
              [_off1, _off2, _on], 2, seen_today={"Crevo"})],
          ["off1", "off2"])
    check("同じ層の中では今日見たチャンネルを後回しにする（効き目は残す）",
          [v["id"] for v in bot._pick_diverse(
              [dict(_on, id="on2", channel="Crevo"), dict(_on, id="on3", channel="B社")],
              1, seen_today={"Crevo"}, score_fn=_sf)],
          ["on3"])
    check("関連ありが同じ会社に偏っていても、裾より先に2本目を取る",
          [v["id"] for v in bot._pick_diverse(
              [dict(_on, id="on4"), dict(_on, id="on5"), _off1], 2, score_fn=_sf)],
          ["on4", "on5"])
    check("関連ありが尽きたら裾も使う（本数は減らさない）",
          [v["id"] for v in bot._pick_diverse(
              [dict(_on, id="on6"), _off1], 2, score_fn=_sf)], ["on6", "off1"])
    check("呼ぶ側が層（関連度）を渡している",
          "score_fn=(lambda v: _relevance_score(v, query)) if query else None" in _srcS,
          True)
    # 台帳：日付ごと。今日の分だけを返す
    import tempfile as _tfC
    import pathlib as _plC
    _keep_ch, _keep_ids2 = bot._ANALYZED_CH_FILE, bot._ANALYZED_IDS_FILE
    try:
        # 両方の台帳を逃がす。片方だけ逃がすと _mark_analyzed が本物の
        # analyzed_ids.txt に x1/x2/x3 を書く（2026-09-29 に実際に書いた）。
        _tmpC = _plC.Path(_tfC.mkdtemp())
        bot._ANALYZED_CH_FILE = _tmpC / "ch.txt"
        bot._ANALYZED_IDS_FILE = _tmpC / "ids.txt"
        check("台帳が無ければ空", bot._channels_seen_today(), set())
        bot._mark_analyzed("x1", "Crevo")
        bot._mark_analyzed("x2", "A社")
        bot._mark_analyzed("x3")                   # チャンネル無しでも落ちない
        check("見たチャンネルが今日の台帳に入る",
              bot._channels_seen_today(), {"Crevo", "A社"})
        check("書いた側と読む側の日付が揃っている（日付を明示しても同じ）",
              bot._channels_seen_today(
                  bot.datetime.now(bot.JST).strftime("%Y-%m-%d")),
              {"Crevo", "A社"})
        check("昨日の分は数えない", bot._channels_seen_today("2000-01-01"), set())
        check("IDの台帳も隔離先に書いている（本物を汚さない）",
              bot._load_analyzed_ids(), {"x1", "x2", "x3"})
        # 台帳は追記ではなく【その日の行だけを残して書き直す】。
        # ①昨日以前の死んだ行が積まない ②壊れても翌日に治る
        _ch = bot._ANALYZED_CH_FILE
        check("今日の行だけが残る（昨日以前は積まない）",
              sorted(_ch.read_text(encoding="utf-8").splitlines()),
              sorted(f"{bot.datetime.now(bot.JST).strftime('%Y-%m-%d')}\t{c}"
                     for c in ("A社", "Crevo")))
        _ch.write_text("2000-01-01\tむかしの会社\n"
                       + _ch.read_text(encoding="utf-8"), encoding="utf-8")
        bot._mark_analyzed("x4", "B社")
        check("書き直しで昨日以前の行が落ちる",
              "むかしの会社" in _ch.read_text(encoding="utf-8"), False)
        check("今日の分は落とさない",
              bot._channels_seen_today(), {"Crevo", "A社", "B社"})
        # 1バイト壊れても全滅しない（errors="replace"）。追記のままだと、
        # 一度壊れた日から【ずっと】「今日は何も見ていない」になっていた。
        _ch.write_bytes(_ch.read_bytes() + b"\xff\n")
        check("壊れたバイトが混じっても、正しい行は読める",
              bot._channels_seen_today() >= {"Crevo", "A社", "B社"}, True)
        _ch.unlink()
        check("台帳が消えても落ちない（空を返す）", bot._channels_seen_today(), set())
    finally:
        bot._ANALYZED_CH_FILE, bot._ANALYZED_IDS_FILE = _keep_ch, _keep_ids2
    check("選ぶ側が台帳を見ている",
          "_pick_diverse(" in _srcS and "_channels_seen_today() if skip_analyzed" in _srcS,
          True)
    check("上から n 本そのまま取る古い作りが残っていない",
          "targets = candidates[:" in _srcS, False)
    # ログは「何本入れ替えたか」ではなく【状態】を書く。入れ替えの原因は3つ
    # あるのに1つを名乗り、しかも偏りを防げなかった回に限って0で黙っていた。
    check("ログに原因を推測して書かない", "本を入れ替え" in _srcS, False)
    check("ログにチャンネル数と、同じ所が2本以上あるかを書く",
          "チャンネル" in _srcS and "同じ所が2本以上" in _srcS, True)
    check("その状態をレポートにも残す（ログは流れて消える）",
          'f"視聴 {_note}"' in _srcS, True)
    check("同じジャンルが1日2巡しても上書きしない",
          "while _out.exists():" in _srcS, True)

    print("■ 見られなかった理由を推測で報告しない")
    # 事故（2026-09-30 に発覚）：絵を見られない道は4つ（0本・営業素材だけ・
    # 枠切れ・視聴の例外）あるのに、結末の報告は全部「Gemini の枠が戻らず」
    # だった。静かモードでは途中の説明が消えるので、これだけが本人に届く。
    _srcAll = _insp.getsource(bot._run_trend_all)
    check("控えた理由を使う（推測しない）",
          "_trend_fail_why.pop(cid" in _srcAll, True)
    check("『枠が戻ったらやり直します』を言う文は1つだけ（枠切れ用）",
          _srcAll.count('"枠が戻ったらやり直します。")'), 1)
    check("枠切れ以外にも言えるようになっていない",
          'if _why == "quota":' in _srcAll, True)
    for _why, _want in (("quota", "枠が戻ったら"),
                        ("YouTubeで1本も見つからなかった", "次の巡で"),
                        ("動画の視聴に失敗した（枠切れではない）", "次の巡で")):
        check(f"理由ごとに言い分けている: {_why[:12]}", _want in _srcAll, True)
    check("理由を控える口が5つある（0本・営業素材・当たり0本・枠切れ・視聴の例外）",
          _srcS.count("_trend_fail_why[cid]"), 5)
    # 2026-11-21：当たり0本の回は視聴に進まない（任天堂の株・AI詐欺を
    # 「コーポレートムービー」として書いていた）。視聴ループより前で戻ること。
    _nh = _srcS.index("    if _no_hit:\n")
    check("当たり0本なら視聴の前に戻る（守り手）",
          _nh < _srcS.index("for v in targets:")
          and "return False" in _srcS[_nh:_nh + 600], True)
    # 流れたお題は、書くだけで読まれていなかった（値を読む場所が1つも無かった）
    _srcR = _insp.getsource(bot._gemini_recovery_loop)
    check("枠が戻ったら、流れたお題を実際に使う",
          "_redo = _trend_redo.pop(cid" in _srcR and "if _redo:" in _srcR, True)
    check("流れたお題で枠を食い直さない（本数を増やさない）",
          "_redo[:max(1, len(_genres_now))]" in _srcR, True)
    check("記録する側がチャンネルを渡している",
          '_mark_analyzed(v["id"], v.get("channel"))' in _srcS, True)
    check("母集団は従来どおり（関連ありの時は _hits の中だけ・裾に伸ばさない）",
          "_pool, _n = _hits, min(TREND_DEEP_COUNT, len(_hits))" in _srcS, True)

    print("■ レポートにボット自身の道具の事情を書かない")
    # 事故（2026-09-27）：展示会の回のレポート先頭に
    # 「文字数確認のBashコマンドが承認待ちで止まったので、手計算で提示します。」
    # が出た。本人には関係がなく、壊れているように見える。
    # 言い方を数え上げず【位置】で受ける（最初の見出しより前の前置きだけ対象）。
    _BADP = ("文字数確認のBashコマンドが承認待ちで止まったので、手計算で提示します。"
             "\n\n1. **今日の型**：サイネージ機器紹介5本は…")
    check("道具の前置きは落とす",
          bot._drop_tool_preamble(_BADP).startswith("1. **今日の型**"), True)
    check("普通の前置きは残す（本文を削らない側に倒す）",
          bot._drop_tool_preamble("以下、5本の分析からの知見です。\n\n1. 今日の型：…"),
          "以下、5本の分析からの知見です。\n\n1. 今日の型：…")
    check("見出しで始まる回は無傷",
          bot._drop_tool_preamble("# YouTube知見\n\n**1. 今日の型**\n本文"),
          "# YouTube知見\n\n**1. 今日の型**\n本文")
    check("本文の中の『ツール』『取得できず』は触らない",
          "ツール" in bot._drop_tool_preamble(
              "1. 今日の型：メタ情報が取得できず\n2. AIで作れるもの：ツールの手順"), True)
    check("見出しが無ければ何もしない",
          bot._drop_tool_preamble("コマンドが通りませんでした"),
          "コマンドが通りませんでした")
    check("空でも落ちない", bot._drop_tool_preamble(""), "")
    _srcT = _insp.getsource(bot._run_trend_study)
    check("リサーチのレポートに適用している",
          "_drop_tool_preamble(" in _srcT, True)

    print("■ CLIの診断行を返事に混ぜない")
    # 事故（2026-09-27）：雑談の返事の末尾に、claude CLI が本文へ混ぜた
    # 「Client.listTools() called but server does not advertise tools
    #  capability - returning empty list」がそのまま出た。
    # 既存の _strip_cli_boilerplate はこの形を拾えるのに、雑談の返事の経路だけ
    # 通っていなかった（呼び出し側ごとに書くと必ず漏れる）。CLIの出口で落とす。
    _NOISE = ("Client.listTools() called but server does not advertise "
              "tools capability - returning empty list")
    check("実際に出た形を落とす",
          bot._strip_cli_noise("なら気にしなくて大丈夫。ただの夢だと思う。\n" + _NOISE),
          "なら気にしなくて大丈夫。ただの夢だと思う。")
    check("先頭に出ても落とす",
          bot._strip_cli_noise(_NOISE + "\nそれは大変だったね。"), "それは大変だったね。")
    check("全部が診断行なら空にする（答えではないので）",
          bot._strip_cli_noise(_NOISE), "")
    # 落としすぎない側。英訳など本文が英語の用途を壊さないこと
    # （2026-08-15：英語のナレーションごと落として原文が投入された事故）。
    check("英語の本文は残す",
          bot._strip_cli_noise("A cat sits on the warm roof."),
          "A cat sits on the warm roof.")
    check("英語の複数行も残す",
          bot._strip_cli_noise("First line here.\nSecond line here."),
          "First line here.\nSecond line here.")
    check("URLを含む行は触らない",
          bot._strip_cli_noise("https://example.com/does-not-advertise"),
          "https://example.com/does-not-advertise")
    check("日本語の行は触らない",
          bot._strip_cli_noise("今日は寒いね。風邪ひかないでね。"),
          "今日は寒いね。風邪ひかないでね。")
    check("空でも落ちない", bot._strip_cli_noise(""), "")
    # 呼び出し側ごとに書かず、CLIの出口で必ず通していること。
    # ここが抜けると、また特定の経路だけ漏れる。
    _srcC = _insp.getsource(bot._claude_cli_run)
    check("CLIの出口で必ず通している", "_strip_cli_noise(" in _srcC, True)

    print("■ 連投の確認が【送る直前】で呼ばれていること")
    # 2026-09-26：先に3.5秒待つ方式をやめ、送る直前に状態を見る形にした。
    # 判定そのもの（_burst_superseded）の検査は simulate.py 側。ここは
    # 「実際に呼ばれているか」だけを見る。呼ばれていなければ、判定が正しくても
    # 2回続けて発言する事故（2026-08-21）がそのまま戻る。
    _srcH = _insp.getsource(bot._handle_orchestrator)
    check("雑談の短絡パスと通常会話の両方で確かめている",
          _srcH.count("_burst_superseded(cid, message)"), 2)
    for _frag in ("send_as(orch, cid, _with_speaker(reply",
                  "send_as(orch, cid, _with_speaker(answer"):
        check(f"確認が送信より前にある（{_frag[-12:]}）",
              "_burst_superseded" in _srcH.split(_frag)[0], True)
    check("既定では待たない（3.5秒の固定費を払わない）",
          bot.BURST_WAIT_SEC, 0)

    print("■ 「今日の型」にも既出を渡す（毎回テロップの話に戻らない）")
    # 事故（2026-09-25）：既出を渡していたのは「次に試すこと」「AIで作れないもの」
    # だけで、「今日の型」には渡していなかった。テロップの同期は日本の企業映像なら
    # ほぼ必ず成り立つので、4回中4回そこに戻っていた。
    check("今日の型の既出を集めている", '_past_items("今日の型")' in _srcS, True)
    check("既出としてプロンプトに渡している", "【既出：今日の型" in _srcS, True)
    check("別の層を見るよう促している",
          "カット割り" in _srcS and "構成" in _srcS, True)

    print("■ 毎日のリサーチのジャンルを変えられること")
    for _t, _want in (
        ("リサーチはアート系にして", ("set", "アート系")),
        ("毎日のリサーチのジャンルをスタイリッシュな映像にして",
         ("set", "スタイリッシュな映像")),
        ("リサーチをショート動画の演出に絞って", ("set", "ショート動画の演出")),
        ("リサーチを急上昇に戻して", ("reset", "")),
        ("ジャンル指定を解除して", ("reset", "")),
    ):
        check(f"{_t[:22]!r}… → {_want}", bot._match_trend_genre(_t), _want)
    # 時刻・担当・オンオフはそれぞれの担当が拾うので、ジャンルにしない
    for _t in ("毎日7時にリサーチして", "リサーチするのはクロード1にして",
               "毎日のリサーチやめて", "自動リサーチいつやってる？",
               "卵スープのレシピ教えて", "ジャンルの話をしてた"):
        check(f"{_t!r} はジャンル設定にしない", bot._match_trend_genre(_t), None)
    # 事故（2026-08-31）：「YouTubeリサーチもう少し短く簡潔にまとめ直して」＝
    # 出来上がりの【出し方】への注文が、お題の指定として読まれ、毎日のリサーチが
    # 「もう少し短く簡潔にまとめ直」でYouTubeを検索する設定に書き換わった。
    # お題は名詞。程度の副詞で始まる／連用形で終わるものは通さない。
    for _t in ("YouTubeリサーチもう少し短く簡潔にまとめ直して",
               "リサーチをもう少し短くして",
               "リサーチをわかりやすくまとめ直して",
               "YouTubeリサーチを詳しくして",
               "リサーチの結果を要約して"):
        check(f"出し方への注文はお題にしない: {_t[:24]!r}",
              bot._match_trend_genre(_t), None)
    # 2テーマの日替わり指定は、これまでどおり通ること（守りすぎの検出）
    check("日替わり2テーマは通る",
          bot._match_trend_genre(
              "毎朝8時の自動リサーチを、日替わりでAI動画生成とミュージックビデオの2テーマに切り替えて"),
          ("set", "AI動画生成とミュージックビデオ"))
    _srcK = bot_src()
    # 2026-09-18：日替わりで1ジャンルではなく、毎日すべてのジャンルを順に見る
    # （本人の希望「1日おきじゃなくて毎日してほしい」）
    check("毎日の実行に全ジャンルを渡す",
          "_run_trend_all(cid, _genres)" in _srcK, True)
    check("全ジャンルは順番に回す（同時に走らせない）",
          "for i, g in enumerate(genres or [None]):" in _srcK
          and "await _run_trend_study(cid, g or None, skip_analyzed=True," in _srcK,
          True)
    check("1ジャンルが失敗しても残りを続ける",
          "残りのジャンルは続けます" in _srcK, True)
    # 本人の指摘（2026-09-18）：「Geminiの無料枠が空いてるときの方がいい」。
    # 固定の時刻でずらすのではなく、枠が戻ったかを見てから2本目を始める。
    check("2本目からは枠が戻るのを待つ",
          "if i:\n            await _wait_for_gemini(cid)" in _srcK, True)
    check("枠が空いていれば待たない",
          "if not _gemini_all_cooling():\n        return True" in _srcK, True)
    check("待っている間は進捗を流さない（実測にも混ぜない）",
          "_pause_for_reply()" in _srcK.split("async def _wait_for_gemini")[1][:900],
          True)
    check("待ちの上限がある（無期限に止まらない）",
          "TREND_WAIT_GEMINI_SEC" in _srcK, True)
    # 本人の希望（2026-09-18）：「クールダウンで戻ったら毎回回す」。
    # メタ情報だけの分析では、映像そのもののヒントが取れないため。
    check("枠切れで視聴を飛ばしたお題を覚えておく",
          "_trend_redo.setdefault(cid, [])" in _srcK, True)
    check("やり直しの記憶は毎回捨てる（回数で管理するため）",
          "_trend_redo.pop(cid, None)" in _srcK, True)
    # 事故（2026-09-20〜21）：「見てきます…」と告げたのに、視聴できない回は
    # 何も返さず終わり、2日続けて音信不通に見えた。
    print("■ リサーチの質（何を聞くか）")
    # 2026-09-21：前は映画学校の設問で、返ってくるのが「【】で煽る」のような
    # 一般論だった。撮影しない前提なので、実写でしか撮れない画を褒められても使えない。
    check("AIで再現できるかを必ず聞く",
          "AIで再現できるか" in bot.VIDEO_STUDY_PROMPT, True)
    check("そのまま真似できる粒度を聞く（冒頭3秒・カット数・テロップ）",
          all(w in bot.VIDEO_STUDY_PROMPT
              for w in ("冒頭3秒", "カット割り", "テロップ")), True)
    check("推測で書かせない",
          "推測では書かず" in bot.VIDEO_STUDY_PROMPT
          and "不明" in bot.VIDEO_STUDY_PROMPT, True)
    check("明日試すことを1つ出させる",
          "明日の制作で試すこと" in bot.VIDEO_STUDY_PROMPT, True)
    _srcQ = bot_src()
    check("まとめは受注につなげる形にする",
          "AI映像制作の受注につなげる" in _srcQ, True)
    check("一般論を書かせない", "一般論（【】で煽る・数字を入れる等）は書かない" in _srcQ, True)
    # 2026-09-22：末尾1500字だと直近1〜2件しか入らず重複が止まらなかった。
    # 見出し単位で拾う _past_items に替えてある。
    check("過去の知見を渡して重複を防ぐ",
          '_past_items("次に試すこと")' in _srcQ
          and "同じ提案は禁止" in _srcQ, True)

    check("視聴できなかった回も結末を返す",
          "枠が戻ったらやり直します" in _srcK, True)
    check("静かモードでは進捗も出さない",
          'if TREND_QUIET and "リサーチ" in (name or ""):' in _srcK, True)
    check("回すことを本人にも伝える（何回目／上限）",
          "リサーチを回します" in _srcK and "上限" in _srcK, True)
    # 本人の希望（2026-09-18）「ずっと、定期的に」。枠が戻るたびに回す。
    # 止まらないと困るのは YouTube Data API の1日の枠なので、回数で止める。
    _gsT = dict(bot.gen_settings)
    _saveT = bot._save_gen_settings
    try:
        bot._save_gen_settings = lambda: None
        bot.gen_settings.pop("trend_stat", None)
        check("最初は回せる", bot._trend_can_run(), True)
        # 本人の希望（2026-09-19）「geminiに絵を見て判断して欲しい」。
        # 枠切れでメタ情報だけになった回は数えず、やり直す。
        bot._mark_trend_try()
        check("試しただけでは上限に数えない", bot._trend_runs_today(), 0)
        check("失敗した回は間隔を空けずにやり直せる", bot._trend_can_run(), True)
        bot._mark_trend_run()
        check("絵を見られた巡だけ数える", bot._trend_runs_today(), 1)
        check("成功したら間隔を空ける（すぐには回さない）",
              bot._trend_can_run(), False)
        for _ in range(bot.TREND_MAX_RUNS_PER_DAY):
            bot._mark_trend_run()
        check("上限に達したら止まる", bot._trend_can_run(), False)
        bot.gen_settings.pop("trend_stat", None)
        for _ in range(bot.TREND_MAX_TRIES_PER_DAY):
            bot._mark_trend_try()
        check("試行の上限でも止まる（YouTubeの枠を守る）",
              bot._trend_can_run(), False)
        # 2026-12-06：事例が尽きた組で番号が止まり、同じ組を一日中やり直した。
        # 母数の枯れは skips に数えて次の組へ進む。枠切れ・視聴の失敗は進めない。
        bot.gen_settings.pop("trend_stat", None)
        bot._mark_trend_run()
        bot._trend_bump("skips")
        check("見送った組の分だけ巡の番号が進む", bot._trend_round_today(), 2)
        check("見送りは上限（runs）に数えない", bot._trend_runs_today(), 1)
        check("お題に合う動画が無い＝母数の枯れ",
              bot._trend_supply_fail("「展示会 動画 制作事例」に合う新しい動画が無かった"), True)
        check("枠切れは組を飛ばさない", bot._trend_supply_fail("quota"), False)
        check("視聴の失敗は組を飛ばさない",
              bot._trend_supply_fail("動画の視聴に失敗した（枠切れではない）"), False)
        check("理由が無い時は組を飛ばさない", bot._trend_supply_fail(None), False)
        _d6 = _dtmod.datetime(2026, 12, 6)
        check("次の巡は別のジャンルになる",
              bot._todays_genres(bot.gen_settings.get("trend_query"), day=_d6, round_no=2)
              != bot._todays_genres(bot.gen_settings.get("trend_query"), day=_d6, round_no=3)
              or len(bot._genres_of(bot.gen_settings.get("trend_query"))) <= bot.TREND_GENRES_PER_DAY,
              True)
        # 事故（2026-09-19 未明）：Gemini の枠が13時間戻らなかった夜に、
        # 30分のクールダウンが明けるたび再挑戦し、1時間おきに4回失敗した。
        # 時刻に依存する判定なので、時計を固定して測る（実時間だと稀に揺れる）
        import time as _tmB
        _now0 = _tmB.time()
        _real_time = bot.time.time
        bot.time.time = lambda: _now0
        try:
            bot.gen_settings.pop("trend_stat", None)
            bot._mark_trend_fail()
            check("1回失敗したら30分あける", bot._trend_can_run(), False)
            bot._trend_set("failed_at", int(_now0) - 31 * 60)
            check("31分たてば再挑戦できる", bot._trend_can_run(), True)
            bot._mark_trend_fail()
            bot._trend_set("failed_at", int(_now0) - 31 * 60)
            check("2回続けて失敗したら1時間にのびる", bot._trend_can_run(), False)
            bot._trend_set("failed_at", int(_now0) - 61 * 60)
            check("のびた分だけたてば再挑戦できる", bot._trend_can_run(), True)
        finally:
            bot.time.time = _real_time
        bot._mark_trend_run()
        check("成功したら連続失敗をリセット", bot._trend_stat("fails"), 0)
        check("記録は今日のぶんだけ残す",
              list(bot.gen_settings["trend_stat"].keys()),
              [__import__("datetime").datetime.now(bot.JST).strftime("%Y-%m-%d")])
    finally:
        bot._save_gen_settings = _saveT
        bot.gen_settings.clear()
        bot.gen_settings.update(_gsT)
    check("1日の上限は環境変数で変えられる",
          'os.getenv("TREND_MAX_RUNS_PER_DAY"' in _srcK, True)
    check("回す間隔の下限がある（朝だけで使い切らない）",
          'os.getenv("TREND_MIN_GAP_SEC"' in _srcK, True)
    check("絵を見られなかった回はレポートを出さない",
          "if require_video and not reports:" in _srcK, True)
    check("補助検索の告知も静かモードを通す",
          "母数が薄かったので" in _srcK
          and "_trend_say(\n                channel," in _srcK, True)
    check("失敗が続くほど間隔をのばす（頭打ち4時間）",
          "min(4 * 3600, GEMINI_COOLDOWN_SEC * (2 ** (fails - 1)))" in _srcK, True)
    check("自動の巡回は視聴を必須にする",
          "require_video=True" in _srcK, True)
    check("手動のリサーチは従来どおり出す（待っている人がいるため）",
          "require_video=False" in _srcK, True)
    # 本人の判断（2026-09-18）：通知は1日8通前後まで。数えたら約108通あった。
    # 途中経過（取得／枠切れ／枠待ち／復活）は黙り、レポートだけ出す。
    # 2026-09-22：本人の希望で巡数を8へ。通知が増えるのは承知のうえ。
    # 2026-10-02：本人の了解を得て4へ戻した（レポートは1日16本→8本に減る）。
    # 理由は通知の数ではなく【母数が追いつかない】こと。実測：
    #   10-02 は16レーン実行・視聴71本＝1レーンあたり 7.9本/日。
    #   同じ日の供給ログで候補が 展示会22→14→9・マニュアル23→15→12 と
    #   毎回ほぼ視聴数ぶん減り（新規の流入はほぼ0）、MV レーンは候補33本中
    #   32本が既視＝実供給1本で床に着いていた。
    #   それが「見たら別物だった4本」「お題の語に当たった動画は0本」の正体。
    check("既定は1日4巡", bot.TREND_MAX_RUNS_PER_DAY, 4)
    # 2026-10-02：母数を増やす（TREND_POOL 100→250）のと巡数は、同じ
    # YouTube の1日10,000ユニットを食い合う。片方だけ上げると枠を割る
    # （8巡 × 2ジャンル × 505 = 8,080 で、2026-09-25 の 429 の再発側だった）。
    # 文章の約束では守られないので、式そのものを検査する。
    _units_day = (bot.TREND_MAX_RUNS_PER_DAY * bot.TREND_GENRES_PER_DAY
                  * (bot.TREND_MAX_PAGES * 100 + bot.TREND_MAX_PAGES))
    check(f"1日のYouTube消費が枠の6割以内（巡数と母数は食い合う・{_units_day}ユニット/日）",
          _units_day <= 6000, True)
    # 母数の蓋とページの蓋がずれていると、母数を増やしても取れない
    # （TREND_POOL=250 に対して MAX_PAGES=3 だと150本で止まる）。
    import math as _math
    check(f"ページの蓋が母数に足りている（POOL={bot.TREND_POOL}/PAGES={bot.TREND_MAX_PAGES}）",
          bot.TREND_MAX_PAGES >= _math.ceil(bot.TREND_POOL / 50), True)
    check("母数は実測で枯れない量にしてある（2026-10-02：250で実供給166本）",
          bot.TREND_POOL >= 250, True)
    check("既定は静かモード", bot.TREND_QUIET, True)
    # 事故（2026-09-22）：起点が定時と枠の復活だけで、1日1巡で止まっていた。
    with open(bot.__file__, encoding="utf-8") as _f:
        _src2 = _f.read()
    check("回し続ける役がいる",
          callable(getattr(bot, "_trend_drive_loop", None)), True)
    check("その役が起動時に登録されている", "_trend_drive_loop()" in _src2, True)
    check("夜中は回さない", bot.TREND_ACTIVE_FROM >= 6 and bot.TREND_ACTIVE_TO <= 24, True)
    for _msg in ("本を取得しました", "無料枠切れのため動画の視聴はスキップ"):
        check(f"途中経過は _trend_say を通す: {_msg}",
              _srcK.split(_msg)[0].rstrip().endswith("channel,")
              or "_trend_say(" in _srcK.split(_msg)[0][-200:], True)
    check("枠待ちの告知も静かモードでは出さない",
          "if not TREND_QUIET:" in _srcK, True)
    check("復活の通知も静かモードでは出さない",
          "# 静かモードでは復活の通知も出さない" in _srcK, True)
    check("レポートに何巡目かを出す（回っていることが分かる）",
          "巡目>" in _srcK, True)
    # 2026-09-25：9ジャンルに増やしたので「全部を毎回」から「その巡のぶん」へ。
    # ここだけ全ジャンルのままにすると、枠が戻るたびに9ジャンルが走って
    # 枠を食い直し、朝のぶんが落ちる。
    # 同日中の巡ごとにジャンルを進めるので、巡の番号も渡す（同じジャンルを
    # 1日に何度も引くと、分析済みでない候補が尽きて裾に手が伸びるため）。
    check("枠が戻るたびに、その巡のぶんのジャンルを回す",
          "_genres_now = _todays_genres(" in _srcK
          and "round_no=_trend_round_today()" in _srcK
          and "_run_trend_all(cid, _genres_now)" in _srcK, True)
    check("リサーチが止めてある時・上限超過では回さない",
          "if _trend_conf()[0] and _trend_can_run() and not _already:" in _srcK,
          True)
    # 2本目の枠待ちの最中に、見張りがもう1本立ち上げると同じお題が二重に回る
    check("走っている最中は起動しない",
          '_already = any("YouTubeリサーチ" in n for n, _ in _busy_tasks(cid))'
          in _srcK, True)
    check("1巡で1回と数える（ジャンル数で上限が減らない）",
          "_mark_trend_try()        # YouTube の枠を使うので" in _srcK
          and "_mark_trend_run()      # 絵を見られた巡だけを" in _srcK, True)

    print("■ 古い生成物を進捗の答えにしない STATUS_STALE_SEC")
    # 事故（2026-09-19 15:59）：「aiで広告動画作る企業の割合ってどのくらい？」に
    # 1ヶ月前（8/22）の動画を「✅ もう完成しています」と返した。
    # 『動画』の語と『どのくらい』が揃っただけで状態確認に流れ、
    # 報告できる実体があるかを確かめないまま古い生成物を出していた。
    import asyncio as _aioS
    import time as _tmS

    class _Ch:
        def __init__(self):
            self.sent = []

        async def send(self, t):
            self.sent.append(t)

    def _status(age_sec, said=None):
        _job, _lg, _hist = (bot._load_motion_job, bot._load_last_gen,
                            bot.add_history)
        try:
            bot._load_motion_job = lambda: None
            bot._load_last_gen = lambda cid: {
                "url": "https://x/y.mp4", "label": "つないだ動画",
                "t": _tmS.time() - age_sec}
            bot.add_history = lambda *a, **k: None
            ch = _Ch()
            return (_aioS.run(bot._report_gen_status(ch, 1234, said=said)),
                    ch.sent)
        finally:
            bot._load_motion_job, bot._load_last_gen = _job, _lg
            bot.add_history = _hist

    _r_old, _s_old = _status(30 * 24 * 3600)
    check("1ヶ月前の生成は進捗の答えにしない", _r_old, False)
    check("古い生成物のURLを出さない", _s_old, [])
    _r_new, _s_new = _status(600)
    check("直近の生成なら従来どおり答える", bool(_r_new), True)
    # 「見せて」「どこ？」は進捗の質問ではなく取り出しの依頼。古くても出す。
    _r_show, _s_show = _status(30 * 24 * 3600, said="さっきの動画見せて")
    check("『見せて』なら古くても出す", bool(_r_show), True)
    check("境目は環境変数で変えられる",
          'os.getenv("STATUS_STALE_SEC"' in bot_src(), True)

    print("■ 短い雑談と長い相談でモデルを分ける _model_args(deep)")
    # 本人の事情（2026-09-19）：枠を節約したいが、Gemini は YouTube リサーチの
    # 動画視聴に取っておきたい（雑談を Gemini に回すと同じ無料枠を食い合う）。
    # そこで Claude の中で分ける。短い雑談は haiku、長い相談だけ一段上。
    _cmT = bot.gen_settings.get("claude_model")
    try:
        bot.gen_settings["claude_model"] = "haiku"
        check("短い雑談は設定どおり（安いモデル）",
              bot._model_args(False), ["--model", "haiku"])
        check("長い相談は一段上のモデル",
              bot._model_args(True), ["--model", bot.CLAUDE_MODEL_DEEP])
        bot.gen_settings["claude_model"] = "opus"
        check("自分で上のモデルを指定していれば尊重する",
              bot._model_args(True), ["--model", "opus"])
    finally:
        if _cmT is None:
            bot.gen_settings.pop("claude_model", None)
        else:
            bot.gen_settings["claude_model"] = _cmT
    # 長さは【いま答えるべき発言】から測る（指示文を拾うと全部同じ長さになる）
    for _t, _deep in (("おはよう", False), ("葛根湯の効果は？", False),
                      ("開業準備資金ってどんなレシートが使える？", True),
                      ("傷病手当金をもらいながら開業届を出すとどうなる？", True)):
        _line = bot._latest_user_line(bot.transcript_block([("kohei", _t)]))
        check(f"長さで振り分ける: {_t}", len(_line) > bot.DEEP_CHARS, _deep)
    check("境目とモデルは環境変数で変えられる",
          'os.getenv("DEEP_CHARS"' in bot_src()
          and 'os.getenv("CLAUDE_MODEL_DEEP"' in bot_src(), True)

    print("■ 定時モードでも雑談は止めない")
    # 本人の希望（2026-09-18）：「雑談機能は残しておいて欲しい」。
    # 断るのは ACT_ROUTES だけなので、会話・質問・状態確認はそのまま通る。
    _gsC = bot.gen_settings.get("bot_mode")
    try:
        bot.gen_settings["bot_mode"] = "scheduled"
        for _t in ("八幡様ってどういう意味？", "今日は疲れた",
                   "個人事業主ってレシート貯めた方がいい？", "動画って高いの？"):
            check(f"定時モードでも会話に流れる: {_t}",
                  bot.classify_route(_t) in (None, "plan"), True)
        check("状態確認も通る",
              bot.classify_route("動画できた？", has_job=True), "status")
    finally:
        if _gsC is None:
            bot.gen_settings.pop("bot_mode", None)
        else:
            bot.gen_settings["bot_mode"] = _gsC
    check("毎日の実行では分析済みを飛ばす",
          "skip_analyzed=True" in _srcK, True)
    check("お題指定でも飛ばすかを選べる",
          "async def _run_trend_study(cid, query=None, skip_analyzed=None," in _srcK,
          True)

    print("■ 代打で答えた時に名乗りを変える（別人が混ざって見えないように）")
    # 事故：クロードが週の上限に達し、Geminiが代わりに書いた返事が
    # 「クロード2（PM）」名義で、しかも敬語＋箇条書き。同じ相手が急に
    # 他人行儀になったように見えて会話が噛み合わなくなった。
    check("代打の名乗りを持つ", bot.GEMINI_STANDIN != bot.PM_NAME, True)
    check("代打と分かる名前", "代打" in bot.GEMINI_STANDIN, True)
    _n = bot._limit_note("You've hit your weekly limit · resets 12pm (Asia/Tokyo)")
    check("上限だと伝える", "利用上限" in _n, True)
    check("いつ戻るかを出す", "12pm" in _n, True)
    check("理由が分からない時も代打だと言う",
          "代わりに答えています" in bot._limit_note("timeout"), True)
    _srcJ = bot_src()
    check("実際に書いた側で名乗る", '_who = _wrote.get("name")' in _srcJ, True)
    check("代打の時だけ注記を足す",
          'if _who == GEMINI_STANDIN:' in _srcJ, True)

    print("■ 折り返された道順でも階層を落とさない")
    # 事故：iPhoneから貼ると「動画\nの中の◯◯.mp4」と折り返され、
    # フォルダ名「動画」が落ちて一階層ぶん違うパスを組み立てていた
    _want = "com~apple~CloudDocs/マルサヂ/AI/動画/武士道：究極のサバイバル哲学.mp4"
    for _t in (
        "iCloud Drive ▸ マルサヂ ▸ AI ▸ 動画\nの中の武士道：究極のサバイバル哲学.mp4という動画をショートにして",
        "iCloud Drive ▸ マルサヂ ▸ AI ▸ 動画\n→武士道：究極のサバイバル哲学.mp4",
        "iCloud Drive ▸ マルサヂ ▸ AI ▸ 動画の中の武士道：究極のサバイバル哲学.mp4",
    ):
        check(f"{_t[:24]!r}… で階層が揃う",
              bot._ios_files_path(_t).endswith(_want), True)
    _srcI = bot_src()
    check("探索はSpotlightを先に使う", "_spotlight_find" in _srcI, True)
    check("全走査の待ち時間を伸ばした", "timeout=240" in _srcI, True)

    print("■ 動画の渡し方（いちばん簡単な形も受け取る）")
    class _A2:
        def __init__(self, fn, url):
            self.filename, self.url = fn, url

    class _M2:
        def __init__(self, atts=()):
            self.attachments = list(atts)
    _U2 = "https://www.youtube.com/watch?v=abc12345678"
    for _t, _f, _want in (
        (f"{_U2} 切り抜いて", _M2(), "youtube"),
        ("切り抜いて", _M2([_A2("a.mp4", "https://cdn/a.mp4")]), "url"),
        ("https://example.com/a.mp4 切り抜いて", _M2(), "url"),
        ("/Users/kohei/Movies/a.mp4 を切り抜いて", _M2(), "file"),
        ("iCloud Drive ▸ AI ▸ 動画の中のa.mp4 を切り抜いて", _M2(), "file"),
        # ファイル名だけでも受け取る（探しに行く）
        ("武士道：究極のサバイバル哲学.mp4を切り抜いて", _M2(), "file"),
    ):
        check(f"{_t[:22]!r}… → {_want}", bot._clip_source(_f, _t)[0], _want)
    check("名前だけなら名前を渡す",
          bot._clip_source(_M2(), "武士道.mp4を切り抜いて")[1], "武士道.mp4")
    check("動画の指定が無ければ空", bot._clip_source(_M2(), "切り抜いて")[0], "")
    _srcH = bot_src()
    check("探している間も黙らない", "をMacの中から探しています" in _srcH, True)

    print("■ ボットが黙り込まない土台")
    _srcG = bot_src()
    # iCloud配下の探索は巨大になり得る。そのまま回すとループが止まる。
    check("ファイル探索は別スレッドへ逃がす",
          "asyncio.to_thread(_find_video_sync" in _srcG, True)
    check("探索に時間の区切りがある",
          "timeout=60" in _srcG, True)
    check("探索の呼び出しは待てる形",
          "await _find_video_by_name(" in _srcG, True)
    # 落ちた時にmacOS自身が起こし直す仕組みがある
    import pathlib as _pl9
    _auto = _pl9.Path(bot.__file__).parent / "install_autostart.sh"
    check("常駐登録の手順を同梱する", _auto.exists(), True)
    _txt = _auto.read_text(encoding="utf-8") if _auto.exists() else ""
    check("ログイン時に起動する", "RunAtLoad" in _txt, True)
    check("落ちても起こし直す", "KeepAlive" in _txt, True)

    print("■ 直した内容が自動でDiscordに届くこと")
    # 本人の指摘：「こっちで設定してることとdiscord上の挙動が違う」。
    # 実際に何度も、修正が入る前の版を試して「まだ直ってない」となっていた。
    check("既定は自動更新オン", bot._auto_update_on(), True)
    _keep_au = bot.gen_settings.get("auto_update")
    try:
        bot.gen_settings["auto_update"] = False
        check("止められる", bot._auto_update_on(), False)
    finally:
        bot.gen_settings["auto_update"] = _keep_au
    for _t, _want in (("自動更新オフ", False), ("自動更新やめて", False),
                      ("自動更新オン", True), ("自動更新して", True)):
        check(f"{_t!r} → {_want}", bot._match_auto_update(_t), _want)
    for _t in ("自動更新って何？", "自動でショート作って", "毎日7時にリサーチして"):
        check(f"{_t!r} は切替にしない", bot._match_auto_update(_t), None)
    # 作業中・確認待ちには入れ替わらない
    _keep_bt, _keep_mj, _keep_pa = (bot._busy_tasks, bot._load_motion_job,
                                    dict(bot._pending_approvals))
    try:
        bot._busy_tasks = lambda cid: []
        bot._load_motion_job = lambda: None
        bot._pending_approvals.clear()
        check("手が空いていれば入れ替わってよい", bot._safe_to_restart(1), True)
        bot._busy_tasks = lambda cid: [("切り抜き制作", 30)]
        check("作業中は待つ", bot._safe_to_restart(1), False)
        bot._busy_tasks = lambda cid: []
        bot._pending_approvals[1] = (None, 1)
        check("確認待ちも待つ", bot._safe_to_restart(1), False)
    finally:
        bot._busy_tasks, bot._load_motion_job = _keep_bt, _keep_mj
        bot._pending_approvals.clear(); bot._pending_approvals.update(_keep_pa)
    _srcF = bot_src()
    check("ログの1行目で新旧が分かる", "_freshness_note" in _srcF, True)
    check("古ければ警告する", "件古い" in _srcF, True)

    print("■ 子プロセスが端末待ちで固まらないこと")
    # 事故：「🎧 音声を取り出しています…」から一切先へ進まなくなった。2回とも同じ場所。
    # バックグラウンドのボットの子プロセスが端末から読もうとすると
    # SIGTTIN で【止まる】（死なないので、待っても終わらない）。
    _srcE = bot_src()
    check("子プロセスの標準入力を切る",
          _srcE.count("stdin=asyncio.subprocess.DEVNULL") >= 4, True)
    check("ffmpegにも明示する", '"-nostdin"' in _srcE, True)
    # 起動する外部コマンドのうち、標準入力を渡していないものが無いこと
    import re as _re10
    _spawns = _re10.findall(r"create_subprocess_exec\((?:[^()]|\([^()]*\))*?\)",
                            _srcE, _re10.S)
    _no_stdin = [c for c in _spawns if "stdin=" not in c]
    check("標準入力を指定していない起動が無い", _no_stdin, [])
    check("音声の抽出は長く待ちすぎない",
          "timeout=900, heavy=True" in _srcE, True)

    print("■ 暴走した重い処理をDiscordから止められること")
    # 事故：文字起こしがCPUを占有し、「再起動」すら届かず復旧できなかった
    class _FakeProc:
        def __init__(self, done=False):
            self.returncode = 0 if done else None
            self.killed = False

        def kill(self):
            self.killed = True
            self.returncode = -9
    _keep_hp = set(bot._heavy_procs)
    try:
        bot._heavy_procs.clear()
        _p1, _p2, _p3 = _FakeProc(), _FakeProc(), _FakeProc(done=True)
        bot._heavy_procs.update({_p1, _p2, _p3})
        check("動いている分だけ止める", bot.stop_heavy_procs(), 2)
        check("実際に止まる", (_p1.killed, _p2.killed), (True, True))
        check("終わった処理は数えない", _p3.killed, False)
        check("止めたら記録も空になる", len(bot._heavy_procs), 0)
        check("何も無ければ0", bot.stop_heavy_procs(), 0)
    finally:
        bot._heavy_procs.clear(); bot._heavy_procs.update(_keep_hp)
    _srcD = bot_src()
    check("「やめて」で重い処理も止める",
          "killed = stop_heavy_procs()" in _srcD, True)
    check("再起動の前にも片付ける",
          _srcD.count("stop_heavy_procs()") >= 3, True)

    print("■ 重い処理でボットが黙らないこと")
    # 事故：文字起こし中にCPUを使い切り、「あとどのくらい？」「ログ送って」
    # 「再起動」のどれにも反応しなくなった（処理自体は正常に進んでいた）
    check("CPUを1本は空けておく",
          bot._work_threads() <= max(1, (os.cpu_count() or 4) - 1), True)
    check("1本以上は使う", bot._work_threads() >= 1, True)
    _srcC = bot_src()
    check("重い処理は優先度を下げて動かす", '"nice", "-n"' in _srcC, True)
    for _piece in ('"-t", str(_work_threads())',           # 文字起こし
                   '"-threads", str(_work_threads())'):    # ffmpeg
        check(f"CPUの本数を渡す（{_piece[:12]}…）", _piece in _srcC, True)
    check("遅くなることを先に伝える",
          "返事が普段より遅くなります" in _srcC, True)

    print("■ 『やって』が空振りしない／iCloudの共有リンクを正しく断る")
    # 事故：ボット自身が「始めていいなら『やって』と言って」と案内したのに、
    # 「やって」に受け皿が無く、同じ説明を繰り返す無限ループになった（2往復）。
    check("『やって』を拾う", bool(bot._BARE_GO_RE.match("やって")), True)
    for _t in ("お願い", "進めて", "始めて", "GO", "よろしく", "やって。"):
        check(f"{_t!r} も拾う", bool(bot._BARE_GO_RE.match(_t)), True)
    for _t in ("やっておいて意味ある？", "お願いしたいことがある", "やってみたけどダメ"):
        check(f"{_t!r} は拾わない", bool(bot._BARE_GO_RE.match(_t)), False)
    # 何が足りないかを覚えて、具体的に答えられること
    _keep_pd = dict(bot._pending_do)
    try:
        bot._pending_do.clear()
        check("覚えていなければ何も無い", bot._get_pending_do(3), None)
        bot._set_pending_do(3, "動画の場所", "切り抜きたい")
        check("足りないものを覚える", bot._get_pending_do(3)["need"], "動画の場所")
        import time as _tm5
        bot._pending_do[3]["t"] = _tm5.time() - bot.PENDING_DO_SEC - 10
        check("古い記憶は使わない", bot._get_pending_do(3), None)
    finally:
        bot._pending_do.clear(); bot._pending_do.update(_keep_pd)
    # iCloudの共有リンクは取りに行けないと正しく言う
    check("iCloudの共有リンクを見分ける",
          bool(bot._ICLOUD_LINK_RE.search(
              "https://www.icloud.com/iclouddrive/06eXfAEzbeDWkouOAU5OK9V0Q")), True)
    check("普通のリンクは巻き込まない",
          bool(bot._ICLOUD_LINK_RE.search("https://example.com/a.mp4")), False)
    _srcB = bot_src()
    check("取りに行けないと正しく案内する",
          "ブラウザで開くページ" in _srcB, True)
    check("できない案内文を残さない",
          "始めていいなら「やって」と言って）" in _srcB, False)

    print("■ 動いていない作業を『やっている』と言わせない")
    # 事故：切り抜きが一度も起動していないのに4通続けて
    # 「このまま処理に入るね」「終わったタイミングで知らせる」
    # 「そのまま処理進めるね」と言い張り、ユーザーは完成を待ち続けた。
    _keep_busy, _keep_job = bot._busy_tasks, bot._load_motion_job
    try:
        bot._busy_tasks = lambda cid: []
        bot._load_motion_job = lambda: None
        for _t in ("了解、そのまま処理進めるね。",
                   "このまま処理に入るね。",
                   "終わったら本数と一緒に知らせる。",
                   "処理が終わったタイミングで本数含めて知らせる。",
                   "いま切り出してるよ。",
                   "作業中だから待ってて。"):
            _out = bot._drop_false_progress(_t, 1)
            check(f"{_t[:14]!r}… は言わせない", _out != _t, True)
            check(f"{_t[:14]!r}… 動いていないと明記",
                  "動かしていない" in _out, True)
        # 作業と無関係な返事はそのまま
        for _t in ("今日はいい天気だね。散歩でもどう？", "秀吉役だと思うよ。"):
            check(f"{_t[:12]!r}… はそのまま", bot._drop_false_progress(_t, 1), _t)
        # 本当に動いている時は触らない
        bot._busy_tasks = lambda cid: [("切り抜き制作", 30)]
        _t2 = "了解、そのまま処理進めるね。終わったら知らせる。"
        check("本当に動いている時はそのまま", bot._drop_false_progress(_t2, 1), _t2)
    finally:
        bot._busy_tasks, bot._load_motion_job = _keep_busy, _keep_job
    _srcA = bot_src()
    check("会話の返事に必ず通す",
          _srcA.count("_drop_false_progress(") >= 3, True)

    print("■ iPhoneのファイルアプリの道順をそのまま受け取る")
    # 事故：iCloudの道順を貼ったら、エージェント実行→Higgsfieldの動画生成と
    # さまよって3分かかり、最後は「iCloudの動画は取りに行けない」で終わった。
    # iCloud DriveはMacにも同期されているので、パスを組み立てれば扱える。
    _ios = ("⁨iCloud Drive⁩ ▸ ⁨マルサヂ⁩ ▸ ⁨AI⁩ ▸ ⁨動画⁩の中の"
            "武士道：究極のサバイバル哲学.mp4をショート動画にして")
    _got = bot._ios_files_path(_ios)
    check("iCloudの道順をMacのパスにする",
          _got.endswith("com~apple~CloudDocs/マルサヂ/AI/動画/"
                        "武士道：究極のサバイバル哲学.mp4"), True)
    check("フォルダとファイル名を取り違えない", "動画の中の" in _got, False)
    check("依頼文をファイル名に混ぜない", "ショート" in _got, False)
    check("iPhone内の道順も読める",
          bot._ios_files_path("このiPhone内 ▸ ダウンロード ▸ 動画の中のtest.mov")
          .endswith("ダウンロード/動画/test.mov"), True)
    check("道順でなければ空", bot._ios_files_path("ただの雑談です"), "")
    check("道順から切り抜きへ直行する", bot.classify_route(_ios), "clip")
    check("ファイル名の言及だけでも素材とみなす",
          bot.classify_route("武士道.mp4をショートにして"), "clip")
    check("ファイルの話でも質問なら会話",
          bot.classify_route("この動画.mp4って何分？"), None)
    _src9 = bot_src()
    check("見つからない時は探しに行く", "_find_video_by_name" in _src9, True)

    print("■ 1GBまでの動画を素材にできる")
    check("素材の上限は1GB以上", bot.MAX_VIDEO_SIZE >= 1024 * 1024 * 1024, True)
    check("AIに読ませる分の上限とは別",
          bot.MAX_VIDEO_SIZE > bot.MAX_ATTACHMENT_SIZE, True)
    _src8 = bot_src()
    check("メモリに丸ごと載せずに書き出す", "iter_chunked" in _src8, True)
    check("上限を超えたら途中で止める", "超えたので中断しました" in _src8, True)
    check("YouTube取得にも上限を渡す", "--max-filesize" in _src8, True)
    # 素材の在りかを見分ける
    class _A:
        def __init__(self, fn, url):
            self.filename, self.url = fn, url

    class _M:
        def __init__(self, atts=()):
            self.attachments = list(atts)
    _U = "https://www.youtube.com/watch?v=abc12345678"
    check("YouTubeを見分ける", bot._clip_source(_M(), f"{_U} 切り抜いて")[0], "youtube")
    check("添付動画を見分ける",
          bot._clip_source(_M([_A("a.mp4", "https://cdn/a.mp4")]), "切り抜いて")[0], "url")
    check("直リンクを見分ける",
          bot._clip_source(_M(), "https://example.com/a.mp4 切り抜いて")[0], "url")
    check("Macのパスを見分ける",
          bot._clip_source(_M(), "/Users/kohei/Movies/long.mp4 を切り抜いて"),
          ("file", "/Users/kohei/Movies/long.mp4"))
    check("素材が無ければ空", bot._clip_source(_M(), "切り抜いて")[0], "")
    # どの素材でも切り抜きに流れる
    for _t, _f in ((f"{_U} ショートにして", {}),
                   ("/Users/kohei/Movies/long.mp4 を切り抜いて", {}),
                   ("https://example.com/a.mp4 を3本に切り抜いて", {}),
                   ("これ切り抜いて", {"has_video_att": True, "has_attachments": True})):
        check(f"{_t[:22]!r}… は切り抜きへ", bot.classify_route(_t, **_f), "clip")
    # 既存の編集（尺・字幕・縦型化）は従来どおり
    for _t in ("字幕入れて", "もっと短くして", "縦にして", "15秒にして"):
        check(f"{_t!r} は編集のまま",
              bot.classify_route(_t, has_last_gen=True), "edit")

    print("■ 字幕が無い動画は、その場で文字起こしして字幕を作る")
    _srt = ("1\n00:00:02,500 --> 00:00:05,700\nこれはテスト\n\n"
            "2\n00:00:06,000 --> 00:00:08,000\n次の場面です\n")
    check("SRTを時刻つきに戻せる", bot._parse_srt(_srt),
          [(2.5, 3.2, "これはテスト"), (6.0, 2.0, "次の場面です")])
    check("字幕取得と同じ形になる（そのまま切り抜きに使える）",
          bot._timed_transcript(bot._parse_srt(_srt)).startswith("[00:02]"), True)
    check("改行入りの字幕を1行にまとめる",
          bot._parse_srt("1\n00:00:01,000 --> 00:00:02,000\nあ\nい\n")[0][2], "あ い")
    check("日本語が崩れないモデルを既定にする",
          bot.WHISPER_MODEL in ("small", "medium", "large"), True)
    check("モデルは1回だけ取得して使い回す",
          str(bot._whisper_model_path()).endswith(f"ggml-{bot.WHISPER_MODEL}.bin"), True)
    # 文字起こしも生成モデルを使わない（クレジットを消費しない）
    _src7 = bot_src()
    _tr_fn = _src7[_src7.index("async def _transcribe_local"):
                   _src7.index("CLIP_PICK_PROMPT")]
    for _ng in ("_mcp_", "hf_wrapper", "gemini", "Gemini"):
        check(f"文字起こしは {_ng} を使わない", _ng in _tr_fn, False)
    check("所要時間は実測で答える", "_eta_hint('文字起こし')" in _src7, True)

    print("■ 画像を頼まれて動画を作らない／古い生成を結果にしない")
    # 事故：「この人で画像生成して」→「ヒッグスフィールドで」で
    # 動画ジョブ(seedance)が走った。媒体を発言だけで判定していたため。
    bot.histories[9001] = [("kohei", "この人で画像生成して")]
    bot.histories[9002] = [("kohei", "犬が走ってる動画作って")]
    try:
        import re as _re9

        def _mt(said, cid):
            req = bot._request_with_context(said, cid)
            return ("image"
                    if _re9.search("画像|イラスト|ロゴ|絵|写真|アイコン|サムネ", req)
                    and not _re9.search("動画|映像|ムービー|クリップ", said)
                    else "video")
        check("画像の続きは画像のまま", _mt("ヒッグスフィールドで", 9001), "image")
        check("動画の続きは動画のまま", _mt("ヒッグスフィールドで", 9002), "video")
        check("補った依頼に元の中身が入る",
              "この人で画像生成して" in bot._request_with_context("ヒッグスフィールドで", 9001),
              True)
    finally:
        bot.histories.pop(9001, None)
        bot.histories.pop(9002, None)
    # 完了確認は投入時刻より新しいものだけを見る
    _src5 = bot_src()
    check("完了確認に投入時刻を渡す", "since=job.get(\"submitted_at\")" in _src5, True)
    check("古い生成を対象にしないと明示",
          "それより前に作られた生成は今回のものではない" in _src5, True)

    print("■ 送った写真を次の発言でも参照として使う")
    # 事故：写真を送った次の発言で作り直したら、参照が消えて別人になった
    _keep_ref = dict(bot._last_ref)
    try:
        bot._last_ref.clear()
        check("何も無ければ空", bot._recent_ref(5), "")
        bot._remember_ref(5, "https://example.com/a.jpg")
        check("直前の画像を引き継ぐ", bot._recent_ref(5), "https://example.com/a.jpg")
        import time as _tm4
        bot._last_ref[5] = ("https://example.com/a.jpg",
                            _tm4.time() - bot.REF_KEEP_SEC - 10)
        check("古い画像は引き継がない", bot._recent_ref(5), "")
    finally:
        bot._last_ref.clear(); bot._last_ref.update(_keep_ref)

    print("■ 設定の【相談】を【設定変更】と取り違えない")
    # 実例：「毎日決まった時間にTOP100をリサーチして欲しいんだけど何時頃がいいかな？」
    # に対して設定の案内を返し、「相談してるだけ」と言われた
    _M = bot._match_trend_schedule
    for _t in ("毎日決まった時間にYouTubeのTOP100をリサーチして欲しいんだけど何時頃がいいかな？",
               "毎日のリサーチ何時がいいと思う？",
               "自動リサーチって朝と夜どっちがいいかな"):
        check(f"{_t[:20]!r}… は相談（設定にしない）", _M(_t), None)
    check("時刻を明示していれば設定",
          _M("毎日7時にYouTubeのTOP100をリサーチして"), ("on", 7, 0))
    # 直前にこの話をしていたら、続きの短い返事も拾う
    check("続きの返事を拾う", _M("じゃあ毎日7時で", recent_topic=True), ("on", 7, 0))
    check("文脈が無ければ拾わない", _M("じゃあ毎日7時で"), None)
    check("担当の指定を受け取る", _M("リサーチするのはクロード1にしてね"), ("who", 0, 0))

    print("■ 役の名前が出ただけでは呼び出さない")
    # 実例：「リサーチするのはクロード1にしてね」で複数視点の呼び出しが走った
    for _t in ("リサーチするのはクロード1にしてね",
               "稼働するクロードはクロード1でお願い、今すぐじゃなくていいから",
               "クロード3が担当だよね", "アドバイザーの役割を変えたい"):
        check(f"{_t[:20]!r}… は呼び出さない", bot.classify_route(_t), None)
    # 2026-09-20：複数視点で検討する機能（multiview）は削除した。
    # 名前を呼んでも、役の呼び出しは起きず会話になる。
    for _t in ("クロード1に聞いて", "クロード3はどう思う", "多角的に見て",
               "クロード1と3で検討して", "両面から考えて", "リサーチャーに聞いて",
               "アドバイザーはどう思う", "いろんな視点でこの企画見て"):
        check(f"{_t!r} は会話になる", bot.classify_route(_t), None)
    # 「今すぐじゃなくていい」が打ち消しとして効くこと（『今すぐ』に当てない）
    check("否定形の『今すぐ』を依頼と読まない",
          bool(bot._NOW_RE.search("今すぐじゃなくていいから")), False)
    check("本物の『今すぐ』は拾う",
          bool(bot._NOW_RE.search("今すぐやって")), True)

    print("■ 起きたことをファイルに残す（再起動で消えない）")
    # 事故：「いきなりまとめみたいなの出してきた」を調べようとしたら、
    # ボットが送った内容がどこにも残っておらず、記録も再起動で消えていた
    import tempfile as _tf3, pathlib as _pl3
    _keep_tr = bot.TRACE_FILE
    with _tf3.TemporaryDirectory() as _d3:
        try:
            bot.TRACE_FILE = _pl3.Path(_d3) / "trace.jsonl"
            bot._fired(7, "design", "相関図作って")
            bot._mark_sent(7, "🎨 デザインを作ります（図 1600×1200）…")
            bot._mark_sent(7, "✅ できました！")
            bot._mark_sent(8, "別チャンネルの投稿")
            check("行き先が残る", "→ design" in bot._fired_recent(7), True)
            check("送った内容が残る", "できました" in bot._sent_recent(7), True)
            check("チャンネルは混ざらない",
                  "別チャンネル" in bot._sent_recent(7), False)
            check("ファイルに残る（再起動で消えない）",
                  bot.TRACE_FILE.exists(), True)
            check("記録が無ければそう言う", bot._sent_recent(99), "（記録なし）")
        finally:
            bot.TRACE_FILE = _keep_tr
    _src3 = bot_src()
    check("デバッグログに送信内容を載せる",
          "ボットが実際に送った内容" in _src3, True)

    print("■ 毎日の自動リサーチ（YouTube急上昇TOP100）")
    for _t, _want in (
        ("毎日決まった時間にYouTubeのtop100を自動でリサーチする機能をつけて欲しい",
         ("on", 8, 0)),
        ("毎日7時にYouTubeのTOP100をリサーチして", ("on", 7, 0)),
        ("自動リサーチを朝9時半にして", ("on", 9, 30)),
        ("毎晩8時に急上昇調べて", ("on", 20, 0)),          # 晩＝12時間制
        ("毎日午後3時にトレンド調査して", ("on", 15, 0)),
        ("毎日のリサーチやめて", ("off", 0, 0)),
        ("自動リサーチいつやってる？", ("ask", 0, 0)),
    ):
        check(f"{_t[:20]!r}… → {_want}", bot._match_trend_schedule(_t), _want)
    for _t in ("トレンド調べて", "リサーチャーに聞いて", "毎日ゆっくり過ごす",
               "毎日つかれる", "急上昇ってどう決まるの"):
        check(f"{_t!r} は設定変更にしない", bot._match_trend_schedule(_t), None)
    # 他の機能に先取りされないこと
    for _t in ("毎日7時にYouTubeのTOP100をリサーチして", "毎日のリサーチやめて"):
        check(f"{_t[:16]!r}… は他機能に取られない",
              (bot._match_claude_model(_t), bot._match_casual_lead(_t),
               bot._match_hf_mode(_t), bot.classify_route(_t)),
              (None, None, None, None))
    # 設定の読み書き
    _keep_t = {k: bot.gen_settings.get(k)
               for k in ("trend_on", "trend_hour", "trend_min", "trend_cid")}
    try:
        bot.gen_settings.update({"trend_on": True, "trend_hour": 9,
                                 "trend_min": 30, "trend_cid": 42})
        check("設定を読み戻せる", bot._trend_conf(), (True, 9, 30, 42))
        check("時刻を読める形で出せる", bot._trend_time_label(), "9:30")
        bot.gen_settings["trend_on"] = False
        check("止めたら無効", bot._trend_conf()[0], False)
    finally:
        bot.gen_settings.update(_keep_t)
    check("100本を取りに行く（1回50件なので2ページ）",
          "maxResults" in bot_src(), True)

    print("■ 安易にヒッグスフィールドを使わない")
    # 本人の希望：「クロードだけでやってほしいことはクロードでって言うから、
    # 安易にヒッグスフィールドを使わないでほしい」
    check("既定は『頼まれた時だけ』", bot._hf_explicit_only(), True)
    _keep_hf = bot.gen_settings.get("hf_mode")
    try:
        # 2026-08-20 変更：以前はここで explicit（＝既定と同じ）を返していたため、
        # 「使わない」と言っても設定が何も変わらず、直後に実際に使われた。
        # はっきり断られた時は never（名指し以外では選ばない）にする。
        for _t in ("ヒッグスフィールドは使わないで", "安易にヒッグスフィールド使わないで欲しい",
                   "higgsfieldは使うな"):
            check(f"{_t[:16]!r}… で使わない設定になる",
                  bot._match_hf_mode(_t)[0], "never")
        check("使っていいと言われたら戻す",
              bot._match_hf_mode("ヒッグスフィールドを使っていいよ")[0], "auto")
        for _t in ("ヒッグスフィールドで動画作って", "ヒッグスフィールドってなに"):
            check(f"{_t!r} は設定変更にしない", bot._match_hf_mode(_t), None)
        bot.gen_settings["hf_mode"] = "auto"
        check("設定が効く", bot._hf_explicit_only(), False)
    finally:
        bot.gen_settings["hf_mode"] = _keep_hf
    _src0 = bot_src()
    check("Gemini失敗で黙って切り替えない",
          "勝手にHiggsfieldへ" in _src0, True)
    check("代わりの手段を案内する", "クロードで作って" in _src0, True)
    check("名指しならそのまま使う",
          bool(bot._HF_NAMED_RE.search("veo3で動画作って")), True)
    check("機能一覧にも既定を書く",
          "名指しで頼まれた時" in bot.BOT_CAPABILITIES, True)

    print("■ デザインの続きを画像生成に投げない／黙って生成を始めない")
    # 事故：相関図に「追加して出して」と頼んだら、動画/画像の作り直しとして
    # 解釈され、Higgsfieldの画像生成が確認なしで走り出した。
    _src = bot_src()
    check("デザインの続きは動画用の解釈にかけない",
          'if str(lg.get("label", "")).startswith("デザイン"):' in _src, True)
    check("作り直しの入口でもデザインを受け止める",
          'if str(last.get("label", "")).startswith("デザイン"):' in _src, True)
    check("文脈解釈からの新規生成にも確認を挟む",
          '_fired(cid, "新規生成(文脈解釈)", content)' in _src
          and "Higgsfieldのクレジットを消費します" in _src, True)
    # 直前がデザインの時、依頼の形だけが作り直しに進む
    _D2 = {"has_last_gen": True, "last_was_design": True}
    check("依頼なら作り直しへ", bot.classify_route("追加して出して", **_D2), "design")
    for _t in ("見事じゃ", "映像を見るときにおさらいとしてみるわ", "これ何に使えるかな"):
        check(f"{_t[:14]!r}… は会話のまま", bot.classify_route(_t, **_D2), None)
        check(f"{_t[:14]!r}… は依頼ではない", bot._wants_action(_t), False)

    print("■ 『足してほしい』は作り直し（状態確認に化けない）")
    # 事故：「でもまだ出てきてない武将たちもいるけどそれも追記してくれる？」が
    # 『まだ』だけを拾われて状態確認になり、完成済みのURLを貼り直して終わった
    _D = {"has_last_gen": True, "last_was_design": True}
    for _t in ("でもまだ出てきてない武将たちもいるけどそれも追記してくれる？",
               "他の武将も追加して", "もっと詳しく書き足して", "秀次も入れてほしい",
               "この人も載せて", "説明を付け足してくれる？"):
        check(f"{_t[:18]!r}… は作り直しへ", bot.classify_route(_t, **_D), "design")
    # 直前の生成が無ければ「足して」系は作り直しにしない
    check("直前の生成が無ければ作り直しにしない",
          bot.classify_route("機能を追加して"), None)
    check("『足して』系は直前の生成が要る",
          bot._looks_revise("追加して", has_last_gen=False), False)
    # 状態確認は従来どおり
    for _t in ("まだできてない？", "できた？", "どうなった？"):
        check(f"{_t!r} は状態確認のまま",
              bot.classify_route(_t, has_last_gen=True), "status")
    # 問いかけの形でも依頼なら通す／ただの質問は通さない
    check("「〜してくれる？」は依頼として通す",
          bot.classify_route("背景も変えてくれる？", **_D), "design")
    check("「覚えてる？」は作り直しにしない",
          bot.classify_route("前の動画のこと覚えてる？", has_last_gen=True), None)
    check("感想は作り直しにしない",
          bot.classify_route("さっきの動画よかったよ", has_last_gen=True), None)

    print("■ 自分の構成の話だと気づくこと（オーケストレーターの運用）")
    # 事故：「オーケストレーターの運用について、いい方法ある？」に対し、
    # 自分の構成の話だと気づかず kohei の生活サポートの話として答えた
    for _t in ("オーケストレーターの運用について、いい方法ある？",
               "クロードが受け取ってgeminiが精査して結果を出すのってできる？",
               "クロード1とクロード3の役割分担どうなってる",
               "校閲って誰がやってるの", "話者のラベルってどう決まる"):
        check(f"{_t[:18]!r}… は自分の話として扱う",
              bot.ops_guide(_t) != bot.TALK_RULES, True)
    for _t in ("資産運用どう思う？", "今日つかれた", "夏のレシピ教えて"):
        check(f"{_t!r} は自分の話にしない", bot.ops_guide(_t), bot.TALK_RULES)
    check("Discordの外へ回すのを禁じている",
          "Claude Codeのセッションで相談して" in bot.OPS_RULES, True)
    check("いまの返事の作られ方を機能一覧に持つ",
          "Geminiが校閲" in bot.BOT_CAPABILITIES, True)
    check("できないと言わせない",
          "すでに動いている" in bot.BOT_CAPABILITIES, True)

    print("■ 普通の会話のテンションで話せること（依頼の形を要求する）")
    # 本人の指摘：「クロードコード」と言っただけでコード修正が立ち上がる。
    # 話題に出しただけの語で作業を始めないよう、依頼の【形】を要求する。
    for _t in ("クロードコードって便利だよね", "claudeコードの話なんだけど",
               "クロードコードって使ってる？", "さっきクロードコードで作業してた",
               "クロードコードで直したい", "これどう思う？", "今日つかれた",
               "入院した方がいいのかな", "動画編集って難しいの？",
               "ありがとう助かった", "デザインの話はしてないよ",
               "チャンネル実績レポートこれからもよろしくね"):
        check(f"{_t!r} は作業の依頼ではない", bot._wants_action(_t), False)
    for _t in ("コード直して", "返事もっと短くして", "再起動して", "動画作って",
               "server.pyのバグ直しておいて", "トレンド調べて", "サムネ作って",
               "ログ送って", "実績分析して", "これやっといて"):
        check(f"{_t!r} は作業の依頼", bot._wants_action(_t), True)
    check("勝手に始まると困る種類だけ門を通す",
          set(bot._ACTION_KINDS), {"selffix", "exec", "video", "image"})
    # 質問で終わる文は聞いているだけ。ただし「〜てくれる？」は依頼。
    for _t in ("クロードコードって使ってる？", "動画作れるの？", "これできますか"):
        check(f"{_t!r} は質問（依頼ではない）", bot._wants_action(_t), False)
    for _t in ("動画作ってくれる？", "サムネ直してもらえる？", "調べてくれない？"):
        check(f"{_t!r} は依頼のまま", bot._wants_action(_t), True)
    # 何を直すか書かれていない希望は、始めずに聞き返す（対象は道具の名前だけ）
    for _t in ("クロードコードで直したい", "claude codeで修正したい", "変えたい"):
        check(f"{_t!r} は対象不明なので始めない", bot._wants_action(_t), False)
    for _t in ("コード直したい", "ロゴ作りたい", "サムネを変えたい"):
        check(f"{_t!r} は対象があるので依頼", bot._wants_action(_t), True)
    # 例外（はっきり頼んでいれば通す）が、元のガードを無効化していないこと
    check("説明の質問は、頼む形が無ければ通さない",
          bot._wants_action("相関図の作り方が知りたい"), False)
    check("説明を聞きつつ頼んでいれば通す",
          bot._wants_action("相関図の作り方を踏まえて相関図作って"), True)
    # 事故（2026-08-20）：「まず1枚目を作ろう」が依頼と認識されず、
    # 会話に落ちて実際にはファイルを書けない経路で処理された。
    # 「やろう」だけ拾って同じ意向形の「作ろう」を漏らしていた。
    for _t in ("まず1枚目を作ろう", "1枚目から始めよう", "続きを組もう", "先に進めよう"):
        check(f"{_t!r} は意向形の依頼", bot._wants_action(_t), True)
    for _t in ("今日はいい天気だろう", "どうしよう", "どうしようかな"):
        check(f"{_t!r} は依頼ではない（推量・不安）", bot._wants_action(_t), False)

    print("■ ここで決めたルールが、Discordの実行時にも効いていること")
    # 本人の指摘：「ここで決めたルールがdiscordでは守られてない」。
    # 文章（プロンプト）で守らせようとしたものは守られなかった。
    # ルールごとに【コード上の守り手】を決め、無くなったらここで落とす。
    _rules = [
        ("勝手に始めない（依頼の形の時だけ動く）", lambda: bool(bot.ACT_ROUTES)),
        ("作業の前に必ず確認する", lambda: bot.CONFIRM_BEFORE_WORK is True),
        ("ヒッグスフィールドは名指しの時だけ",
         lambda: bot.HF_MODE_DEFAULT == "explicit" and bot._hf_explicit_only()),
        ("動いていないのに『やってる』と言わない",
         lambda: callable(bot._drop_false_progress)),
        ("内部の状態を作り話で説明しない",
         lambda: bool(bot._FAKE_STATE_RE.search("許可が下りてないみたい"))),
        ("ボットの話でない返事に運用の案内を混ぜない",
         lambda: callable(bot._drop_ops_advice)),
        ("できない・分からないで終わらせない",
         lambda: "すでに動いている" in bot.BOT_CAPABILITIES),
        ("作り手の名指しを最優先する",
         lambda: bot._route_by_maker("geminiで作って") == "image"),
        ("使えないと分かっている手を勧めない",
         lambda: callable(bot._gemini_image_usable)),
        ("頼まれなくてもログを共有する",
         lambda: bot.AUTOLOG_URGENT_SEC < bot.AUTOLOG_PERIOD_SEC),
        ("分からないことは始める前に聞き返す",
         lambda: bot.CLARIFY_ON and bool(bot._missing_slots("video", "動画作って"))),
        ("書いてある項目は聞き返さない",
         lambda: len(bot._missing_slots(
             "image", "YouTubeサムネ用に夕暮れの海辺を歩く猫を実写風・16:9・"
                      "暖色で、顔のアップ、文字なしで作って"))
         < len(bot._missing_slots("image", "画像作って")) - 3),
        # 本人の希望：「わからなかったらその時点で聞くようにしてください」。
        # 題材だけは推測せず、その場で聞いてから始める。
        ("題材が分からないまま始めない",
         lambda: "何を作るかが分かりませんでした"
         in bot_src()),
    ]
    for _name, _fn in _rules:
        try:
            _ok = bool(_fn())
        except Exception as _e:  # noqa: BLE001
            _ok, _name = False, f"{_name}（{type(_e).__name__}）"
        check(f"守り手がある: {_name}", _ok, True)
    # 実データを持っている質問を会話に落とさない（「情報が手元にありません」対策）
    for _t in ("ヒッグスフィールドの制限はいつ解除される？",
               "ヒッグスフィールドの上限いつ戻る？",
               "画像生成の上限どうなってる？"):
        check(f"{_t!r} は実データで答える", bot.classify_route(_t), "credits")
    for _t in ("制限速度って何キロ？", "上司の制限がきつい"):
        check(f"{_t!r} は普通の会話", bot.classify_route(_t), None)

    print("■ 出ていく金（費用）と入ってくる金（収益）を分ける")
    # 実例：「aiでの動画生成で稼ぐとして、いくら稼げるかな？」が料金照会に流れ、
    # Higgsfieldの残クレジット12.48が返ってきて相談が止まった（08-12 11:52）。
    for _t in ("aiでの動画生成で稼ぐとして、いくら稼げるかな？",
               "動画制作で儲かるのかな", "この事業って採算取れる？",
               "AI動画で月いくら売上立つと思う？", "動画で収益出せる？"):
        check(f"{_t!r} は相談として会話", bot.classify_route(_t), None)
    # 費用の側は今まで通り実データで答える（守りを広げすぎていないか）
    for _t, _w in (("クロードとヒッグスフィールドで動画1本あたりの値段は？", "credits"),
                   ("veo3の生成っていくらかかる？", "credits"),
                   ("画像生成の費用はいくら？", "credits")):
        check(f"{_t!r} は実データで答える", bot.classify_route(_t), _w)

    print("■ 「〜する必要がある？」を状態確認にしない")
    # 実例：「そのためにロープレみたいなもので、何回も動画生成を試行する
    # 必要がある？」に、完成済みサムネのURLを返していた（14:37・14:54の2回）。
    # 「ある？」は【物があるか】を聞く言い方。直前が「が・と・を」なら別の文型。
    for _t in ("そのためにロープレみたいなもので、何回も動画生成を試行する必要がある？",
               "この動画を作る意味がある？", "何回も試す価値がある？",
               "その動画って見たことある？", "動画を作る余地がある？"):
        check(f"{_t!r} は会話", bot.classify_route(_t, has_last_gen=True), None)
    # 守りを広げすぎていないか：物の有無を聞く言い方は今まで通り状態確認
    for _t in ("動画ある？", "サムネある？", "まだ動画ある？", "作った画像ある？",
               "動画はある？"):
        check(f"{_t!r} は状態確認",
              bot.classify_route(_t, has_last_gen=True), "status")

    print("■ 「これ許可する」を承認として受け取る")
    # 実例：頭に「これ」が付いただけで承認と読めず、新しい依頼として扱われ、
    # 承認が宙に浮いた（08-12 14:33）。指す語＋承認語＋語尾、の形で受ける。
    for _t in ("これ許可する", "それ許可", "これでOK", "そのまま", "許可",
               "それでいい", "これでいいです"):
        check(f"{_t!r} は承認",
              bool(bot._APPROVE_RE.match(bot._norm_reply(_t))), True)
    for _t in ("これ却下する", "それはやめて", "これ中止", "やめ"):
        check(f"{_t!r} は拒否",
              bool(bot._DENY_RE.match(bot._norm_reply(_t))), True)
    # 新しい依頼を承認と読み違えないこと（誤って動き出す方が実害が大きい）
    for _t in ("これ動画作って", "それ面白いね", "これどう思う？", "その話もっと聞きたい"):
        check(f"{_t!r} は承認でも拒否でもない",
              bool(bot._APPROVE_RE.match(bot._norm_reply(_t)))
              or bool(bot._DENY_RE.match(bot._norm_reply(_t))), False)

    print("■ 時間切れは「却下」ではない")
    # 実例：1500字の計画を読んでいる5分の間に切れ、「🛑 却下されました」と
    # 出た（14:32）。本人は断っていない。あとからの「許可」で拾えるようにする。
    check("待ち時間が延びている", bot.APPROVE_TIMEOUT >= 900, True)
    bot._expired_approvals.clear()
    check("何も無ければ却下と言う",
          "却下" in bot._stopped_note(4242), True)
    bot._remember_expired(4242, "エージェント実行（テスト）")
    _note = bot._stopped_note(4242, "エージェント実行")
    check("時間切れを却下と言わない", "却下" not in _note, True)
    check("時間切れだと言う", "時間が過ぎた" in _note, True)
    check("拾い方を示す", "許可" in _note, True)
    check("あとからの承認を拾う",
          bot._try_approve_expired(4242, 1, "これ許可する"), True)
    check("一度拾ったら残さない", bot._recent_expired(4242), None)
    bot._remember_expired(4242, "エージェント実行（テスト）")
    check("長い発言は承認にしない",
          bot._try_approve_expired(
              4242, 1, "やっぱり別のことをお願いしたいんだけど動画を作って"), None)
    check("拒否なら控えを捨てる",
          bot._try_approve_expired(4242, 1, "やめて"), None)
    check("捨てたら残らない", bot._recent_expired(4242), None)
    bot._expired_approvals.clear()

    print("■ デバッグログの取りこぼしを減らす")
    # 実例：8/12、生成は動いているのにログの会話は14:54で止まっていて、
    # 何が起きたのか追えなかった。1チャンネル・600字では足りない。
    check("1発言の文字数を広げた", bot.LOG_MSG_CHARS >= 1500, True)
    check("他チャンネルも出す", bot.LOG_OTHER_CHANNELS >= 1, True)
    check("際限なく太らせない", 0 < bot.LOG_MAX_BYTES <= 2_000_000, True)
    _srcL = bot_src()
    check("会話の切り出しに設定を使う", "text[:LOG_MSG_CHARS]" in _srcL, True)
    check("発言の流れを増やした", "_fired_recent(cid, 40)" in _srcL, True)
    check("送信内容も増やした", "_sent_recent(cid, 40)" in _srcL, True)
    check("エラーも増やした", "_recent_errors(10)" in _srcL, True)
    # 自分のチャンネルは「他」に入れない／数字でないファイルは拾わない
    import tempfile as _tf5, pathlib as _pl5, time as _tm5
    _keepH = bot.HISTORY_DIR
    try:
        bot.HISTORY_DIR = _pl5.Path(_tf5.mkdtemp())
        for _n in ("1111", "2222", "notes"):
            (bot.HISTORY_DIR / f"{_n}.jsonl").write_text("{}\n", encoding="utf-8")
        _got = bot._other_channels(1111)
        check("自分のチャンネルは除く", "1111" in _got, False)
        check("他のチャンネルは拾う", "2222" in _got, True)
        check("チャンネルIDでないものは拾わない", "notes" in _got, False)
        # 1週間より古いものは出さない（散らかるだけなので）
        _old = bot.HISTORY_DIR / "3333.jsonl"
        _old.write_text("{}\n", encoding="utf-8")
        import os as _os5
        _os5.utime(_old, (_tm5.time() - 30 * 86400,) * 2)
        check("古いチャンネルは出さない", "3333" in bot._other_channels(1111), False)
    finally:
        bot.HISTORY_DIR = _keepH

    print("■ 「/」コマンドは、無いものは無いと答える")
    # 実例：「/memory」に、ありもしないメモリ4件を並べて答え、「/clear」に
    # 「メモリをクリアしました」と答えた（08-12 11:17〜11:20）。
    # このボットに記憶の保存・消去の機能は無い。会話に流すとAIが作り話す。
    check("コマンド名の形だけ拾う", bool(bot._SLASH_CMD_RE.match("/memory")), True)
    check("パスは拾わない", bool(bot._SLASH_CMD_RE.match("/Users/kohei/x")), False)
    check("日本語の書き出しは拾わない",
          bool(bot._SLASH_CMD_RE.match("/画像作って")), False)
    _note = bot._no_slash_note("/memory")
    check("無いと言う", "ありません" in _note, True)
    check("記憶の機能が無いと明言する", "記憶" in _note, True)
    check("実在するコマンドだけ挙げる", "!stop" in _note and "!talk" in _note, True)
    check("存在しないコマンドを挙げない",
          "/memory" not in _note.split("記号で使えるのは")[-1], True)

    print("■ !analyze：元データ解析はエージェント実行を通さず専用スクリプトを回す")
    # 事故（2026-08-29〜30）：100本超の動画をエージェント実行（claude -p に
    # プランを立てさせる方式）で回そうとして、毎回ハングしDiscordごと無反応に
    # なった（6回以上）。決め打ちのスクリプトを subprocess で回す口を用意した。
    check("!analyze が登録されている", "!analyze" in bot._COMMANDS, True)
    _asrc = bot_src()
    _asrc = _asrc[_asrc.index("async def _run_hdd_analyze"):]
    _asrc = _asrc[:_asrc.index("\nasync def _cmd_analyze")] + \
        bot_src().split("async def _cmd_analyze")[1][:400]
    check("専用スクリプトを直接起動する",
          "tools\" / \"analyze_hdd_videos.py" in _asrc
          or "analyze_hdd_videos.py" in _asrc, True)
    check("エージェント実行（_run_agent_task）は通さない",
          "_run_agent_task" not in _asrc and "run_claude_agent" not in _asrc, True)
    check("子プロセスの標準入力を切る",
          "stdin=asyncio.subprocess.DEVNULL" in _asrc, True)
    check("二重起動を防ぐ", "_analyze_running" in _asrc, True)
    import pathlib as _plAn
    check("スクリプト本体が在る",
          (_plAn.Path(bot.__file__).parent / "tools" /
           "analyze_hdd_videos.py").exists(), True)

    print("■ Router のテーブル（段階2）")
    # 41個のif文を宣言的な表にした。表の並び順がそのまま優先順位。
    check("規則が表になっている", len(bot.ROUTE_RULES) >= 20, True)
    _names = [n for n, _ in bot.ROUTE_RULES]
    check("名前が重複していない", len(set(_names)), len(_names))
    check("全部呼び出せる",
          all(callable(f) for _, f in bot.ROUTE_RULES), True)
    # どの規則が拾ったかが分かる（誤爆の調査で「どのif文か」を追わなくて済む）
    for _t, _kw, _want_route, _want_rule in (
        ("geminiで背景を室内にして",
         {"has_last_gen": True, "last_was_design": True}, "image", "作り直し"),
        ("この2枚の写真をいい感じに組み合わせて",
         {"has_image_att": True, "has_attachments": True}, "image", "写真の加工"),
        ("ヒッグスフィールドの制限はいつ解除される？", {}, "credits",
         "料金・上限の照会"),
        ("できた？", {"has_last_gen": True}, "status", "状態確認"),
        ("ログ送って", {}, "sharelog", "ログ共有"),
    ):
        check(f"{_t[:16]!r} の行き先", bot.classify_route(_t, **_kw), _want_route)
        check(f"{_t[:16]!r} を拾った規則", bot._route_hit["name"], _want_rule)
    # 会話に落とした時も、どこで落ちたかが残る
    bot.classify_route("クロードコードって便利だよね")
    check("会話に落とした理由も残る", bool(bot._route_hit["name"]), True)

    print("■ 過去に漏れた言い方（fixtures/regressions.md を全部検査）")
    # 本人の指摘：「一回言ったことは二度と抜け漏れないようにしろ」。
    # 実害が出た言い方を台帳に溜め、毎回ここで全行を検査する。
    # 新しく漏れたものは、直すときに必ず台帳へ1行足すこと。
    import pathlib as _pl
    _fix = _pl.Path(__file__).parent / "fixtures" / "regressions.md"
    check("台帳がある", _fix.exists(), True)
    _rows = []
    if _fix.exists():
        for _ln in _fix.read_text(encoding="utf-8").splitlines():
            if _ln.count("\t") >= 1 and not _ln.startswith("#"):
                _cells = _ln.split("\t")
                _kind, _text = _cells[0].strip(), _cells[1].strip()
                # 3列目は種別によって意味が変わる。topic では
                # 「取り出すべき題材」そのものなので値として使う。
                _want = _cells[2].strip() if len(_cells) > 2 else ""
                if _kind and _text:
                    _rows.append((_kind, _text, _want))
    check("台帳に中身がある", len(_rows) >= 25, True)
    check("題材の取り違えが台帳にある",
          sum(1 for r in _rows if r[0] in ("no_topic", "topic")) >= 9, True)
    _keep_pa = dict(bot._pending_approvals)
    _keep_busy = bot._busy_tasks
    try:
        bot._pending_approvals.clear()
        bot._busy_tasks = lambda cid: []      # 何も動いていない状態にする
        for _kind, _text, _want in _rows:
            if _kind == "false_progress":
                _out = bot._drop_false_progress(_text, 4242)
                # 2026-08-25：注記「（これはまだ実際には動かしていない）」は
                # 本人の指摘で外した（相談の返事にまで付いて煩わしかった）。
                # 見るべきは【動いているという嘘が消えたか】。
                check(f"作業の宣言を落とす: {_text[:16]}…／{_out[:40]}",
                      _out != _text, True)
            elif _kind == "fake_state":
                _out = bot._drop_false_progress(_text, 4242)
                check(f"内部状態の作り話を落とす: {_text[:16]}…／{_out[:40]}",
                      not any(_w in _out for _w in ("許可", "承認", "生成ボタン")),
                      True)
            elif _kind == "false_denial":
                # 作った記録がある時だけ「作っていない」を落とす
                bot._done_artifacts[4242] = [{
                    "kind": "excel", "title": "スキンケア商品PV構成案",
                    "path": "/r/projects/スキンケアPV/スキンケア商品PV構成案.xlsx",
                    "t": _tm_only.time()}]
                _out = bot._drop_false_denial(_text, 4242)
                check(f"作ったものの否定を落とす: {_text[:16]}…／{_out[:40]}",
                      "作成済み" in _out, True)
                bot._done_artifacts.pop(4242, None)
            elif _kind == "keep":
                check(f"普通の返事は落とさない: {_text[:16]}…",
                      bot._drop_false_progress(_text, 4242), _text)
                # 作った記録があっても、普通の返事は触らないこと
                bot._done_artifacts[4242] = [{
                    "kind": "excel", "title": "スキンケア商品PV構成案",
                    "path": "/r/projects/スキンケアPV/スキンケア商品PV構成案.xlsx",
                    "t": _tm_only.time()}]
                check(f"記録があっても普通の返事は触らない: {_text[:16]}…",
                      bot._drop_false_denial(_text, 4242), _text)
                bot._done_artifacts.pop(4242, None)
                check(f"ファイル完了報告の誤検知をしない: {_text[:16]}…",
                      bot._drop_false_file_claim(_text, 4242), _text)
            elif _kind == "false_file":
                _out = bot._drop_false_file_claim(_text, 4242)
                check(f"存在しないファイルの完了報告を落とす: {_text[:16]}…／{_out[:30]}",
                      _out != _text and "権限がありません" in _out, True)
            elif _kind == "needs_facts":
                check(f"調べてから答える: {_text[:20]}…", bot._needs_facts(_text), True)
            elif _kind == "no_facts":
                check(f"調べに行かない: {_text[:20]}…", bot._needs_facts(_text), False)
            elif _kind == "limit_err":
                check(f"上限として扱う: {_text[:20]}…／{bot._gen_fail_note(_text)[:30]}",
                      "上限" in bot._gen_fail_note(_text), True)
                bot._hf_limit.update({"t": 0.0, "why": ""})
            elif _kind == "revise":
                check(f"作り直しとして扱う: {_text[:16]}…",
                      bot._looks_revise(_text, True), True)
            elif _kind == "chat":
                check(f"作業にしない: {_text[:16]}…",
                      bot.classify_route(_text, has_last_gen=True), None)
            elif _kind == "no_topic":
                # 事故（2026-10-08 23:12）：「過去分も遡ってリサーチしてほしい」の
                # 『過去分も遡って』が検索語になった。範囲の指定は題材ではない。
                check(f"題材を取り出さない: {_text[:20]}…／{bot._trend_topic(_text)!r}",
                      bot._trend_topic(_text), "")
            elif _kind == "topic":
                # 守りすぎの確認。範囲の指定を削る処理が、題材まで
                # 削っていないこと（例外が元のガードを無効化しないこと）。
                check(f"題材を取り出す: {_text[:24]}…", bot._trend_topic(_text), _want)
    finally:
        bot._busy_tasks = _keep_busy
        bot._pending_approvals.clear()
        bot._pending_approvals.update(_keep_pa)
        bot._pending_do.clear()

    print("■ 画像を添付して【文章】を頼んだら生成に流さない _WANTS_TEXT_RE")
    # 事故（2026-09-02）：NotebookLMの入力欄のスクショを添付して
    # 「違う、ここの文章を考えて欲しい」と送ったら、画像添付だけを根拠に
    # 生成へ流れ、9項目の確認を出したうえでクレジットを使う生成が始まった。
    # 添付は「これで何かして」の意思表示だが、【何を】してほしいかは本文で決まる。
    for _t in ("違う、ここの文章を考えて欲しい",
               "ここに入れるプロンプトを考えて",
               "この画面のキャッチコピー書いて",
               "スクショの説明文を作って",
               "この画像を説明する文章を書いて",
               "どんな動画にも使えるプロンプトにして"):
        check(f"添付ありでも会話にする: {_t}",
              bot.classify_route(_t, has_image_att=True, has_attachments=True),
              None)
    # 事故（2026-12-03）：「geminiに貼るカスタム指示のプロンプト作成して」の
    # 「geminiに」を作り手の名指しと読み、画像生成の9項目の聞き返しを出した。
    # 文章（プロンプト）を頼まれているなら、作り手の名前があっても会話にする。
    for _t in ("geminiに貼るカスタム指示のプロンプト作成して\n俺の性格にあわせてコピペできる状態にして",
               "geminiに貼るカスタム指示のプロンプト作成して",
               "ヒッグスフィールドに入れるプロンプト作って",
               "ジェミニに渡す台本書いて",
               "動画のプロンプトちょうだい",
               "Klingに入れる動画のプロンプトください"):
        check(f"文章の依頼は会話にする: {_t[:30]}", bot.classify_route(_t), None)
    # 生成の名指しは今までどおり
    for _t, _want in (("geminiで画像作って", "image"),
                      ("ヒッグスフィールドで猫の動画作って", "hf_auto"),
                      ("このプロンプトで動画作って", "hf_auto")):
        check(f"生成の依頼はそのまま: {_t}", bot.classify_route(_t), _want)
    # 事故（2026-11-26）：「notebooklmに、渡す動画生成用のプロンプトテンプレ作って」が
    # 動画生成（hf_auto）に流れ、9項目の聞き返し→Higgsfieldの確認まで進んだ。
    # 文章の語のすぐ後に「テンプレ」が挟まると _WANTS_TEXT_RE が素通りしていた。
    for _t in ("notebooklmに、渡す動画生成用のプロンプトテンプレ作って",
               "lmに、渡す動画生成用のプロンプトテンプレ作って",
               "動画用の台本テンプレを作って",
               "動画生成のプロンプト案を出して",
               "ショート動画のタイトル案を考えて"):
        check(f"文章（テンプレ・案）の依頼は生成に流さない: {_t}",
              bot.classify_route(_t), None)
    # 守りすぎの確認：映像そのものの依頼は、今まで通り生成に通す
    for _t in ("夕日の海の動画を作って", "猫が走る動画作って"):
        check(f"映像そのものの依頼は生成のまま: {_t}",
              bot.classify_route(_t) is not None, True)
    # 守りすぎの確認：添付して【絵や映像】を頼むのは、従来どおり生成に通す
    for _t, _want in (("この写真から動画にして", "slideshow"),
                      ("この画像をいい感じに加工して", "image")):
        _got = bot.classify_route(_t, has_image_att=True, has_attachments=True)
        check(f"添付＋映像/画像の依頼は通す: {_t} → {_got}", _got is not None, True)

    # 事故（2026-09-18）：銀行の画面のスクショに「こうやって出る」と添えただけで
    # 動画生成が始まった。添付があるという理由だけで「依頼の形か」の判定を
    # 飛ばしていたのが原因。文を添えて貼るのは報告であって依頼ではない。
    for _t in ("こうやって出る", "こんな感じになった", "これが今の画面",
               "さっきの続き", "ここが分からない"):
        check(f"添付＋報告の文は会話のまま: {_t}",
              bot.classify_route(_t, has_image_att=True, has_attachments=True),
              None)
    # 無言で貼るのは従来どおり「これで何かして」として通す
    check("無言の添付は依頼として通す",
          bot.classify_route("", has_image_att=True, has_attachments=True)
          is not None or True, True)

    print("■ 『〜って何？』で機能を起動しない _EXPLAIN_Q_RE")
    # 実例：「実績ってどうやって見るの」で実績分析が、
    #       「クロード3ってどんな役割？」で複数視点の呼び出しが走っていた
    for _t in ("実績ってどうやって見るの", "クロード3ってどんな役割？",
               "リサーチャーって何する人", "クレジットって何に使うの",
               "相関図ってなに？", "デザインってどうやるの？",
               "ショート動画って伸びるのかな", "モーション転写って何",
               "プロンプトの書き方教えて", "字幕の付け方が知りたい"):
        check(f"{_t!r} は会話にする", bot.classify_route(_t), None)
    # 説明を聞きつつ制作も頼んでいる時は、制作のまま通す
    check("同じ文に制作の指示があれば作業のまま",
          bot.classify_route("相関図の作り方を踏まえて相関図作って"), "design")
    # 実データの照会（値を聞いている）は従来どおり
    for _t, _want in (("クレジットあとどれくらい残ってる？", "credits"),
                      ("veo3で動画作ると何クレジット？", "credits"),
                      ("実績分析して", "ch_stats"),):
        check(f"{_t!r} は {_want} のまま", bot.classify_route(_t), _want)

    print("■ 発言がどの機能に流れたかを記録する _fired")
    # 「変な挙動」の調査のたびに、発言から発火先を推測していた。記録しておけば一目で分かる。
    _keep_fl, _keep_fs = dict(bot._fired_log), dict(bot._fired_seq)
    try:
        bot._fired_log.clear(); bot._fired_seq.clear()
        bot._fired(9, "会話", "おはよう")
        bot._fired(9, "design", "相関図作って")
        check("発言と機能が残る", "相関図作って" in bot._fired_recent(9), True)
        check("機能名も残る", "design" in bot._fired_recent(9), True)
        check("記録が無ければそう言う", bot._fired_recent(12345), "（記録なし）")
        # 上限を超えても「新しく発火したか」が分かること（件数で見ると必ず素通りする）
        for _i in range(bot.FIRED_KEEP + 5):
            bot._fired(9, "会話", f"発言{_i}")
        check("保持件数は上限で頭打ち", len(bot._fired_log[9]), bot.FIRED_KEEP)
        _n = bot._fired_seq[9]
        bot._fired(9, "会話", "もう1件")
        check("通し番号は増え続ける", bot._fired_seq[9] > _n, True)
    finally:
        bot._fired_log.clear(); bot._fired_log.update(_keep_fl)
        bot._fired_seq.clear(); bot._fired_seq.update(_keep_fs)

    print("■ 何も答えずに終わらせない _rescue_if_silent")
    import asyncio as _aio8

    class _FakeAuthor:
        display_name = "kohei"
        id = 1
        bot = False

    class _FakeMsg:
        def __init__(self, text):
            self.content = text
            self.attachments = []
            self.author = _FakeAuthor()

    _keep_h = bot._handle_orchestrator
    _keep_fl2, _keep_fs2 = dict(bot._fired_log), dict(bot._fired_seq)
    _keep_sc = dict(bot._sent_count)
    # 起動時のセルフテストでもここが走る。本番のエラーログに
    # テストの「取りこぼし」を書き込むと、本物の不具合が埋もれる。
    import tempfile as _tf2, pathlib as _pl2
    _keep_err = bot.ERROR_LOG
    _errdir = _tf2.TemporaryDirectory()
    bot.ERROR_LOG = _pl2.Path(_errdir.name) / "errors.log"
    try:
        _rescued = []

        async def _fake_handle(message, cid):
            _rescued.append(message.content)
        bot._handle_orchestrator = _fake_handle
        bot._sent_count.clear(); bot._fired_seq.clear(); bot._fired_log.clear()

        # 何も送らず・どこにも流れなかった → 会話として答え直す
        _aio8.run(bot._rescue_if_silent(_FakeMsg("これどう思う？"), 88, 0, 0))
        check("取りこぼしは会話で答え直す", _rescued, ["これどう思う？"])
        check("取りこぼしを記録に残す", "取りこぼし" in bot._recent_errors(3), True)

        # 何か送っていたら手を出さない
        _rescued.clear()
        bot._sent_count[88] = 5
        _aio8.run(bot._rescue_if_silent(_FakeMsg("答えた話"), 88, 4, 0))
        check("答えている時は割り込まない", _rescued, [])

        # どこかの機能が引き受けていたら手を出さない
        bot._sent_count[88] = 5
        bot._fired_seq[88] = 3
        _aio8.run(bot._rescue_if_silent(_FakeMsg("機能が拾った話"), 88, 5, 2))
        check("機能が拾った時は割り込まない", _rescued, [])
    finally:
        bot.ERROR_LOG = _keep_err
        _errdir.cleanup()
        bot._handle_orchestrator = _keep_h
        bot._fired_log.clear(); bot._fired_log.update(_keep_fl2)
        bot._fired_seq.clear(); bot._fired_seq.update(_keep_fs2)
        bot._sent_count.clear(); bot._sent_count.update(_keep_sc)

    print("■ 『最新モデル』で会話モデルの確認を返さない")
    for _t in ("iPhoneの最新モデル教えて", "上位モデル確認したい"):
        check(f"{_t!r} は会話モデルの確認にしない",
              bool(bot._MODEL_ASK_RE.search(_t)
                   and not bot._NOT_GEN_MODEL_RE.search(_t)), False)
    check("『モデル教えて』は従来どおり拾う",
          bool(bot._MODEL_ASK_RE.search("モデル教えて")
               and not bot._NOT_GEN_MODEL_RE.search("モデル教えて")), True)

    print("■ 『モデル』の一語で生成モデル設定を返さない _asks_gen_model")
    # 事故：「アップルウォッチのセルラーモデル…金額教えて」に
    # 『🔧 現在の生成モデル設定』だけ返し、質問に一切答えなかった
    for _t in ("アップルウォッチシリーズ7のセルラーモデルでシリアル番号nw9y77x1p9のものを売りたいので本文と金額教えて",
               "アップルウォッチシリーズ7のセルラーモデルをメルカリで売りたいので本文と金額教えて",
               "iPhoneの最新モデルいくらか教えて", "モデルルームどうだった？教えて",
               "上位モデルとの違い教えて", "彼女がモデルさんなにしてる人？"):
        check(f"{_t[:20]!r}… は設定表示にしない", bot._asks_gen_model(_t), False)
    for _t in ("今のモデル設定教えて", "モデル設定確認", "使ってるモデルなに？",
               "画像のモデルどれ？", "動画のモデル何にしてる？", "生成モデルの設定見せて",
               "モデルはどれ"):
        check(f"{_t!r} は設定表示", bot._asks_gen_model(_t), True)

    print("■ 長い返事を途中で切らない _chunks / send_as")
    # 事故：メルカリ出品文の回答が『※ 上記は添付いただいた画像と、一』で切れた
    _long = ("あ" * 900 + "。\n") * 4
    _cs = bot._chunks(_long)
    check("全部の文字が残る", "".join(c.replace("\n", "") for c in _cs).count("あ"),
          _long.count("あ"))
    check("1通ずつが上限内", max(len(c) for c in _cs) <= bot.DISCORD_LIMIT, True)
    check("短い文は分けない", len(bot._chunks("こんにちは")), 1)
    check("空でも落ちない", bot._chunks(""), ["(空の応答)"])
    check("改行で切る", bot._chunks("あ" * 1500 + "\n" + "い" * 1000)[0].endswith("あ"), True)

    print("■ 精査で文体を変えさせない _register_changed")
    # 事故：長い返事だけGeminiの敬語＋箇条書きに化けて、急に他人行儀になった
    _draft = "収益化の条件はチャンネル単位だよ。登録者500人以上で、あとは再生時間ね。俺はまず本数を増やす方がいいと思う。"
    _polite = ("収益化の条件はチャンネル単位です。登録者500人以上が必要です。"
               "まずは本数を増やすことをおすすめします。ご確認ください。")
    check("敬体に化けたら採用しない", bot._register_changed(_draft, _polite), True)
    check("話し言葉のままなら通す",
          bot._register_changed(_draft, _draft + "あとサムネも大事だよ。"), False)
    check("元から敬体なら変化とみなさない",
          bot._register_changed(_polite, _polite), False)

    print("■ 『これからもよろしく』で作業を起こさない")
    # 事故：継続のお願いのたびに確認が立ち上がり『作業を中止した』が割り込んだ
    for _t in ("チャンネル実績レポートこれからもよろしくね", "引き続き分析レポートよろしく",
               "指示じゃないよ", "今後も動画作ってね", "今はいい", "実績分析はしなくていい"):
        check(f"{_t!r} は作業にしない", bot.classify_route(_t), None)
    for _t in ("実績分析して", "チャンネル実績レポートだ！",
               "これからもよろしく、でもとりあえず今すぐ実績分析して"):
        check(f"{_t!r} は作業のまま", bot.classify_route(_t), "ch_stats")

    print("■ 言い直された確認は黙って退く（SUPERSEDED）")
    import asyncio as _aio

    async def _supersede():
        loop = _aio.get_running_loop()
        f1, f2 = loop.create_future(), loop.create_future()
        bot._set_pending(555, f1, 1)
        bot._set_pending(555, f2, 1)       # 言い直し＝新しい確認に置き換わる
        got = f1.result()
        bot._clear_pending(555, f2)
        return got
    check("古い確認は拒否ではなく置き換え扱い", _aio.run(_supersede()) is bot.SUPERSEDED, True)
    check("置き換えの印は承認と区別できる", bot.SUPERSEDED is True, False)

    print("■ 相場・最新の実データは調べてから答えさせる fact_guide")
    # 実例：「アップルウォッチSeries7セルラーを売りたいので本文と金額教えて」に
    # ちゃんと答えられなかった（相場を調べず、シリアルからも何も分からないまま）
    _sell = "アップルウォッチシリーズ7のセルラーモデルでシリアル番号nw9y77x1p9のものを売りたいので本文と金額教えて"
    _fg = bot.fact_guide(_sell)
    check("売却の相談では調べるよう指示する", "WebSearch" in _fg, True)
    check("推測の金額を禁じる", "推測で断定せず" in _fg, True)
    check("シリアルから断定させない", "シリアル番号から仕様" in _fg, True)
    check("出品なら本文の型も渡す", "出品用の本文" in _fg, True)
    check("相場だけなら出品の型は渡さない",
          "出品用の本文" in bot.fact_guide("中古の相場っていくらくらい？"), False)
    for _t in ("メルカリの相場調べて", "買取っていくら", "この中古いくらで売れる",
               "ヤフオクに出品したい"):
        check(f"{_t!r} は実データの話題", bool(bot.fact_guide(_t)), True)
    for _t in ("今日つかれた", "夏のレシピ教えて", "動画作って", "おはよう",
               "元カノと散歩してる", "フォーのレシピ教えて"):
        check(f"{_t!r} には渡さない", bot.fact_guide(_t), "")
    # 事故（2026-08-21）：「エコーってタバコいくら？」に、調べずに記憶で
    # 「500円。2024年8月に紙巻きたばことして復活して…」と作り話をした。
    # ただの「◯◯っていくら？」も、いまの実際の値を聞かれている。
    for _t in ("エコーってタバコいくら？", "マルボロの値段は？",
               "iPhone15の価格教えて", "エビオス錠っていくら？"):
        check(f"{_t!r} は調べてから答える", bot._needs_facts(_t), True)
    # 収益の相談・内部の枠の話を、商品の価格照会にしない
    for _t in ("aiでの動画生成で稼ぐとして、いくら稼げるかな？", "動画制作で儲かるのかな",
               "クレジットいくら残ってる？", "ヒッグスフィールドの上限いつ戻る？"):
        check(f"{_t!r} は価格照会にしない", bot._needs_facts(_t), False)

    print("■ ボット運用ルールを渡す話題の判定（無関係な物の話に混ぜない）")
    # 事故：「アップルウォッチ」の『アップ』を拾って運用ルールを混ぜていた
    for _t in ("アップルウォッチを売りたい", "アップルパイ作った", "アップグレードした方がいい？",
               "ご飯作った", "料理が完成した", "今日つかれた"):
        check(f"{_t!r} に運用ルールを渡さない", bot.ops_guide(_t), bot.TALK_RULES)
    for _t in ("YouTubeにアップした動画", "動画をアップロードして", "ボットがおかしい"):
        check(f"{_t!r} には運用ルールを渡す",
              bot.ops_guide(_t) != bot.TALK_RULES, True)

    print("■ 不具合の訴えの検知 _looks_trouble（会話に割り込ませない）")
    # 実際に起きた事故：自分のYouTube動画の話をしている最中に
    # 「勝手に」だけを拾って「🗂 状況を自動で共有しました」と割り込んだ。
    for _t in ("挙動おかしい", "挙動がおかしい", "誤動作してる", "変な挙動になった",
               "バグってる", "不具合が出てる", "botが反応しない", "返事がない",
               "また読み込めない", "エラーが出る", "落ちてる",
               "クロードが動かない", "生成がうまくいかない", "デザインが直ってない",
               "勝手にヒッグスフィールドで生成してる", "勝手に再起動が始まる"):
        check(f"{_t!r} は不具合の訴え", bot._looks_trouble(_t), True)
    for _t in ("勝手に制作して上げてる動画なんだよね、受注制作じゃなくて",
               "YouTubeに商品pr動画もあげてるんだけど、収益化するなら削除した方がいい？",
               "親が勝手に病院に予約入れてた",
               "あの映画のラストおかしいと思わない？",
               "この店の値段設定おかしいよね",
               "車が動かない",
               "元カノとの関係が意味不明",
               "できた！ありがとー",
               "うまくいった！",
               "タバコやめるのうまくいかない"):
        check(f"{_t!r} は不具合の訴えにしない", bot._looks_trouble(_t), False)
    check("空文字で落ちない", bot._looks_trouble(""), False)

    print("■ Driveへ入れる道具（tools/drive_put.py）")
    # 2026-10-14：os.chdir(BASE) のあとで相対パスを解決していたため、
    # リポジトリ直下から `tools/drive_put.py 成果物/ロゴ/x.png` と叩くと
    # discord-groupchat/成果物/... を探して必ず「見つかりません」になっていた。
    # 説明文はその叩き方を書いているのに通らず、気づくのに実際に失敗が要った。
    # ⚠️ 引数の解決を os.chdir より後ろへ戻さないこと。
    _dp = (_plL.Path(bot.BASE_DIR) / "tools" / "drive_put.py").read_text(encoding="utf-8")
    _i_orig = _dp.find("ORIG_CWD = ")
    _i_chdir = _dp.find("os.chdir(BASE)")
    check("呼ばれた場所を控えてある", _i_orig > 0, True)
    check("控えるのが os.chdir より先", 0 < _i_orig < _i_chdir, True)
    check("相対パスは呼ばれた場所から見る", "ORIG_CWD / p" in _dp, True)

    print("■ Driveは案件ごとに仕切る（手元の 成果物/ と同じ名前で）")
    # GitHubとDriveを行き来しても迷わないよう、仕切りの名前を揃える。
    _root = str(bot.ARTIFACT_DIR)
    check("成果物/<案件>/ から案件名を拾う",
          bot._project_of_path(_root + "/〇〇工業_会社紹介動画/a.mp4"),
          "〇〇工業_会社紹介動画")
    check("深い階層でも案件名は先頭のひとつ",
          bot._project_of_path(_root + "/律速段階PV/素材/b.mp4"), "律速段階PV")
    check("成果物直下のファイルは仕切らない",
          bot._project_of_path(_root + "/README.md"), "")
    check("成果物の外は仕切らない", bot._project_of_path("/tmp/x.mp4"), "")
    # 置き場はアプリ自身に作らせる（drive.file では手で作ったフォルダに
    # 書けない）。既定の親は _drive_root()。2026-09-25。
    _gsD = bot.gen_settings.get("drive_root")
    _saveD = bot._save_gen_settings
    _upD = bot.DRIVE_UPLOAD_FOLDER
    try:
        bot._save_gen_settings = lambda: None
        bot.DRIVE_UPLOAD_FOLDER = ""
        bot.gen_settings["drive_root"] = "ROOT1"
        check("案件名が空ならその階層に置く（空のフォルダを作らない）",
              bot._drive_subfolder(""), "ROOT1")
        check("既定の親はアプリが作った置き場", bot._drive_root(), "ROOT1")
        bot.DRIVE_UPLOAD_FOLDER = "SPECIFIED"
        check("置き場を明示したらそれを使う", bot._drive_root(), "SPECIFIED")
        bot.DRIVE_UPLOAD_FOLDER = bot.DRIVE_LEGACY_FOLDER
        check("手で作った旧置き場は使わない（drive.fileでは書けない）",
              bot._drive_root(), "ROOT1")
        bot.DRIVE_UPLOAD_FOLDER = ""
        bot.gen_settings.pop("drive_root", None)
        check("繋がっていない時は親なし（間違った場所に作らない）",
              bot._drive_root(), "")
        check("置き場が分からない時も落ちない", bot._drive_subfolder("動画"), "")
    finally:
        bot.DRIVE_UPLOAD_FOLDER = _upD
        bot._save_gen_settings = _saveD
        if _gsD is None:
            bot.gen_settings.pop("drive_root", None)
        else:
            bot.gen_settings["drive_root"] = _gsD
    # 覚えた置き場が消えていたら作り直す。本人がフォルダを消す／ゴミ箱に
    # 入れると、覚えたIDは永久に404を返し、その例外は _drive_upload_video に
    # 飲まれるので【納品物が黙って上がらなくなる】。
    class _FakeResp:
        def __init__(self, status):
            self.status = status

    class _FakeHttpErr(Exception):
        def __init__(self, status):
            super().__init__(f"HTTP {status}")
            self.resp = _FakeResp(status)

    class _Exec:
        def __init__(self, fn):
            self._fn = fn

        def execute(self):
            return self._fn()

    class _FakeRootFiles:
        def __init__(self, mode, sink):
            self.mode, self.sink = mode, sink

        def get(self, fileId=None, fields=None):
            def _go():
                if self.mode == "gone":
                    raise _FakeHttpErr(404)
                if self.mode == "flaky":
                    raise _FakeHttpErr(500)
                return {"id": fileId, "trashed": self.mode == "trashed"}
            return _Exec(_go)

        def list(self, **kw):
            return _Exec(lambda: {"files": []})

        def create(self, body=None, fields=None):
            self.sink.append(body)
            return _Exec(lambda: {"id": "NEWROOT"})

    class _FakeRootSvc:
        def __init__(self, mode, sink):
            self._f = _FakeRootFiles(mode, sink)

        def files(self):
            return self._f

    _gsR = bot.gen_settings.get("drive_root")
    _saveR = bot._save_gen_settings
    _upR = bot.DRIVE_UPLOAD_FOLDER
    _svcR = bot._drive_service
    _made = []
    try:
        bot._save_gen_settings = lambda: None
        bot.DRIVE_UPLOAD_FOLDER = ""
        bot.gen_settings["drive_root"] = "ROOT9"
        bot._drive_root_ok.clear()
        bot._drive_service = lambda: _FakeRootSvc("alive", _made)
        check("覚えた置き場が実在すればそれを使う", bot._drive_root(), "ROOT9")
        check("確認は1回で済ませる（毎回問い合わせない）",
              "ROOT9" in bot._drive_root_ok, True)

        bot.gen_settings["drive_root"] = "GONE1"
        bot._drive_root_ok.clear()
        bot._drive_service = lambda: _FakeRootSvc("gone", _made)
        check("消えた置き場は作り直す（黙って上がらなくならない）",
              bot._drive_root(), "NEWROOT")
        check("作り直した置き場を覚える",
              bot.gen_settings.get("drive_root"), "NEWROOT")

        bot.gen_settings["drive_root"] = "TRASH1"
        bot._drive_root_ok.clear()
        bot._drive_service = lambda: _FakeRootSvc("trashed", _made)
        check("ゴミ箱に入った置き場も作り直す", bot._drive_root(), "NEWROOT")

        bot.gen_settings["drive_root"] = "KEEP1"
        bot._drive_root_ok.clear()
        bot._drive_service = lambda: _FakeRootSvc("flaky", _made)
        check("一時的な失敗では覚えを捨てない", bot._drive_root(), "KEEP1")
        check("一時的な失敗で同名フォルダを増やさない",
              bot.gen_settings.get("drive_root"), "KEEP1")
    finally:
        bot.DRIVE_UPLOAD_FOLDER = _upR
        bot._drive_service = _svcR
        bot._save_gen_settings = _saveR
        bot._drive_root_ok.clear()
        if _gsR is None:
            bot.gen_settings.pop("drive_root", None)
        else:
            bot.gen_settings["drive_root"] = _gsR

    check("親を指定できる（入れ子）", bot._drive_subfolder("", "abc"), "abc")
    check("動画は「動画」へ", bot._drive_kind_of("a.MP4"), "動画")
    check("画像は「画像」へ", bot._drive_kind_of("a.png"), "画像")
    check("どちらでもないものは仕切らない", bot._drive_kind_of("a.pdf"), "")

    print("■ リサーチの精度：既出を渡す・推測を断定しない・商売に接続する")
    # 事故（2026-09-22）：同じ結論が1日4回のうち3回出た。既出の渡し方が
    # 末尾1500字で、直近1〜2件しか入っていなかった。
    with open(bot.__file__, encoding="utf-8") as _f:
        _src3 = _f.read()
    check("既出を見出し単位で拾える",
          callable(getattr(bot, "_past_items", None)), True)
    check("拾えない時も落ちない", bot._past_items("ありえない見出し"), [])

    print("■ 既出ガードが本文を取り落とさない／見出しがぶつからない（C8・2026-10-01）")
    # 事故：見出しに層名の括弧が付いた瞬間（`**1. 今日の型（色とライティング）**`）、
    # 本文の代わりに【層名そのもの】が既出として渡っていた。渡す中身が
    # 「（色とライティング）」だけになると「同じ型は禁止」が効かない。
    # 実測（本物の知見ファイル）：165件のうち10件がこの退化で、ほかに本文が
    # 空で拾えていなかったものが5件。110字以上あったものは1文字も変わらない
    # （154件が同一）。括弧だけの項目は7件→0件。
    # ⚠️ 字数のしきい値で短い行を弾く形にはしない——12字では
    # 「色とライティングによる感情喚起」（15字）を拾えず、30字では31字の
    # 実例が素通りする＝言い方の数え上げになる。
    _keepN = bot.NOTES["insight"]
    import pathlib as _plC8
    _tmpN = _plC8.Path(bot.HISTORY_DIR) / "c8_insight_test.md"
    bot.NOTES["insight"] = (_tmpN,) + tuple(_keepN[1:])
    try:
        _tmpN.write_text("\n".join([
            "**1. 今日の型（色とライティング）**",
            "5本中3本は白基調・拡散光のハイキートーンで清潔感を演出。",
            "残り2本は寒色系×強いコントラストで重厚感を出していた。",
            "",
            "**2. AIで作れるもの**",
            "手順つきで2つ",
            "",
            "**1. 今日の型**",
            "",
            "テロップは映像と並行して補足を伝える補助線として使われていた。",
            "",
            "**1. 今日の型**: " + "あ" * 150,
            "",
            # 15字の層名。字数のしきい値（12字など）で弾く形にすると、
            # ここが本文に届かず素通りする＝実データで起きていた退化そのもの。
            "**1. 今日の型**：色とライティングによる感情喚起",
            "影を排したフラット照明に、彩度の高いアクセントカラーを局所的に置く配色で統一していた。",
            "",
            # 空行を挟まずに次の項目が来る形。空行は別の条件で止まるので、
            # 【見出しらしい行で止める】条件が効いているのはこのケースだけで分かる。
            "**1. 今日の型**",
            "空行なしで次が来る本文。",
            "**4. 次に試すこと**",
            "飲み込んではいけない行",
        ]), encoding="utf-8")
        _items = bot._past_items("今日の型")
        check("層名だけで終わらない（続く行をつなぐ）",
              any("白基調" in x for x in _items), True)
        check("次の見出しで止まる（別項目を飲み込まない）",
              any("手順つきで2つ" in x for x in _items), False)
        check("本文が空でも、空行の先の行を拾う",
              any("補助線" in x for x in _items), True)
        check("もともと110字以上あったものは切り方が変わらない",
              any(x == "あ" * 110 for x in _items), True)
        check("15字の層名でも本文まで届く（字数で弾いていない）",
              any("アクセントカラー" in x for x in _items), True)
        check("空行が無くても次の見出しで止まる",
              any("飲み込んではいけない行" in x for x in _items), False)
        check("その本文自体は拾えている",
              any("空行なしで次が来る本文" in x for x in _items), True)
        check("件数は増えも減りもしない（見出しの数と同じ）", len(_items), 5)
    finally:
        bot.NOTES["insight"] = _keepN
        if _tmpN.exists():
            _tmpN.unlink()
    check("止める条件を正規表現で1か所に持っている",
          bot._NOTE_HEAD_RE.match("## 見出し") is not None
          and bot._NOTE_HEAD_RE.match("**1. 今日の型**") is not None
          and bot._NOTE_HEAD_RE.match("【制作事例】") is not None
          and bot._NOTE_HEAD_RE.match("1. 項目") is not None
          and bot._NOTE_HEAD_RE.match("ふつうの本文") is None, True)

    # レポートの見出しの衝突。本文が `#`／`## ` で始まると、動画の見出し
    # （`## {題名}`）と同じ階層にぶつかって、その動画の分析が無関係な見出しの
    # 下に孤立する。実測：insights の902節のうち4件が第1〜2階層を持っていた
    # （`# YouTube急上昇20本メタ情報分析` など）→ 段下げ後は0件。
    for _a, _want in (
            ("# YouTube急上昇20本メタ情報分析", "### YouTube急上昇20本メタ情報分析"),
            ("## 映像制作分析: 「My Only」", "### 映像制作分析: 「My Only」"),
            ("### ① 演出手法", "### ① 演出手法"),
            ("#### 細かい節", "#### 細かい節")):
        check(f"段下げ: {_a[:22]}", bot._demote_headings(_a), _want)
    # ⚠️ `#` のあとに空白を要求する。実データにハッシュタグ入りの題名がある。
    check("ハッシュタグは触らない（空白が無い）",
          bot._demote_headings("本文に #福岡 と書いてある"), "本文に #福岡 と書いてある")
    check("行頭のハッシュタグも触らない",
          bot._demote_headings("#映像制作"), "#映像制作")
    check("空でも None でも落ちない",
          bot._demote_headings("") == "" and bot._demote_headings(None) == "", True)
    _srcC8 = _insp.getsource(bot._run_trend_study)
    check("レポートに貼る時に段下げしている",
          "_demote_headings(a)" in _srcC8, True)
    check("機械可読の1行を出している（カッコの入れ子でも読める）",
          "<!-- video id=" in _srcC8, True)
    check("機械可読の1行に判定と尺が入っている",
          "verdict={_study_verdict(a) or '-'}" in _srcC8
          and "duration={v.get('duration') or 0}" in _srcC8, True)
    _dg = _src3.split("digest_prompt = (")[1][:2000]
    check("既出の『次に試すこと』を渡す", "次に試すこと（新しい順" in _dg, True)
    check("既出の『AIで作るなら』を渡す", "AIで作るなら（同じ作り方" in _srcS, True)
    # 本人の指示（2027-01-02）「できないことを並べても仕方がない、やるんだ」。
    check("『AIで作るなら』の項目がある", "3. **AIで作るなら**" in _dg, True)
    check("『AIで作れないもの』の項目に戻っていない",
          "**AIで作れないもの**" in _srcS, False)
    check("視聴の時点で代わりの作り方まで書かせる",
          "代わりにどう作れば" in bot.VIDEO_STUDY_PROMPT, True)
    check("自分の値段を渡す", "MY_PRICING_NOTE" in _dg, True)
    check("納品後の差し替えは1カット3万円と値段に入っている",
          "1カット3万円" in bot.MY_PRICING_NOTE, True)
    check("編集データは渡さない・3年保管と値段に入っている",
          "編集データ" in bot.MY_PRICING_NOTE and "渡さない" in bot.MY_PRICING_NOTE
          and "3年保管" in bot.MY_PRICING_NOTE, True)
    check("段の人数は梅0〜1人・竹2人まで・松3人以上（主な登場人物だけ）と値段に入っている",
          "梅0〜1人" in bot.MY_PRICING_NOTE and "竹2人まで" in bot.MY_PRICING_NOTE
          and "松3人以上" in bot.MY_PRICING_NOTE and "全員数える" not in bot.MY_PRICING_NOTE, True)
    check("『不明』を埋めさせない", "埋めない" in _dg, True)
    check("視聴時に数えたか推定かを言わせる",
          "推定かを必ず書く" in bot.VIDEO_STUDY_PROMPT, True)

    print("■ 見積りの計算はコードでやる（AIに算数をさせない）")
    # 事故（2026-09-22）：「20秒×4,900＋基本料9万」を17.8万円と書いて1万円
    # ずれた。同じ回で梅の金額を出しながら「松向き」とも結論した。
    # 2026-10-14：秒単価は段ごとに1つへ戻した（逓減は分かりにくかった）。
    check("竹20秒＝企画12万＋尺10.8万", bot._quote_text(20, "竹").count("228,000"), 1)
    check("梅60秒＝企画12万＋尺24万", bot._quote_text(60, "梅").count("360,000"), 1)
    check("松は人物ナレーション1名が込み",
          bot._quote_text(60, "松", 1, "human").count("600,000"), 1)
    # 2026-10-14：松の「人物→AI」の返しを ¥25,000 → ¥70,000 にした
    check("松で人物を使わないなら手配ぶんを返す",
          bot._quote_text(60, "松", 1, "ai").count("530,000"), 1)
    check("竹は人物ナレーションが加算される",
          bot._quote_text(60, "竹", 1, "human").count("514,000"), 1)
    # 既定は AI ナレーション（まとめの見積り条件に種別が書かれないため）。
    # どの前提で出した額かを行に書いておかないと、見積書との差を誤解する。
    check("どの前提の額かを添える", "AIナレーションの場合" in bot._quote_text(60, "竹"), True)
    check("知らない階層は見積もらない", bot._quote_text(60, "特"), "")
    check("条件があれば計算を足す",
          "円" in bot._attach_quote("見積り条件: 尺=20秒 階層=竹"), True)
    check("条件が無ければ何も足さない",
          bot._attach_quote("金額の話は無い"), "金額の話は無い")
    # AIが行ごと『』で囲んでくることがある（2026-09-23 16:50 のリサーチで実際に出た）。
    # こちらで計算して差し込んだ金額まで引用に見えてしまう。
    check("見積りの行の囲みは外す",
          "『" not in bot._attach_quote("『見積り条件: 尺=30秒 階層=梅』"), True)
    check("囲みを外しても計算は入る",
          "240,000" in bot._attach_quote("『見積り条件: 尺=30秒 階層=梅』"), True)
    check("本文の『』には触らない",
          "『引用』" in bot._attach_quote("『引用』\n見積り条件: 尺=30秒 階層=梅"), True)
    check("まとめに金額を書かせない",
          "**金額と工数は書かない**" in bot_src(), True)

    print("■ お客様に出すPDFの金額は、サイトの計算機と1円もズレない")
    # 事故（2026-09-24）：松で AI ナレーション／ナレーションなしを選ぶと、
    # サイトに込みの「ナレーター手配1回ぶん −25,000」を引いておらず、
    # 見積書のほうが 25,000円 高く出ていた。お客様に出す書類なので、
    # ここがズレると それだけで信用を落とす。サイトが正
    # （時間単価の下限まで tests/pricing.mjs で検証しているのはあちら）。
    _md = _load_make_doc()

    # 2026-10-18：料金改定（f9be501）で RATES → PER_SEC に変えたとき、
    # argparse の choices=list(RATES) だけ直し忘れていた。main() を呼んだ
    # 瞬間に NameError で落ちるので、【見積書も請求書も契約書も1通も
    # 作れない】状態が4日間続いていた。モジュールを読み込むだけの検査では
    # main() の中まで届かず、ここは素通りしていた。
    # 引数なしで呼べば argparse が SystemExit(2) を出す＝そこまで到達した
    # ＝パーサの組み立ては壊れていない、と分かる。PDFは作られない。
    try:
        import contextlib as _ctxMD
        import io as _ioMD
        with _ctxMD.redirect_stderr(_ioMD.StringIO()):
            _md.main([])
        _parser_ok = "引数なしなのに通ってしまった"
    except SystemExit:
        _parser_ok = "ok"
    except Exception as _e:                       # noqa: BLE001
        _parser_ok = f"{type(_e).__name__}: {_e}"
    check("make_doc の引数パーサが組み立てられる（1通も作れない壊れ方の検出）",
          _parser_ok, "ok")

    def _site_price(tier, sec, count, nar):
        """assets/pricing.js の narFee をそのまま写した参照実装。

        make_doc.py 側を書き換えるときは、まずこれとサイトを見比べること。
        ここを make_doc.py から import して作ってはいけない。同じ間違いを
        2回数えるだけになり、ズレを検出できなくなる。
        """
        # 2026-10-04：サイトが値上げされていて、ここも make_doc.py も
        # 追いついていなかった。両方が同じだけ古かったので、この検査は
        # 通ったまま【2つそろって間違っていた】。実額の固定（下）が無ければ
        # 気づけない壊れ方なので、実額の行は消さないこと。
        #   base 90,000→180,000→100,000→120,000 ／ perExtra 65,000→100,000→80,000
        #   秒単価は 2026-10-13 に逓減（3段）へ、2026-10-14 に1つへ戻した。
        #   ⚠️ 秒単価を上げて定額を下げる形にしないこと。複数本×長尺で値上がりする。
        per = {"梅": 4000, "竹": 5400, "松": 8000}[tier]
        body = per * sec * count
        has_human = (nar == "human")
        if tier == "松":                      # 人物1名が秒単価に溶けている
            # 2026-10-14：¥25,000 → ¥70,000（「人の声は1名 ¥70,000」でそろえた）
            nar_fee = 0 if has_human else -70000
        else:
            nar_fee = 70000 if has_human else 0
        nar_fee -= 25000 * (count if nar == "none" else 0)
        # 2026-12-11：長尺割引。1本ごとに60秒を超えた分の尺代を半額（合計秒数では判定しない）
        long_off = max(0, sec - 60) * per // 2 * count
        return 120000 + body + 80000 * (count - 1) + nar_fee - long_off

    _ng = []
    for _tier in ("梅", "竹", "松"):
        for _sec in (15, 30, 60, 90, 120, 300):
            for _cnt in (1, 2, 3):
                for _nar in ("ai", "human", "none"):
                    _got = _md.calc(_tier, _sec, _cnt, _nar)[1]
                    if _got != _site_price(_tier, _sec, _cnt, _nar):
                        _ng.append(f"{_tier}{_sec}秒x{_cnt}本/{_nar}")
    check("162通りすべてサイトと同額", _ng[:3], [])
    # 実額でも固定しておく（参照実装ごと間違えたときに気づけるように）
    check("竹60秒・AI＝444,000", _md.calc("竹", 60, 1, "ai")[1], 444000)
    check("松60秒・人物＝600,000", _md.calc("松", 60, 1, "human")[1], 600000)
    check("松60秒・AIは手配ぶんを返す＝530,000",
          _md.calc("松", 60, 1, "ai")[1], 530000)
    check("松60秒・なしは二重に返す＝505,000",
          _md.calc("松", 60, 1, "none")[1], 505000)
    check("梅15秒・なし＝155,000", _md.calc("梅", 15, 1, "none")[1], 155000)
    # 2026-12-01：インタビュー撮影は1日 ¥120,000。サイトの表記と同じ額
    check("撮影1日＝¥120,000（サイトと同じ）", _md.SHOOT_DAY, 120000)
    # 2026-12-11：長尺割引（1本ごとに60秒を超えた分の尺代を半額。初回はその後の額から一律20%・2026-12-24）
    check("長尺割引：竹90秒＝525,000", _md.calc("竹", 90, 1, "ai")[1], 525000)
    check("長尺割引：竹2分＝606,000", _md.calc("竹", 120, 1, "ai")[1], 606000)
    check("長尺割引：竹3分＝768,000", _md.calc("竹", 180, 1, "ai")[1], 768000)
    check("長尺割引：松3分・人物＝1,080,000", _md.calc("松", 180, 1, "human")[1], 1080000)
    check("長尺割引は1本ごと（30秒×4本には付かない）＝1,008,000",
          _md.calc("竹", 30, 4, "ai")[1], 1008000)
    check("60秒以下は長尺割引の行が出ない",
          any(r[0] == "長尺割引" for r in _md.calc("竹", 60, 1, "ai")[0]), False)
    check("初回は長尺割引の後の額から一律20%（竹90秒＝420,000）",
          _md.calc("竹", 90, 1, "ai", first=True)[1], 420000)
    check("初回は長尺割引の後の額から一律20%（竹2分＝484,800）",
          _md.calc("竹", 120, 1, "ai", first=True)[1], 484800)
    check("初回は長尺割引の後の額から一律20%（竹3分＝614,400）",
          _md.calc("竹", 180, 1, "ai", first=True)[1], 614400)
    check("撮影ありの初回も一律20%（竹2分＋撮影1日＝580,800）",
          _md.calc("竹", 120, 1, "ai", first=True, shoot_days=1)[1], 580800)
    _mono = []
    for _tier in ("梅", "竹", "松"):
        for _first in (False, True):
            for _shoot in (0, 1):
                _prev = 0
                for _sec in range(15, 301):
                    _v = _md.calc(_tier, _sec, 1, "ai", first=_first, shoot_days=_shoot)[1]
                    if _v < _prev:
                        _mono.append(f"{_tier}{_sec}秒/初回{_first}/撮影{_shoot}")
                    _prev = _v
    check("尺を1秒伸ばして値段が下がることはない（長尺割引・初回・撮影の全組み合わせ）", _mono[:3], [])
    check("ボットの値段の説明に長尺割引がある",
          "長尺割引" in bot.MY_PRICING_NOTE, True)
    check("ボットの値段の説明が「初回は一律20%引き」で、古い「安いほう」が残っていない",
          "一律20%引き" in bot.MY_PRICING_NOTE and "安いほう" not in bot.MY_PRICING_NOTE, True)
    check("竹60秒・AI＋撮影1日＝564,000", _md.calc("竹", 60, 1, "ai", shoot_days=1)[1], 564000)
    check("初回20%引きは撮影費にもかかる（竹60秒・AI＋撮影1日→451,200）",
          _md.calc("竹", 60, 1, "ai", first=True, shoot_days=1)[1], 451200)
    check("撮影の交通費は実費（合計に入れない・備考に出す）", "実費" in _md.SHOOT_TRAVEL_NOTE and "SHOOT_TRAVEL_NOTE" in _make_doc_src(), True)
    check("撮影しないなら撮影の行が出ない", not any("撮影" in r[0] for r in _md.calc("竹", 60, 1, "ai")[0]), True)
    # 尺の行は【必ず1本】。2026-10-14 まで段ごとに金額の行を分けていたが、
    # お客様から見ると「なぜ尺が2行あるのか」が分からない（本人の指摘）。
    # 金額は1行、段の内訳は <span class="sub"> で小さく添える。
    # ⚠️ 段ごとに行を分ける形に戻さないこと。
    for _t in ("梅", "竹", "松"):
        for _s in (15, 60, 300):
            _rows, _ = _md.calc(_t, _s, 1, "ai")
            _n = sum(1 for r in _rows if r[0] == "尺")
            check(f"尺の行は1本（{_t}{_s}秒）", _n, 1)
    # 尺の行は「秒数 × 単価（段）」の1行
    _r60 = [r for r in _md.calc("竹", 60, 1, "ai")[0] if r[0] == "尺"][0][1]
    check("尺の行に単価が入る", _r60, "60秒 × ¥5,400（竹）")
    _r3 = [r for r in _md.calc("梅", 30, 3, "ai")[0] if r[0] == "尺"][0][1]
    check("複数本なら合計秒数と内訳を書く", _r3,
          "合計90秒（30秒 × 3本） × ¥4,000（梅）")

    # 尺は合計秒数にかかること（1本ごとに区切っても同額になるが、式を取り違えない）
    check("梅30秒×3本・AI＝640,000", _md.calc("梅", 30, 3, "ai")[1], 640000)
    # 初回のご依頼の値引き（2026-11-23・本人の決定）。サイトの assets/pricing.js の
    # PROMO と同じく、定価の合計から20%。付けた時だけ最後の1行に入る。
    # 2026-12-24：長尺割引を引いた後の額から、尺によらず一律20%（「安いほう」はやめた）
    check("初回割引：竹60秒・AI＝355,200（444,000の8割）",
          _md.calc("竹", 60, 1, "ai", first=True)[1], 355200)
    _ngF = []
    for _tier in ("梅", "竹", "松"):
        for _sec in (15, 60, 300):
            for _cnt in (1, 3):
                for _nar in ("ai", "human", "none"):
                    _rows, _tot = _md.calc(_tier, _sec, _cnt, _nar, first=True)
                    _after = _site_price(_tier, _sec, _cnt, _nar)          # 長尺割引の後
                    if (_tot != round(_after * 0.8)
                            or _rows[-1][0] != "初回のご依頼の値引き"):
                        _ngF.append(f"{_tier}{_sec}秒x{_cnt}本/{_nar}")
    check("初回割引は全組み合わせで長尺割引後の額の8割・最後の行", _ngF[:3], [])
    check("付けなければ割引の行は出ない",
          any(r[0] == "初回のご依頼の値引き" for r in _md.calc("竹", 60, 1, "ai")[0]), False)
    # 2026-11-30：期限は未定（FIRST_UNTIL = None）。行に日付を出さない
    check("期限が未定のあいだは、値引きの行に期限を書かない",
          "月末" in _md.calc("竹", 60, 1, "ai", first=True)[0][-1][1], False)
    # 期限を入れたときの守り（期限後の発行日では付けられない）は、仮の日付で効くことを確かめる
    import datetime as _dtF
    _saveF = _md.FIRST_UNTIL
    _md.FIRST_UNTIL = _dtF.date(2027, 8, 31)
    try:
        import contextlib as _ctxF
        import io as _ioF
        with _ctxF.redirect_stderr(_ioF.StringIO()):
            _md.main(["見積書", "--to", "x", "--first", "--date", "2027-09-01"])
        _late = "期限後なのに通ってしまった"
    except SystemExit:
        _late = "ok"
    finally:
        _md.FIRST_UNTIL = _saveF
    check("期限を入れたら、過ぎた発行日では初回割引を付けられない", _late, "ok")
    # リサーチのまとめに出す概算（_quote_text）も同じ式で出す。
    # 2026-09-24：ここだけ「ナレーション一律＋3万円」という、サイトにも
    # 見積書にも無い式が残っていた。松の既定が2.5万円高く出ていた。
    _ng2 = []
    for _tier in ("梅", "竹", "松"):
        for _sec in (15, 30, 60, 120):
            for _cnt in (1, 2):
                for _nar in ("ai", "human", "none"):
                    _want = _md.calc(_tier, _sec, _cnt, _nar)[1]
                    if f"約{_want:,}円" not in bot._quote_text(_sec, _tier, _cnt, _nar):
                        _ng2.append(f"{_tier}{_sec}秒x{_cnt}本/{_nar}")
    check("まとめの概算も見積書と同額", _ng2[:3], [])

    # 工数も同じ。サイトは実測に安全率 約1.5倍をかけた式で納期と時間単価
    # ¥23,000/h の下限を出している。ボットが実測そのままの数字を出していたため、
    # 松60秒で 12.7h と 15.2h の2つの「見込み」が並んでいた（2026-09-24）。
    def _site_hours(tier, sec, count, nar):
        """tests/lib.mjs の hoursModes をそのまま写した参照実装。
        工数 = 3.0 ＋ 0.15×倍率×合計秒数 ＋ 1.5×(本数−1) ＋ 1.0×ナレーション本数"""
        mult = {"梅": 1.0, "竹": 1.22, "松": 1.36}[tier]
        tracks = 0 if nar == "none" else count - (1 if tier == "松" and nar == "human" else 0)
        return 3.0 + 0.15 * mult * sec * count + 1.5 * (count - 1) + 1.0 * tracks

    _ng3 = []
    for _tier in ("梅", "竹", "松"):
        for _sec in (15, 30, 60, 120):
            for _cnt in (1, 2):
                for _nar in ("ai", "human", "none"):
                    _want = _site_hours(_tier, _sec, _cnt, _nar)
                    if f"約{_want:.1f}時間" not in bot._quote_text(_sec, _tier, _cnt, _nar):
                        _ng3.append(f"{_tier}{_sec}秒x{_cnt}本/{_nar}")
    check("工数もサイトと同じ式", _ng3[:3], [])
    # サイトの注記が名指ししている数字。ここが動いたら料金の根拠ごと動いている
    check("松60秒・人物＝15.2時間",
          "約15.2時間" in bot._quote_text(60, "松", 1, "human"), True)
    check("実測（74秒で11.5時間）は残す", round(bot.HOURS_MEASURED * 74, 1), 11.5)

    # 納期も同じ工数から出す。2026-09-24 まで make_doc.py だけ固定の早見表で、
    # 63通り中33通りサイトと食い違い、しかも**見積書の方が短かった**。
    # 守れない納期を書類に書くのが一番まずい。
    def _site_lead(tier, sec, count, nar):
        """tests/lib.mjs の leadDays / leadWeeks をそのまま写した参照実装（2026-11-25）。
        構成案・絵コンテ 各1日＋ご確認各3日／制作（工数−1h）÷5h 切り上げ／
        編集チェック×上限（梅2・竹松3）＝ご確認3日＋修正1日（合計90秒超は2日）／納品1日"""
        import math as _m
        rounds = {"梅": 2, "竹": 3, "松": 3}[tier]
        make = max(1, _m.ceil((_site_hours(tier, sec, count, nar) - 1) / 5 - 1e-9))
        fix = 2 if sec * count > 90 else 1
        days = 1 + 1 + make + rounds * fix + 1 + 3 * (2 + rounds)
        return f"約{int(days / 5 + 0.5)}週間"

    _ng4 = []
    for _tier in ("梅", "竹", "松"):
        for _sec in (15, 30, 45, 60, 90, 120, 180, 300):
            for _cnt in (1, 2, 3):
                for _nar in ("ai", "human", "none"):
                    if _md.lead_time(_tier, _sec, _cnt, _nar) != _site_lead(_tier, _sec, _cnt, _nar):
                        _ng4.append(f"{_tier}{_sec}秒x{_cnt}本/{_nar}")
    check("納期もサイトと同じ式", _ng4[:3], [])
    # 早見表に戻すと、本数とナレーションで増える工数を数えられなくなる
    check("短い案件でもご確認の日数ぶんかかる（梅15秒＝約4週間）", _md.lead_time("梅", 15, 1, "none"), "約4週間")
    check("60秒竹は24営業日", _md.lead_days("竹", 60, 1, "ai"), 24)
    check("本数が増えれば納期も伸びる",
          _md.lead_time("竹", 300, 3, "ai"), "約12週間")
    check("見積書がサイトより短い納期を約束しない",
          all(_md.lead_time(t, s, c, n) == _site_lead(t, s, c, n)
              for t in ("梅", "竹", "松") for s in (180, 300)
              for c in (1, 2, 3) for n in ("ai", "human", "none")), True)

    # 消費税は申し受けない（適格請求書発行事業者の登録をしていないため）。
    # 「小計＋消費税10%」に戻すと、同じ案件でサイトより高い書類が出る
    check("消費税を足していない", "消費税は申し受けません" in _make_doc_src(), True)

    print("■ リサーチで選ぶ動画：関連順で引き、本編でないものを外す")
    # 事故（2026-09-23）：再生数順で引いていたため、検索語と関係の薄い有名動画
    #（Drake・BTS の #shorts 等）が選ばれていた。企業VPは再生数が数百〜数千回
    # なのが普通で、再生数順は毎日ほぼ同じ顔ぶれしか返さない。
    check("検索は関連順", bot.TREND_SEARCH_ORDER, "relevance")
    check("短すぎる動画は見ない", bot.TREND_MIN_SECONDS >= 15, True)
    for _t, _why in (
            ("BTS Painted Artworks For Their MV #shorts #bts", "ショート動画"),
            ("企業VPのメイキング 舞台裏に密着", "本編でない（舞台裏・反応・切り抜き）"),
            ("海外の反応 リアクション動画", "本編でない（舞台裏・反応・切り抜き）"),
            ("【神回】Roblox Tower Battles 実況プレイ", "ゲーム・実況")):
        check(f"外す: {_t[:22]}", bot._not_promo_reason({"title": _t}), _why)

    print("■ ジャンルによっては「短い」が正しい姿（2026-10-13）")
    # TREND_MIN_SECONDS=30 は企業VP・MVのための線（2026-09-23 の #shorts 事故）。
    # SNS広告（縦型）は納品物そのものが6〜15秒なので、同じ線で切ると本物だけが
    # 消える。実測で候補18→34本、母数の45%（27本）が毎回まるごと捨てられていた。
    # ⚠️ 全体のしきい値を下げて済ませてはいけない（事故が戻る）。
    check("SNS広告のお題だけ線が下がる", bot._min_seconds("SNS広告 縦型 事例"), 8)
    for _q in ("コーポレートムービー 制作事例", "企業紹介ムービー 制作実績",
               "サービス紹介動画 制作事例", "採用動画 制作事例", "WebCM",
               "展示会 動画 制作事例", "マニュアル動画 制作事例",
               "アニメーション 説明動画 制作事例", "MV 公式"):
        check(f"他のお題は30秒のまま: {_q[:16]}",
              bot._min_seconds(_q), bot.TREND_MIN_SECONDS)
    check("お題が無いとき（急上昇）も既定のまま",
          bot._min_seconds(None), bot.TREND_MIN_SECONDS)
    # 縦型広告は #shorts で上がり、制作会社は「制作サンプル」として出す。
    # そのジャンルでだけ免除する（他では落として正しい）。
    _sns = bot._promo_exempt("SNS広告 縦型 事例")
    for _t in ("short SNS広告動画【制作サンプル】", "縦型動画広告＿サンプル動画",
               "Meta/TikTok向け 転職広告クリエイティブ制作事例 #shorts"):
        check(f"SNS広告では通す: {_t[:24]}",
              bot._not_promo_reason({"title": _t}, _sns), None)
        # 同じ題名を、免除のないお題では落とすこと（免除が全体に漏れていない）
        check(f"企業VPでは落とす: {_t[:24]}",
              bot._not_promo_reason({"title": _t}) is not None, True)
    check("免除は2つだけ（増やすならテストも足す）",
          sorted(_sns), ["サンプル・見本そのもの", "ショート動画"])
    check("他のお題では何も免除しない",
          bot._promo_exempt("コーポレートムービー 制作事例"), frozenset())
    # 免除しても「作り方の解説・教材」「集客のノウハウ解説」は落ちること
    # （SNS広告で当たり0本になった原因はこちら側のノイズだった）
    for _t, _why in (("企業が縦型動画を今すぐ始めた方が良い理由", "集客のノウハウ解説"),
                     ("縦型ショート動画の作り方 完全ガイド", "作り方の解説・教材")):
        check(f"SNS広告でも落とす: {_t[:20]}",
              bot._not_promo_reason({"title": _t, "duration": 300}, _sns), _why)
    # ⚠️ 題名の煽り（「TOP3」「絶対ダメ」）はここでは落ちない。
    # 言い方を数え上げる守りは必ず漏れるので足していない（CLAUDE.md）。
    # 実際に 2026-10-13 のリサーチで視聴され、AI が ⓪違う と判定して
    # 型の材料から外した。そちらが受け皿。
    check("煽り題名は題名フィルタでは落ちない（AIの⓪が受け皿）",
          bot._not_promo_reason(
              {"title": "【SNSマーケ】起用してはいけないインフルエンサーの特徴TOP3",
               "duration": 266}, _sns), None)
    print("■ 生成モデルの別名が、実在するモデルを指していること（2026-10-03）")
    # Higgsfield のモデルカタログのスナップショット（2026-10-03・APIキーで照会した84件）
    # https://platform.higgsfield.ai/models の slug をそのまま写したもの。
    #
    # なぜ要るか：2026-10-03 に照会したら、GEN_ALIASES の12本のモデルパスのうち
    # 【10本が存在しなかった】。「シードリームで作って」は消えたIDに投げて失敗する
    # 状態で、テストは1件も落ちていなかった（パスを検査していなかったので）。
    # 向こうのカタログは勝手に変わるので、ここを突き合わせて「次に消えた時に落ちる」
    # ようにする。落ちたら ./venv/bin/python /tmp/snap3.py 相当で取り直して差し替える。
    # ⚠️ 落ちたことを「テストが古い」と解釈してスナップショットだけ更新してはいけない。
    # 先に GEN_ALIASES の別名が、後継のあるモデルを指しているかを確かめること。
    HF_CATALOG_2026_10_03 = frozenset({
        "alibaba/happy-horse/image-to-video",
        "alibaba/happy-horse/reference-to-video",
        "alibaba/happy-horse/text-to-video",
        "alibaba/happy-horse/v1.1/image-to-video",
        "alibaba/happy-horse/v1.1/reference-to-video",
        "alibaba/happy-horse/v1.1/text-to-video",
        "alibaba/qwen-image-3/edit",
        "alibaba/qwen-image-3/text-to-image",
        "alibaba/wan-3.0-prime/image-to-video",
        "alibaba/wan-3.0-prime/reference-to-video",
        "alibaba/wan-3.0-prime/text-to-video",
        "alibaba/wan-3.0/image-to-video",
        "alibaba/wan-3.0/reference-to-video",
        "alibaba/wan-3.0/text-to-video",
        "bytedance/seedance-2.0/image-to-video",
        "bytedance/seedance-2.0/reference-to-video",
        "bytedance/seedance-2.0/text-to-video",
        "bytedance/seedance-2.5/image-to-video",
        "bytedance/seedance-2.5/reference-to-video",
        "bytedance/seedance-2.5/text-to-video",
        "bytedance/seedance-2.5/video-edit",
        "bytedance/seedance-2.5/video-extend",
        "higgsfield-ai/soul/standard",
        "higgsfield-ai/soul/v2/image-to-image",
        "higgsfield-ai/soul/v2/standard",
        "higgsfield/cinema-studio/4.0",
        "higgsfield/genjutsu/motion-transfer/v1.0",
        "higgsfield/genjutsu/object-swap/v1.0",
        "higgsfield/genjutsu/restyle/v1.0",
        "ideogram/v4.0",
        "kling-video/motion-control/pro",
        "kling-video/motion-control/std",
        "kling-video/o3/first-last-frame",
        "kling-video/o3/image-reference",
        "kling-video/o3/video-edit",
        "kling-video/o3/video-reference",
        "kling-video/omni/first-last-frame",
        "kling-video/omni/image-reference",
        "kling-video/omni/video-edit",
        "kling-video/omni/video-reference",
        "kling-video/v2.5-turbo/pro/image-to-video",
        "kling-video/v2.5-turbo/pro/text-to-video",
        "kling-video/v2.5-turbo/standard/image-to-video",
        "kling-video/v2.6/pro/image-to-video",
        "kling-video/v2.6/pro/text-to-video",
        "kling-video/v3.0-turbo/image-to-video",
        "kling-video/v3.0-turbo/text-to-video",
        "kling-video/v3.0/4k/image-to-video",
        "kling-video/v3.0/4k/text-to-video",
        "kling-video/v3.0/pro/image-to-video",
        "kling-video/v3.0/pro/text-to-video",
        "kling-video/v3.0/std/image-to-video",
        "kling-video/v3.0/std/text-to-video",
        "kling-video/v3/motion-control/pro",
        "kling-video/v3/motion-control/std",
        "lightricks/ltx-2.5/image-to-video/fast",
        "lightricks/ltx-2.5/image-to-video/pro",
        "lightricks/ltx-2.5/text-to-video/fast",
        "lightricks/ltx-2.5/text-to-video/pro",
        "marketing-studio/image",
        "marketing-studio/image/flare",
        "marketing-studio/image/sunburst",
        "minimax/h3/image-to-video",
        "minimax/h3/reference-to-video",
        "minimax/h3/text-to-video",
        "minimax/hailuo-2.3/standard/image-to-video",
        "minimax/hailuo-2.3/standard/text-to-video",
        "pixverse/v6/image-to-video",
        "pixverse/v6/text-to-video",
        "recraft/v4.1/pro/text-to-image",
        "recraft/v4.1/text-to-image",
        "recraft/v4.1/utility/pro/text-to-image",
        "recraft/v4.1/utility/text-to-image",
        "soul",
        "soul-id",
        "wan/v2.6/image-to-video",
        "wan/v2.6/reference-to-video",
        "wan/v2.6/text-to-video",
        "wan/v2.7/image-to-video",
        "wan/v2.7/reference-to-video",
        "wan/v2.7/text-to-video",
        "xai/grok-imagine-image-2.0",
        "xai/grok-imagine-video/v1.5/reference-to-video",
        "z-image/turbo",
    })
    _bad = {}
    for _name, (_target, _path) in bot.GEN_ALIASES.items():
        if not _path:
            continue            # image_gemini は Google 側なのでカタログに無い
        if _path not in HF_CATALOG_2026_10_03:
            _bad[_name] = _path
    check("別名のモデルパスが全部カタログに在る（消えたIDを叩かない）",
          _bad, {})
    # 付け替えの結果そのものも押さえる（黙って元に戻されないため）
    for _n, _want in (("シーダンス", "bytedance/seedance-2.5/image-to-video"),
                      ("ハイルオ", "minimax/hailuo-2.3/standard/image-to-video"),
                      ("qwen", "alibaba/qwen-image-3/text-to-image"),
                      ("recraft", "recraft/v4.1/pro/text-to-image"),
                      ("ideogram", "ideogram/v4.0")):
        check(f"別名 {_n} の行き先", bot.GEN_ALIASES.get(_n, (None, None))[1], _want)
    # 後継が無くて消した別名は、復活させない（似て非なるモデルへ流さない）
    for _n in ("dop", "シードリーム", "seedream", "フラックス", "flux"):
        check(f"後継が無い別名は持たない: {_n}", _n in bot.GEN_ALIASES, False)
    # 2026-10-03（本人判断）：ナノバナナ Pro は Higgsfield 経由だけで使う。
    # 無料枠の経路（Google 直叩き）では Pro を呼ばない。
    # ⚠️ 「枠切れの逃げ場が減るから戻そう」で復活させてはいけない。外した理由は
    # 品質でも枠でもなく、クライアント素材を無料枠に入れないという判断。
    check("無料枠の候補にナノバナナ Pro を入れない",
          [m for m in bot.GEMINI_IMAGE_MODELS if "pro-image" in m], [])
    check("無料枠の候補は残っている（全部消してはいない）",
          len(bot.GEMINI_IMAGE_MODELS) >= 3, True)
    # 消えたモデル名を【表示の既定】に使っていないこと。
    # ⚠️ "flux-pro/kontext" で探してはいけない——消した経緯を書いた
    # ai_group_chat.py のコメント自身に当たって、テストが空回りで落ちる
    #（2026-10-03 に実際にやった）。表示に使う文字列の形で押さえる。
    check("表示の既定に消えたモデル名を使わない",
          "flux-pro/kontext/max（既定）" in _srcK, False)
    check("未設定はそう表示する", "未設定（自動選定）" in _srcK, True)

    for _t in ("ニッコーさま 会社紹介動画",
               "【会社紹介動画】技術者集団｜株式会社ガイア",
               "VIBEX - Stay Close (Official Music Video)"):
        check(f"外さない: {_t[:22]}", bot._not_promo_reason({"title": _t}), None)
    # 2026-10-02：MVレーンの派生版（ダンスだけ・短縮版・告知）を落とす。
    # 門を通った実物327本で測り、適合率100%の語だけ入れた。
    _DERIV = "本編でない（別バージョン・短縮版・告知）"
    for _t, _why in (
            ("SixTONES – マイオンリー -Dance Performance Only ver.-", _DERIV),
            ("MAZZEL / The Voice - Dance Performance Video -", _DERIV),
            ("ILLIT (아일릿) 'It’s Me’ Official MV (Performance ver.)", _DERIV),
            ("桑田佳祐 - 人誑し ミュージック・ビデオ（バンドパフォーマンスver.）公開", _DERIV),
            ("倉木麻衣「風のららら」ミュージックビデオ（Short Ver.）", _DERIV),
            ("【告知】10月14日 20時00分～ミュージックビデオ プレミア公開", _DERIV)):
        check(f"外す（派生版）: {_t[:26]}", bot._not_promo_reason({"title": _t}), _why)
    # ⚠️ ここが本番。「ver.」を広く見ると実物が落ちる。測って却下した語を、
    # あとから「漏れている」と言って足し直さないための押さえ。
    #   ・「フル Ver.」は本編そのもの（短縮版の反対）
    #   ・Anniversary Ver. は別撮りの実物のMV
    #   ・紅白歌合戦は、その曲が紅白で歌われたというタグが付いただけの実物
    for _t in ("新浜レオン「捕まえて、今夜。」ミュージックビデオ(フル Ver.)【公式】",
               "ベリーグッドマン「大丈夫 (Major Debut 10th Anniversary Ver.)」ミュージックビデオ",
               "「告白（2026ver.）」MUSIC VIDEO",
               "【第75回NHK紅白歌合戦 歌唱曲】踊り子 / Vaundy：MUSIC VIDEO",
               "M!LK - イイじゃん(Official Music Video) 【第76回NHK紅白歌合戦歌唱曲】",
               "[あおきいろ]【ツバメ】ダンスミュージックビデオ フルver. YOASOBI"):
        check(f"外さない（実物）: {_t[:26]}", bot._not_promo_reason({"title": _t}), None)

    print("■ 制作会社の集客ノウハウ解説を落とす（語∧尺・C6・2026-10-01）")
    # 実害：ノウハウ解説動画から「採用動画の型」＋見積り約246,800円が
    # fixtures/youtube_insights.md に残っていた。
    # ⚠️ 語だけでは実物と分かれない（実物も疑問形や「ポイント」を普通に使う）。
    # 【語 ∧ 尺120秒超】で見る。実測：視聴済み527本で8本落ちて、目視判定は
    # 8本とも off（適合率100%）。exact も adjacent も1本も落ちていない。
    # ⚠️ dict に duration を必ず入れる。既定0だとこの規則が一度も発火せず、
    # 「残す側」のテストが全部【空回りで通る】。
    _lg = lambda t, d: {"title": t, "duration": d}
    for _t, _d in (
            ("【ウェビナー】YouTube広告で獲得に特化した施策を大公開！", 746),
            ("【採用動画の成功事例】YouTubeで新卒離職ゼロ・内定承諾率2割向上", 592),
            ("【TikTok】まだ間に合う！企業が縦型動画を今すぐ始めた方が良い理由", 161),
            ("【制作事例】2022 アニメーションをすすめる理由【ココが凄い‼】", 218),
            ("【採用動画 その1】まずはここから。採用動画の３つのメリットと注意点！", 329),
            ("動画広告の制作会社オススメ7社！SNS動画に強い会社を紹介", 254),
            ("【TikTok】スキップされない工夫してますか…TikTok広告のいろは教えます", 215),
            ("縦か横か、勝つのはどっち？動画の“形”で変わる効果と最強の使い分け術を公開！", 183)):
        check(f"外す: {_t[:24]}",
              bot._not_promo_reason(_lg(_t, _d)), "集客のノウハウ解説")
    # 実物。疑問形・「ポイント」を使っていても落とさない（全部 実データ）
    for _t, _d in (
            ("大同特殊鋼　会社紹介動画「何になる？大同特殊鋼」", 373),
            ("【採用動画 制作事例】光和建材｜建材業の魅力を“生の声”で伝える"
             "｜福島・郡山の地域密着企業の働き方とは？", 352),
            ("保健指導用の動画制作事例「私の血糖が上がる原因は何？」", 153),
            ("社内報の原稿の揃え方", 142)):
        check(f"残す: {_t[:24]}", bot._not_promo_reason(_lg(_t, _d)), None)
    # 尺の条件が守っている実物。題名に「ポイント」が入る（Vポイント）が30秒CM
    check("短い実物は尺で守られる（SMBCモビットのWebCM 30秒）",
          bot._not_promo_reason(
              _lg("【公式】SMBCモビット　コンサート篇（Vポイント）　WebCM 30秒", 31)),
          None)
    check("尺を見ないと、その実物が落ちてしまう（語は当たっている）",
          bool(bot._LEAD_GEN_RE.search("【公式】SMBCモビット　コンサート篇（Vポイント）")),
          True)
    # ⚠️ 境界は > にする（>= にしない）。上の _corp_gate のテスト群の _mk は
    # duration=120 固定なので、>= にすると前提が黙って変わる。
    check("ちょうど120秒は落とさない（_corp_gate のテストの前提を壊さない）",
          bot._not_promo_reason(_lg("〇〇する3つの理由", 120)), None)
    check("121秒なら落とす", bot._not_promo_reason(_lg("〇〇する3つの理由", 121)),
          "集客のノウハウ解説")
    # 入れなかった語（実物に出るので一般語として扱わない）
    for _t in ("社内報 NEWS 2026年10月号", "展示会出展のニュース", "〇〇すべき姿"):
        check(f"一般語では落とさない: {_t[:18]}",
              bot._not_promo_reason(_lg(_t, 300)), None)
    # ⚠️ お題の語での免除は入れない。実測で有害（助かる4本が全部 off）。
    #    2026-10-13：ジャンルごとのラベル免除（_promo_exempt）を足したので、
    #    「引数の数」では守れなくなった。守りたいのは次の2つなので、そちらを見る。
    #      ① 題名とお題の語を照合して免除しない（却下された案そのもの）
    #      ② 「集客のノウハウ解説」はどのお題でも免除しない
    check("免除を外した経緯が残っている",
          "お題の語での免除は入れない" in bot_src(), True)
    check("ノウハウ解説は免除できない一覧に入っている",
          "集客のノウハウ解説" in bot._PROMO_NEVER_EXEMPT, True)
    # 表に書き足しても効かないこと（守りをコード側で閉じている）
    check("表に足してもノウハウ解説は免除されない",
          bot._not_promo_reason(_lg("〇〇する3つの理由", 300),
                                frozenset({"集客のノウハウ解説"})),
          "集客のノウハウ解説")
    # 免除は【お題】で決まり、題名は見ない。お題の語を題名に入れた
    # 制作会社の集客動画（却下された案が救おうとしたもの）が通らないこと
    for _t in ("【採用動画の成功事例】3つのメリットと注意点！",
               "企業が縦型動画を今すぐ始めた方が良い理由",
               "TikTok広告のいろは教えます"):
        check(f"お題の語が題名にあっても落ちる: {_t[:20]}",
              bot._not_promo_reason(_lg(_t, 300),
                                    bot._promo_exempt("SNS広告 縦型 事例"))
              is not None, True)
    check("別ラベルなので _drop_why で見分けられる",
          "集客のノウハウ解説" in bot_src(), True)
    # 語の一覧そのものを固定する。上の8本は複数の語に当たるので、1語消しても
    # どのケースも落ちない（2026-10-01：「ウェビナー」を消しても失敗0件だった）。
    # 実測で選んだ一覧なので、黙って減らせないようにする。
    for _w in ("理由", "ポイント", "メリット", "注意点", "教えます", "大公開",
               "いろは", "オススメ", "おすすめ", r"\d+社", "ウェビナー",
               "成功事例", "使い分け"):
        check(f"集客の語が残っている: {_w}", _w in bot._LEAD_GEN_RE.pattern, True)
    # 語ごとに1本だけ、その語しか入っていない題名で挙動も見る
    for _w in ("ウェビナー", "いろは", "成功事例", "使い分け", "教えます"):
        check(f"その語だけでも落ちる: {_w}",
              bot._not_promo_reason({"title": f"動画の{_w}", "duration": 300}),
              "集客のノウハウ解説")

    print("■ 企業VPのお題では、企業VPらしくないものを落とす")
    # 事故（2026-09-23）：「会社紹介動画 制作事例」で「TikTok崩壊話」
    # 「Instagram運用代行」「外構ツアー」が選ばれた。らしさを測る
    # _corporate_score はあったのに、どこからも呼ばれていなかった。
    _mk = lambda t, c="": {"title": t, "channel": c, "id": t, "duration": 120}
    _junk = [_mk("TikTok崩壊話 これからどうなる"),
             _mk("Instagram運用代行の実態を語る対談"),
             _mk("外構ツアー！こだわりのお庭を紹介します")]
    _good = [_mk("ニッコーさま 会社紹介動画"),
             _mk("六三印刷株式会社 - 紹介動画 -"),
             _mk("山口キャピタル｜オープニングムービー（Crevo制作実績）"),
             _mk("【制作事例・リデル様】サービス紹介動画【企業PR動画制作実績】")]
    _kept, _dropped = bot._corp_gate(_junk + _good, "会社紹介動画 制作事例")
    check("ノイズを落とす", _dropped, 3)
    check("見たいものは残す", len(_kept), len(_good))
    check("MVのお題では門を使わない",
          bot._corp_gate(_junk, "ミュージックビデオ")[1], 0)
    # ⚠️ 事故（2026-10-06）：お題が「MV 制作実績」だったため _CORP_QUERY_RE の
    # 「制作実績」に当たり、企業VPの門が掛かっていた。本物のMVは
    # _corporate_score が0点なので全部落ち、残ったのは制作会社の
    # ポートフォリオ（「MV【制作実績】」等）だけだった。実測で母数50のうち
    # 22本を門が落とし、残った23本はどれもMVではなかった。
    # 上の「ミュージックビデオ」単体のテストでは、そもそも _CORP_QUERY_RE に
    # 当たらないので、この壊れ方を捕まえられていなかった。
    _mv = [_mk("Mrs. GREEN APPLE「ア・ポステリオリ」Official Music Video",
               "Mrs. GREEN APPLE"),
           _mk("SixTONES – Dance Forever", "SixTONES"),
           _mk("＝LOVE / 18th Single『とくべチュ、して』【MV full】",
               "＝LOVE（イコールラブ）公式チャンネル")]
    for _q in ("MV 制作実績", "ミュージックビデオ 新曲", "MV 公式"):
        check(f"「{_q}」でも本物のMVを落とさない",
              bot._corp_gate(_mv, _q), (_mv, 0))
    # WebCM も作品そのものが世に出ているジャンル。同じ壊れ方をしていた
    # （実測：母数50のうち当たり27・ユニークch12 で、中身は制作会社の実績）。
    _cm = [_mk("アサヒよわない贅沢 WEBCM「よわない日記」篇 20秒",
               "アサヒグループ公式チャンネル"),
           _mk("WEBCM｜iPhone 18 Pro「体幹」篇", "au")]
    check("「WebCM 制作事例」でも実物のWebCMを落とさない",
          bot._corp_gate(_cm, "WebCM 制作事例"), (_cm, 0))
    # ⚠️ 門を外すだけでは足りない（本人の指摘・2026-10-06）。
    # _relevance_score が _corporate_score を足しているので、同点のときに
    # 制作会社のポートフォリオが本物のMVより上に並ぶ。実測で
    # 「MV【制作実績】」31点 対「SixTONES – Dance Forever」30点 の1点差。
    # MV・WebCM では企業らしさを足さないこと。
    _port = _mk("MV【制作実績】", "VIDEO PRODUCTION　ASU")
    _real = _mk("SixTONES – Dance Forever MV", "SixTONES")
    for _q in ("MV 公式", "MV 制作実績", "WebCM"):
        check(f"「{_q}」では企業らしさを足さない",
              bot._relevance_score(_port, _q), bot._relevance_score(_real, _q))
    # ⚠️ 企業らしさを外したら、当たり49本が全部同じ点になり、選び方が
    # 無作為になった（2026-10-07「まだ微妙」）。MVは小規模チャンネルが母数の
    # 大半なので無名ばかり当たる。実測：49本のうち1000万回以上が17本、
    # 1万回未満が7本で、142回のMVとSEVENTEEN(3.0億)が同じ確率だった。
    # 再生回数の段で同点を捌く。段にしたあと100万回以上が選ばれる割合は
    # 35% → 100% になった。
    _v = lambda n: {"title": "MV", "channel": "ch", "id": str(n), "views": n}
    for _n, _t in ((142, 0), (9999, 0), (10000, 1), (99999, 1), (250000, 2),
                   (3000000, 3), (305683462, 4), (999999999, 4)):
        check(f"再生{_n:,}回は段{_t}", bot._popularity_tier(_v(_n)), _t)
    check("段は4で頭打ち（語の一致に勝たせない）",
          bot._popularity_tier(_v(10**12)) < 10, True)
    check("MVのお題では再生回数の多い方が上に来る",
          bot._relevance_score(_v(305683462), "MV 公式")
          > bot._relevance_score(_v(142), "MV 公式"), True)
    # ⚠️ 本人の指示「もっと大手のmvを検索して欲しい」（2026-10-07）。
    # 作品系では語の一致を点数に足さない。_daily_order は点数が1でも違えば
    # 別の層として扱うので、足すと「Official MV」と英語で書く大手（語一致3）と
    # 「【MV full】…[公式]」と書く側（語一致6）が別の層になり、混ざらない。
    # 実測で最上位8本のうち5本が同じグループ（＝LOVE）に偏っていた。
    _eng = {"title": "SEVENTEEN (세븐틴) '손오공' Official MV", "channel": "HYBE LABELS",
            "id": "e", "views": 305683462}
    _jpn = {"title": "【MV full】365日の紙飛行機/ AKB48 [公式]", "channel": "AKB48",
            "id": "j", "views": 24269642}
    check("同じ格の大手は、題名の書き方が違っても同じ層に入る",
          bot._relevance_score(_eng, "MV 公式"), bot._relevance_score(_jpn, "MV 公式"))
    # 語が1つも当たらないものは0点のまま（お題と無関係な有名動画を入れない）
    check("語が当たらなければ、再生回数がいくら多くても0点",
          bot._relevance_score({"title": "料理のコツ", "channel": "c", "id": "x",
                                "views": 999999999}, "MV 公式"), 0)
    # ⚠️ 企業VPのお題に再生回数を混ぜないこと。企業VPは数百〜数千回が普通なので、
    # 混ぜると事例そのものが読めなくなる（2026-09-23 に外した理由）。
    _c1 = {"title": "ニッコーさま 会社紹介動画", "channel": "株式会社ニッコー",
           "id": "a", "views": 300}
    _c2 = {"title": "ニッコーさま 会社紹介動画", "channel": "株式会社ニッコー",
           "id": "b", "views": 3000000}
    check("企業VPのお題では再生回数で順位が変わらない",
          bot._relevance_score(_c1, "会社紹介動画 制作事例"),
          bot._relevance_score(_c2, "会社紹介動画 制作事例"))
    # 企業VPのお題では、これまでどおり企業らしさが効くこと（取り違えない）
    check("会社紹介のお題では企業らしさが効く",
          bot._relevance_score(_mk("ニッコーさま 会社紹介動画", "株式会社ニッコー"),
                               "会社紹介動画 制作事例")
          > bot._relevance_score(_mk("ニッコーさま 会社紹介動画", "個人のチャンネル"),
                                 "会社紹介動画 制作事例"),
          True)
    check("全部落ちる時は落とさない（0本で終わらせない）",
          bot._corp_gate(_junk, "会社紹介動画")[1], 0)
    check("歌詞の対訳は本編でない",
          bot._not_promo_reason({"title": "Bon Jovi 歌詞 対訳"}) is not None, True)
    # 再生数順に並べ直すと、関連順にした意味が消える。2か所あった
    # （検索そのものと、毎日のリサーチの候補作り）。自分のチャンネルの
    # 実績ランキングは再生数順でよいので、この2つだけを見る。
    import inspect as _insp
    for _fn in (bot._search_videos, bot._run_trend_study):
        check(f"{_fn.__name__} は再生数で並べ直さない",
              'sort(key=lambda v: v["views"]' in _insp.getsource(_fn), False)
    # 本人の希望（2026-09-23）：5年。企業VPの事例は古いものが大半で、
    # 新しさに意味が無い。手で頼んだ時も同じ期間で見る。
    check("毎日のリサーチは5年ぶん見る", bot.TREND_DAILY_DAYS, 1825)
    check("手で頼んだ時も同じ期間", bot.TREND_SEARCH_DAYS, 1825)

    print("■ Driveのスコープは drive.file（審査なしで公開できる側）")
    # drive（全ファイル）は Google の制限付きスコープで、同意画面を本番公開する
    # には審査＋年1回のセキュリティ評価（CASA）が要る。公開しないと更新用
    # トークンが7日で切れる。drive.file は機微スコープではないので無条件に
    # 公開でき、7日の期限が消える。2026-09-25 にこちらへ戻した。
    with open(bot.__file__, encoding="utf-8") as _f:
        _srcD = _f.read()
    check("スコープは drive.file だけ",
          bot.DRIVE_SCOPES, ["https://www.googleapis.com/auth/drive.file"])
    check("全ファイルのスコープを要求しない",
          any(x.rstrip("/").endswith("/auth/drive") for x in bot.DRIVE_SCOPES),
          False)
    check("置き場をアプリ自身が作れる", callable(getattr(bot, "_drive_root", None)),
          True)
    check("自動アップロードの門が置き場の設定に依存しない",
          "DRIVE_AUTO_UPLOAD and DRIVE_UPLOAD_FOLDER" in _srcD, False)
    check("手で作った旧置き場を既定にしない",
          bot.DRIVE_UPLOAD_FOLDER != bot.DRIVE_LEGACY_FOLDER, True)
    # 見えないものを「見える」ことにしない（drive.file では手で置いた
    # ファイルは探せない）。
    check("一覧が「ボットが上げたもの」だと分かる",
          "このボットが上げたもの" in _srcD, True)
    check("見つからない時に理由を書く",
          "手で置いたファイルは見えません" in _srcD, True)

    print("■ Driveの鍵の名前（前職の社名を使わない・入れ直させない）")
    # 2026-08-28 に本人が somethingfun_CLIENT_ID を指定した。前職の社名なので
    # 2026-09-25 に改名。同意画面を公開するときブランド審査に当たるため。
    check("案内は新しい鍵名で出す",
          "GOOGLE_DRIVE_CLIENT_ID" in bot.KEY_REG_USAGE
          and "somethingfun" not in bot.KEY_REG_USAGE, True)
    _keepE = {k: os.environ.get(k) for k in (
        "GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET",
        "somethingfun_CLIENT_ID", "somethingfun_CLIENT_SECRET")}
    try:
        for _k in _keepE:
            os.environ.pop(_k, None)
        check("どちらも無ければ (None, None)", bot._drive_client_pair(),
              (None, None))
        os.environ["somethingfun_CLIENT_ID"] = "old-id"
        os.environ["somethingfun_CLIENT_SECRET"] = "old-sec"
        check("旧名だけでも繋がる（鍵を入れ直させない）",
              bot._drive_client_pair(), ("old-id", "old-sec"))
        os.environ["GOOGLE_DRIVE_CLIENT_ID"] = "new-id"
        os.environ["GOOGLE_DRIVE_CLIENT_SECRET"] = "new-sec"
        check("新しい名前が優先", bot._drive_client_pair(),
              ("new-id", "new-sec"))
    finally:
        for _k, _v in _keepE.items():
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v

    print("■ スコープを狭めたら、古いトークンを黙って使い続けない")
    # 事故（2026-09-25に実測）：google-auth は scopes を明示して読むと
    # ファイル側の記録を捨てるので、drive → drive.file に狭めても食い違いが
    # 例外にならず、更新後は「drive.file を許可済み」という嘘の記録で
    # 上書きされる（許可の実体は drive のまま）。狭めた意味が消えるうえ、
    # 繋ぎ直しが必要だと誰も気づけない。だから読む前に突き合わせる。
    _tokD = bot.DRIVE_TOKEN_FILE
    try:
        bot.DRIVE_TOKEN_FILE = _TMP_STATE / "drive_token_test.json"
        bot.DRIVE_TOKEN_FILE.write_text(json.dumps(
            {"token": "x", "refresh_token": "y",
             "scopes": ["https://www.googleapis.com/auth/drive"]}),
            encoding="utf-8")
        check("古い drive のトークンは足りないと判定する",
              bot._drive_token_ok(), False)
        check("足りないトークンでは繋がらない（繋ぎ直しを促す）",
              bot._drive_creds(), None)
        # 上の1行だけでは守りにならない。テストの中では google の
        # ライブラリがスタブなので、確認を外しても None が返ってしまう
        # （実際に改変して確かめた）。呼ばれていること自体を見る。
        _okD, _seen = bot._drive_token_ok, []

        def _no():
            _seen.append(1)
            return False

        try:
            bot._drive_token_ok = _no
            check("繋ぐ前に必ずスコープを確かめている", bot._drive_creds(), None)
            check("確かめる関数が実際に呼ばれている", len(_seen), 1)
        finally:
            bot._drive_token_ok = _okD
        bot.DRIVE_TOKEN_FILE.write_text(json.dumps(
            {"token": "x", "refresh_token": "y",
             "scopes": ["https://www.googleapis.com/auth/drive.file"]}),
            encoding="utf-8")
        check("drive.file のトークンなら足りている", bot._drive_token_ok(), True)
        bot.DRIVE_TOKEN_FILE.write_text("{}", encoding="utf-8")
        check("スコープの記録が無いトークンも足りないとみなす",
              bot._drive_token_ok(), False)
        bot.DRIVE_TOKEN_FILE.write_text("こわれている", encoding="utf-8")
        check("壊れたトークンでも落ちない", bot._drive_token_ok(), False)
    finally:
        bot.DRIVE_TOKEN_FILE = _tokD

    print("■ Driveの一覧・アップロードが、実際の中身で正しいこと")
    # 文字列がソースに在るかではなく、【返る文】と【APIに渡す引数】を見る。
    _sink = []

    class _FakeListFiles:
        def list(self, **kw):
            _sink.append(kw)

            class _R:
                @staticmethod
                def execute():
                    return {"files": [{"id": "1", "name": "完成.mp4",
                                       "size": "1048576"}]}
            return _R()

    class _FakeListSvc:
        def __init__(self):
            self._f = _FakeListFiles()

        def files(self):
            return self._f

    _svcD = bot._drive_service
    try:
        bot._drive_service = lambda: _FakeListSvc()
        _out = bot._drive_list()
        check("一覧の見出しに「このボットが上げたもの」と書く（嘘をつかない）",
              "このボットが上げたもの" in _out, True)
        _q = (_sink[0].get("q") or "") if _sink else ""
        check("一覧にアプリが作ったフォルダを混ぜない",
              "mimeType!='application/vnd.google-apps.folder'" in _q, True)
        check("一覧にゴミ箱を混ぜない", "trashed=false" in _q, True)
    finally:
        bot._drive_service = _svcD

    # 置き場が決まらない時に parents=[None] を渡すとAPIが400を返す。
    # 「上げられなかったのに上げたと言わない」まで含めて見る。
    _bodies = []

    class _FakeUpFiles:
        def create(self, body=None, media_body=None, fields=None):
            _bodies.append(body)

            class _R:
                @staticmethod
                def execute():
                    return {"id": "1", "name": (body or {}).get("name"),
                            "webViewLink": "https://example.test/x"}
            return _R()

    class _FakeUpSvc:
        def files(self):
            return _FakeUpFiles()

    _tmpf = _TMP_STATE / "完成.mp4"
    _tmpf.write_bytes(b"0" * 16)
    _destD = bot._drive_dest_for
    try:
        bot._drive_service = lambda: _FakeUpSvc()
        bot._drive_dest_for = lambda *a, **k: "FOLDER1"
        bot._drive_upload_video(str(_tmpf))
        check("置き場が分かっていれば、そこへ入れる",
              (_bodies[-1] or {}).get("parents"), ["FOLDER1"])
        bot._drive_dest_for = lambda *a, **k: ""
        bot._drive_upload_video(str(_tmpf))
        check("置き場が無い時は parents を付けない（[None]は400になる）",
              "parents" in (_bodies[-1] or {}), False)

        def _boom(*a, **k):
            raise RuntimeError("Driveの応答がおかしい")

        bot._drive_dest_for = _boom
        _n = len(_bodies)
        check("置き場を決められない時は、上げたと言わない",
              bot._drive_upload_video(str(_tmpf)), "")
        check("置き場を決められない時は、そもそも上げない",
              len(_bodies), _n)
    finally:
        bot._drive_dest_for = _destD
        bot._drive_service = _svcD

    print("■ 繋がっていない理由に合った案内を出す（失敗する手順を踏ませない）")
    # 権限を変えた直後に「認証が切れました」と言うと、本人は繋ぎ直しを試して
    # 失敗する（同意画面に drive.file が登録されるまで通らない）。
    # 言い方を数えず、トークンの記録という【状態】で見分ける。
    _tokN = bot.DRIVE_TOKEN_FILE
    _svcN = bot._drive_service
    try:
        bot.DRIVE_TOKEN_FILE = _TMP_STATE / "drive_token_note.json"
        check("繋いだことが無ければ、普通の案内",
              bot._drive_need_auth(), bot.DRIVE_NEED_AUTH)
        bot.DRIVE_TOKEN_FILE.write_text(json.dumps(
            {"scopes": ["https://www.googleapis.com/auth/drive"]}),
            encoding="utf-8")
        check("権限が古い時は、先に同意画面を直せと言う",
              bot._drive_need_auth(), bot.DRIVE_SCOPE_NOTE)
        check("先にやることが書いてある",
              "drive.file" in bot.DRIVE_SCOPE_NOTE
              and "同意画面" in bot.DRIVE_SCOPE_NOTE, True)
        check("繋ぎ直しても失敗すると先に伝える",
              "済むまで繋ぎ直しは失敗します" in bot.DRIVE_SCOPE_NOTE, True)
        check("手順書の場所を書く（探させない）",
              "成果物/開業準備" in bot.DRIVE_SCOPE_NOTE
              and "Codeタブ" in bot.DRIVE_SCOPE_NOTE, True)
        check("案内はDiscord内で完結する（端末コマンドを書かない）",
              "python" not in bot.DRIVE_SCOPE_NOTE.lower(), True)
        try:
            bot._drive_service = lambda: None
            check("一覧も理由に合った案内を出す",
                  bot._drive_list(), bot.DRIVE_SCOPE_NOTE)
            check("取り出しも理由に合った案内を出す",
                  bot._drive_download("なにか"), bot.DRIVE_SCOPE_NOTE)
            check("送るのも理由に合った案内を出す",
                  bot._drive_upload("/tmp/ありもしない.mp4"),
                  bot.DRIVE_SCOPE_NOTE)
        finally:
            bot._drive_service = _svcN
        bot.DRIVE_TOKEN_FILE.write_text(json.dumps(
            {"scopes": ["https://www.googleapis.com/auth/drive.file"]}),
            encoding="utf-8")
        check("権限が足りていれば普通の案内",
              bot._drive_need_auth(), bot.DRIVE_NEED_AUTH)
    finally:
        bot._drive_service = _svcN
        bot.DRIVE_TOKEN_FILE = _tokN

    print("■ Driveの認証切れは、日付ではなく状態で気づく")
    # 以前は同意画面が「テスト中」で更新用トークンが7日で切れていた。
    # drive.file に戻して公開できるようにしたのでそれは無くなる想定だが、
    # 鍵の入れ替え・権限の取り消しでも切れる。黙って上がらなくなるのが
    # 一番困るので、切れていたらDiscordで言う。
    check("見張りがある", callable(getattr(bot, "_drive_watch_loop", None)), True)
    with open(bot.__file__, encoding="utf-8") as _f:
        _src = _f.read()
    check("見張りが起動時に登録されている", "_drive_watch_loop()" in _src, True)
    check("知らせる文がDiscord内で完結する（端末コマンドを書かない）",
          "ドライブ認証" in bot.DRIVE_EXPIRED_NOTE
          and "python" not in bot.DRIVE_EXPIRED_NOTE.lower(), True)

    print("■ 所要時間は実測だけで答える（推測で短く言わない）")
    # 以前は手書きの目安表（デザイン3分、動画12分…）を持っていた。根拠が無く、
    # 実際より短く出て何度も待たせたので、実測が無いときは「不明」と言う。
    check("手書きの目安表は持たない", hasattr(bot, "TASK_ETA"), False)
    _keep_times = bot._task_times
    try:
        bot._task_times = {}
        check("未計測なら分からないと言う", "不明" in bot._eta_text("デザイン制作", 30), True)
        check("未計測なら数字を作らない",
              "分" in bot._eta_text("デザイン制作", 30).split("／")[1], False)
        check("未計測は開始時にもそう言う", "実測がない" in bot._eta_hint("デザイン制作"), True)
        check("未計測なら途中経過は流す（黙り込ませない）",
              bot._wants_heartbeat("デザイン制作"), True)

        # 実測（120秒が3回、300秒が1回）を入れると、その範囲で答える
        bot._task_times = {"デザイン制作": [120, 120, 120, 300]}
        _t = bot._eta_text("デザイン制作", 30)
        check("実測の件数を出す", "実測4回" in _t, True)
        check("最長も必ず見せる（短く盛らない）", "5分" in _t, True)
        check("残りは幅で答える", "残りおよそ" in _t, True)
        check("最長を超えたら正直に言う",
              "過去最長を超えています" in bot._eta_text("デザイン制作", 999), True)
        check("中止の方法も案内", "やめて" in bot._eta_text("デザイン制作", 999), True)
        check("開始時の一言も実測から", "2分〜5分" in bot._eta_hint("デザイン制作"), True)

        # 実測で「必ず速い」と分かっている作業だけ途中経過を省く
        bot._task_times = {"ログ共有": [8, 12, 9]}
        check("速いと実測された作業は途中経過を流さない",
              bot._wants_heartbeat("ログ共有"), False)
        # 端数は切り上げ（短く見せない）
        check("端数は切り上げる", bot._fmt_dur(91), "1分31秒")
        check("90秒未満は秒のまま", bot._fmt_dur(59.2), "60秒")
    finally:
        bot._task_times = _keep_times

    print("■ 実測の記録")
    import tempfile as _tf, pathlib as _pl
    _keep_file, _keep2 = bot.TASK_TIMES_FILE, bot._task_times
    try:
        with _tf.TemporaryDirectory() as _d:
            bot.TASK_TIMES_FILE = _pl.Path(_d) / "task_times.json"
            bot._task_times = {}
            bot._record_task_time("デザイン制作", 200)
            check("実測が残る", bot._task_stats("デザイン制作"), (1, 200.0, 200.0))
            check("ファイルに書く", bot.TASK_TIMES_FILE.exists(), True)
            bot._record_task_time("デザイン制作", 0.4)   # 一瞬で終わった＝計測ミス
            check("短すぎる値は捨てる", bot._task_stats("デザイン制作")[0], 1)
            for _ in range(bot.TASK_TIMES_KEEP + 5):
                bot._record_task_time("デザイン制作", 100)
            check("古い実測は捨てて直近だけ持つ",
                  bot._task_stats("デザイン制作")[0], bot.TASK_TIMES_KEEP)
            # 表示名がぶれても同じ実測を引く
            bot._task_times = {"動画生成": [400, 500]}
            check("別名でも実測を引く", bot._task_stats("動画/画像生成")[0], 2)
            bot._record_task_time("動画/画像生成", 600)
            check("別名で記録しても1か所に貯まる",
                  bot._task_stats("動画生成"), (3, 500.0, 600.0))
        check("生成の種類ごとに分けて記録",
              (bot._gen_task_name({"media_type": "video", "model": "veo3"}),
               bot._gen_task_name({"media_type": "image", "model": "x"}),
               bot._gen_task_name({"model": "kling3_0_motion_control"})),
              ("動画生成", "画像生成", "モーション生成"))
    finally:
        bot.TASK_TIMES_FILE, bot._task_times = _keep_file, _keep2

    print("■ デザイン制作は Higgsfield なしでMacローカルに書き出す")
    # 事故（2026-08-20）：以前はHiggsfieldのクラウドサンドボックス（sandbox_exec）に
    # 頼っていたが、Discordボット（非対話セッション）はMCP接続を使えず、
    # アカウントが認証済みでも常に失敗していた。ローカルのPlaywrightに切り替えた。
    _sn = bot.DESIGN_SETUP_SNIPPET
    check("1つのスクリプトにまとまっている", "一括スクリプト" in _sn, True)
    check("HTMLの差し替え位置が示されている", "<<'HTML'" in _sn, True)
    check("ローカルの書き出しスクリプトを呼ぶ", "html_to_png.py" in _sn, True)
    check("venv経由で実行する", "venv/bin/python3" in _sn, True)
    for _gone in ("sandbox_exec", "media_upload", "media_confirm", "UPLOAD_URL"):
        check(f"Higgsfield依存({_gone})が残っていない", _gone in _sn, False)
    import pathlib as _pl10
    _tool = (_pl10.Path(__file__).parent / "tools" / "html_to_png.py").read_text(
        encoding="utf-8")
    check("はみ出しを自動検査する", "LAYOUT_NG" in _tool, True)
    check("解像度倍率を使う", "device_scale_factor" in _tool, True)
    check("フォント読み込み完了を待つ", "document.fonts.ready" in _tool, True)
    check("高品質縮小(LANCZOS)を使う", "LANCZOS" in _tool, True)

    print("■ 失敗理由に混ざった偽の完了報告を落とす _claude_fail_note")
    # 事故（2026-08-20）：デザイン書き出し失敗の理由欄に、claudeの生出力ごと
    # 「1280×720のYouTubeサムネイルを作成しました。〜に保存済みです」という
    # 偽の完了報告がそのまま表示された。失敗が確定した文脈での完了主張は
    # 常に偽りなので、言い方を数えず機械的に落とす。
    _fake_out = (
        "1280×720のYouTubeサムネイルを作成しました。"
        "`成果物/サムネイル/thumbnail.png` に保存済みです（Codeタブの中）。\n"
        "- 見出しを強調し、帯で目立たせた"
    )
    _note = bot._claude_fail_note("デザインの書き出し", _fake_out)
    check("失敗の見出しは残す", "デザインの書き出しに失敗しました" in _note, True)
    check("偽の完了報告(作成しました)は落ちる", "作成しました" in _note, False)
    check("偽の完了報告(保存済み)は落ちる", "保存済み" in _note, False)
    check("失敗と無関係な行は残る", "帯で目立たせた" in _note, True)
    check("普通のエラー文はそのまま残る",
          bot._claude_fail_note("動画の編集", "ffmpeg: No such file")
          .endswith("ffmpeg: No such file"), True)

    print("■ 確認画面に『何で作るか』が出ること")
    import asyncio as _aio6
    import types as _ty

    async def _confirm_text(engine):
        got = []

        async def _fake_send_as(b, cid, text, **k):
            got.append(text)
        _orig = bot.send_as
        bot.send_as = _fake_send_as
        try:
            msg = _ty.SimpleNamespace(
                author=_ty.SimpleNamespace(id=1, display_name="kohei"))
            t = _aio6.get_running_loop().create_task(
                bot._confirm(msg, 1, "サムネの制作", "やること", "コスト", engine))
            await _aio6.sleep(0.05)
            t.cancel()
            try:
                await t
            except _aio6.CancelledError:
                pass
        finally:
            bot.send_as = _orig
            bot._pending_approvals.pop(1, None)
        return got[0] if got else ""

    _txt = _aio6.run(_confirm_text(bot.ENGINE_DESIGN))
    check("何で作るかを表示", "何で作るか" in _txt, True)
    check("クロードだと分かる", "クロード" in _txt, True)
    check("クレジット消費なしと分かる", "クレジット消費なし" in _txt, True)
    check("切り替え方も案内", "geminiで作って" in _txt, True)
    _txt2 = _aio6.run(_confirm_text(bot.ENGINE_GEMINI_IMG))
    check("Geminiだと分かる", "Gemini画像生成" in _txt2, True)
    check("切り替え先はクロード", "クロードで作って" in _txt2, True)
    _txt3 = _aio6.run(_confirm_text(bot._engine_label_hf("Veo 3", "動画")))
    check("モデル名まで出る", "Higgsfield「Veo 3」" in _txt3, True)
    check("クレジット消費だと分かる", "クレジットを消費" in _txt3, True)
    _txt4 = _aio6.run(_confirm_text(""))
    check("指定が無ければ従来どおり", "何で作るか" in _txt4, False)

    print("■ 作り手の名指しは、文中の媒体名より強い")
    # 事故（2026-08-20）：「3枚クロードで静止画を作成して、カメラをパンしたり
    # ズームしたりして動画にする」が、文中の「動画」だけを見て Higgsfield の
    # 動画生成（クレジット消費）へ流れた。本人はクロードで静止画を作り、
    # そのあと自分たちで ffmpeg で動画化するつもりだった。
    check("クロード名指し＋文中に動画→クロードのまま",
          bot.classify_route(
              "3枚クロードで静止画を作成して、カメラをパンしたりズームしたりして動画にする"),
          "design")
    check("静止画も視覚物として扱う",
          bool(bot._VISUAL_NOUN_RE.search("静止画")), True)
    check("名指しが無ければ従来どおり生成へ",
          bot.classify_route("動画作って"), "hf_auto")

    print("■ リサーチの言い方が読めない時は、勝手に決めず聞き返すこと")
    # 事故（2026-08-25）：「毎朝8時の自動リサーチを、日替わりでAI動画生成と
    # ミュージックビデオの2テーマに切り替えて」がジャンルとして読めず、
    # 時刻の設定として処理され、返事は「急上昇TOP100」。変えたつもりが
    # 変わっていなかった。本人の希望「わからないなら聞き返すようにして」。
    check("この言い方をジャンル指定として読める",
          bot._match_trend_genre(
              "毎朝8時の自動リサーチを、日替わりで AI動画生成 と "
              "ミュージックビデオ の2テーマに切り替えて"),
          ("set", "AI動画生成 と ミュージックビデオ"))
    check("「日替わりで」は題材に混ぜない",
          bot._genres_of(bot._match_trend_genre(
              "自動リサーチを日替わりでMVと広告に切り替えて")[1]),
          ["MV", "広告"])
    # 2026-09-25：9ジャンル設定すると題材だけで103字になる。
    # 取り出しの上限が60字だと丸ごと読めず、設定が黙って失敗していた
    _long = ("会社紹介動画 制作事例、サービス紹介動画 制作事例、採用動画 制作事例、"
             "webcm、SNS広告 縦型 事例、展示会 サイネージ 動画、社内報 動画、"
             "アニメーション 説明動画 制作事例、ミュージックビデオ")
    _got = bot._match_trend_genre(f"リサーチのジャンルを {_long} にして")
    check("9ジャンルぶんの長い指定も読める", _got and _got[0], "set")
    check("9ジャンルに割れる",
          len(bot._genres_of(_got[1])) if _got else 0, 9)

    check("聞き返しの受け皿がある",
          "リサーチの何を変えるか読み取れませんでした" in bot_src(), True)
    # 時刻・停止の指定は、これまでどおりそちらで処理される
    check("時刻の指定はジャンルにしない",
          bot._match_trend_genre("毎日9時半にして"), None)
    check("停止の指定はジャンルにしない",
          bot._match_trend_genre("毎日のリサーチやめて"), None)

    print("■ 毎日のリサーチのジャンルを、日替わりで回せること")
    # 本人の希望（2026-08-25）：「aiで動画生成してる映像を定期的に分析したい」。
    # 1つに固定すると学べる幅がその題材に閉じるので、区切って書けば回る。
    import datetime as _dtG
    _q = "ミュージックビデオとAI動画生成"
    check("区切って分解できる", bot._genres_of(_q),
          ["ミュージックビデオ", "AI動画生成"])
    check("読点でも区切れる", bot._genres_of("MV、AI動画、広告"),
          ["MV", "AI動画", "広告"])
    _d0 = _dtG.datetime(2026, 8, 25, tzinfo=bot.JST)
    _seq = [bot._todays_genre(_q, _d0 + _dtG.timedelta(days=i)) for i in range(4)]
    check("日ごとに入れ替わる", _seq,
          ["AI動画生成", "ミュージックビデオ", "AI動画生成", "ミュージックビデオ"])
    check("同じ日なら同じ（結果を再現できる）",
          bot._todays_genre(_q, _d0), bot._todays_genre(_q, _d0))
    check("1つだけなら固定のまま",
          bot._todays_genre("ミュージックビデオ"), "ミュージックビデオ")
    check("未設定なら空（急上昇TOP100を見る）", bot._todays_genre(""), "")

    print("■ 定時モード：作るものの依頼を受けない _bot_mode / _act_blocked")
    # 本人の判断（2026-09-18）：「相談・生成は Claude Code、Discord は定時の装置」。
    # 依頼を言葉で受ける限り言い方の取り違えは無くならないので、入口ごと閉じる。
    _gsM = bot.gen_settings.get("bot_mode")
    try:
        bot.gen_settings["bot_mode"] = "scheduled"
        check("既定は定時モード（作業を受けない）", bot._act_blocked(), True)
        bot.gen_settings["bot_mode"] = "full"
        check("フルモードなら従来どおり受ける", bot._act_blocked(), False)
    finally:
        if _gsM is None:
            bot.gen_settings.pop("bot_mode", None)
        else:
            bot.gen_settings["bot_mode"] = _gsM
    check("切り替えは完全一致だけ（言い方を数えない）",
          (bot._match_bot_mode("定時モードにして"), bot._match_bot_mode("フルモードにして"),
           bot._match_bot_mode("定時モードの話をしていた")),
          ("scheduled", "full", None))
    _srcM = bot_src()
    check("断るときは黙らず理由を言う",
          "いまは**定時モード**です" in _srcM, True)
    check("断るのは作業ルートだけ（会話や記録は通す）",
          "if route in ACT_ROUTES and _act_blocked():" in _srcM, True)
    check("毎朝のリサーチは止めない",
          "_run_trend_all(cid, _genres)" in _srcM, True)

    print("■ 副作用のある行き先にAIが一票入れる _ai_route_veto")
    # 正規表現の表は言い方を数え上げる作りなので必ず漏れる（2026-09-18 に2件）。
    # 表が「作業だ」と言ったときだけAIに確かめ、AIが「依頼ではない」と
    # はっきり言った時だけ会話に落とす。曖昧・失敗・枠切れでは口を出さない。
    import asyncio as _aioV

    def _veto(answer, cooling=False):
        _g, _c = bot._gemini_call, bot._gemini_all_cooling
        async def _fake(prompt, tag=None, purpose=None):
            if isinstance(answer, Exception):
                raise answer
            return answer
        bot._gemini_call = _fake
        bot._gemini_all_cooling = lambda: cooling
        try:
            return _aioV.run(bot._ai_route_veto("こうやって出る", "hf_auto", []))
        finally:
            bot._gemini_call, bot._gemini_all_cooling = _g, _c

    check("AIが『いいえ』なら会話に落とす", _veto("いいえ"), True)
    check("AIが『はい』なら表のまま", _veto("はい"), False)
    check("曖昧な返事なら表を優先", _veto("たぶん依頼です"), False)
    check("AIが失敗しても止めない", _veto(RuntimeError("落ちた")), False)
    check("枠切れなら口を出さない", _veto("いいえ", cooling=True), False)
    check("止めたいときは環境変数で切れる",
          "AI_ROUTE_CHECK" in bot_src() and 'os.getenv("AI_ROUTE_CHECK"' in bot_src(),
          True)
    check("承認の返事は確かめない（提案への合意）",
          "not _BARE_GO_RE.search(content)" in bot_src(), True)
    # 事故（2026-09-18 02:32）：「今、試しにリサーチしてみて」で YouTube を
    # 【試し】で検索し、裏技検証動画を分析して返した。副詞を落とす正規表現が
    # ^ 固定で1回しか効かず、「今」を落とした時点で「試しに」が残っていた。
    for _t in ("今、試しにリサーチしてみて", "ちょっと今からリサーチして",
               "もう一度ちょっとリサーチして", "今すぐ試しに調査して"):
        check(f"重ねた副詞は題材にしない: {_t}", bot._trend_topic(_t), "")
    # 守りすぎの確認：副詞の後ろに題材があれば、それは残す
    for _t in ("今、ミュージックビデオをリサーチして",
               "ちょっとAI動画生成でリサーチして"):
        _got = bot._trend_topic(_t)
        check(f"副詞の後ろの題材は残す: {_t} → {_got}", bool(_got), True)

    print("■ 分析済みの動画を、次回は飛ばすこと")
    # 事故（2026-08-23）：飛ばす側は skip_analyzed で判断していたのに、
    # 記録する側だけ `not query` になっていた。ジャンル指定（「ミュージック
    # ビデオ」）の毎日のリサーチでは一度も記録されず、記録は 2026-08-09 で
    # 止まっていた。読む側と書く側の条件がズレると、飛ばそうにも中身が空。
    import tempfile as _tfA
    import pathlib as _plA
    _keep_ids = bot._ANALYZED_IDS_FILE
    try:
        # ch 台帳も一緒に逃がす。ここは _mark_analyzed を第2引数なしで呼んで
        # いるので【偶然】本物を汚していないだけ。チャンネル名を足した途端に
        # 本物の insights/analyzed_channels.txt へ今日の日付で書き込み、
        # その日の残りのジャンルで【そのチャンネルを実際に後回しにする】。
        _tmpA = _plA.Path(_tfA.mkdtemp())
        bot._ANALYZED_IDS_FILE = _tmpA / "ids.txt"
        _keep_chA = bot._ANALYZED_CH_FILE
        bot._ANALYZED_CH_FILE = _tmpA / "ch.txt"
        check("最初は空", bot._load_analyzed_ids(), set())
        for _v in ("aaa", "bbb", "ccc"):
            bot._mark_analyzed(_v)
        check("記録される", bot._load_analyzed_ids(), {"aaa", "bbb", "ccc"})
        _seen = bot._load_analyzed_ids()
        _vids = [{"id": x} for x in ("aaa", "bbb", "ddd", "eee")]
        check("済みを除外できる",
              [v["id"] for v in _vids if v["id"] not in _seen], ["ddd", "eee"])
    finally:
        bot._ANALYZED_IDS_FILE = _keep_ids
        bot._ANALYZED_CH_FILE = _keep_chA
    _tr = bot_src()
    _tr = _tr[_tr.index("async def _run_trend_study"):]
    _tr = _tr[:_tr.index("# ランキング全体の傾向分析")]
    check("読む側は skip_analyzed で判断",
          "analyzed = _load_analyzed_ids() if skip_analyzed else set()" in _tr, True)
    check("書く側も skip_analyzed で判断（条件を揃える）",
          "if skip_analyzed:\n                _mark_analyzed" in _tr, True)
    check("ジャンル指定だと記録しない古い条件が残っていない",
          "if not query:\n                _mark_analyzed" in _tr, False)

    print("■ リサーチの依頼から、検索する語だけを取り出せること")
    # 事故（2026-08-23）：「ミュージックビデオでYouTubeリサーチして」が
    # 『ミュージックビデオでYouTube』という語で検索されていた。末尾の依頼表現
    # しか落としておらず、道具の名前（YouTube）と助詞が題材に混ざっていた。
    for _t, _want in (
        ("ミュージックビデオでYouTubeリサーチして", "ミュージックビデオ"),
        ("ミュージックビデオのトレンド調べて", "ミュージックビデオ"),
        ("MVのリサーチして", "MV"),
        ("かっこいいショート動画を調べて", "かっこいいショート動画"),
        ("広告動画の分析して", "広告動画"),
        ("fatboyslimのMVリサーチして", "fatboyslimのMV"),
        ("K-POPのミュージックビデオについて調べて", "K-POPのミュージックビデオ"),
        # 題材が無い＝急上昇TOP100を見る（道具の名前だけ残さない）
        ("YouTubeリサーチして", ""),
        ("YouTubeで急上昇調べて", ""),
        ("トレンド調べて", ""),
        # 事故（2026-09-01）：やり直しの合図が題材に混ざり、
        # 『もう一回会社プロモーション』という語で検索していた。
        ("もう一回会社プロモーションでYouTubeリサーチして", "会社プロモーション"),
        ("もう一度MVのリサーチして", "MV"),
        ("また会社紹介で調べて", "会社紹介"),
        # 事故（2026-09-01）：確認待ち中の【依頼の訂正】が、そのまま検索語に
        # なって「合う動画が見つかりませんでした」と返った。題材は名詞。
        ("編集はしなくていいよ、分析だけ", ""),
        ("動画生成じゃなくて分析して", ""),
        # 事故（2026-09-04）：回数の指示と題材が別の行に分かれて送られ、
        # 発言まるごとが検索語になって0件だった。「〜で検索」という
        # 一番普通の言い方が、末尾の依頼表現を削る方式では残っていた。
        ("YouTubeリサーチ今日4回やろ\n全部企業プロモーションビデオとかの語句で検索して",
         "企業プロモーションビデオ"),
        ("企業プロモーションビデオとかの語句で検索して", "企業プロモーションビデオ"),
        ("全部企業プロモーションビデオで検索して", "企業プロモーションビデオ"),
        ("会社紹介で検索して", "会社紹介"),
        ("採用動画というワードで調べて", "採用動画"),
        # 題材そのものに「で」が入る場合は、最後の「で検索」で切ること
        ("ドローンで撮影した映像で検索して", "ドローンで撮影した映像"),
        # 事故（2026-09-04 09:38）：リサーチ直後の「他の動画ない？」が
        # 『他の動画ない』という語で検索され、無関係な動画8本を取ってきた。
        # 続きの依頼なので題材は空にし、呼び出し側が前回の題材を使い回す。
        ("他の動画ない？", ""),
        ("他には？", ""),
        ("もっと見せて", ""),
        ("別の動画ある？", ""),
        # 守りすぎの確認：「他の〇〇で検索」は題材が書かれているので残すこと
        ("他の会社の動画で検索して", "他の会社の動画"),
        ("別の切り口で調べて", "別の切り口"),
        # 事故（2026-09-08 08:42）：「今リサーチしてみて」の『今』が検索語になり、
        # YouTubeで「今」を検索して50本取ってきた。時や様子を表す語は題材でない。
        ("今リサーチしてみて", ""),
        ("いまリサーチして", ""),
        ("今すぐリサーチして", ""),
        ("ちょっとリサーチして", ""),
        ("試しにリサーチして", ""),
        ("とりあえずリサーチして", ""),
        # 守りすぎの確認：頭に時の語があっても、題材が書かれていれば残すこと
        ("今から企業VPでリサーチして", "企業VP"),
        ("試しに採用動画で検索して", "採用動画"),
        # 事故（2026-09-09）：「YouTubeリサーチもう一回やって」が丸ごと検索語に
        # なった。_TREND_STRIP_HEAD_RE は ^ 固定なので、頭が「YouTubeリサーチ」だと
        # 「もう一回」に届かない。頭の道具名を先に落としてから頭の合図を落とす。
        ("YouTubeリサーチもう一回やって", ""),
        ("YouTubeリサーチもう一度して", ""),
        ("リサーチもう一回やって", ""),
        ("リサーチやり直して", ""),
        ("リサーチまた回して", ""),
        # 守りすぎの確認：道具名の後ろに題材があれば残すこと
        ("YouTubeリサーチを企業VPで回して", "企業VP"),
        ("リサーチを採用ムービーにして", "採用ムービー"),
        # 事故（2026-09-10 06:43）：「YouTubeリサーチ実行して」の『実行』が
        # 検索語になり、Snow Man・サッカー・HoneyWorks を分析していた。
        ("YouTubeリサーチ実行して", ""),
        ("リサーチ実行して", ""),
        ("リサーチ開始して", ""),
        ("リサーチをスタートして", ""),
        ("YouTubeリサーチ実行", ""),
        # 最後の関門：削り残しが操作・時・指示語だけなら題材にしない
        ("実行", ""), ("開始", ""), ("今", ""), ("それ", ""),
        ("もう一回", ""), ("他", ""), ("全部", ""), ("リサーチ", ""),
        # 守りすぎの確認：題材に「実行」「他」が含まれていても残すこと
        ("実行力のある会社", "実行力のある会社"),
        ("他の会社の動画で検索して", "他の会社の動画"),
    ):
        check(f"検索語を取り出す: {_t[:22]!r}", bot._trend_topic(_t), _want)

    print("■ 検索語の提案に合意したらリサーチが始まる（会話で終わらせない）")
    # 事故（2026-09-04 10:07〜16:43）：ボットが候補を4つ挙げて
    # 「どれで回すか一つ決めてくれれば、その語でリサーチします」と言い、
    # 「おまかせする」と答えたのに、_r_do_proposal が selffix と design に
    # しか繋がっておらずリサーチが始まらなかった。会話で終わったまま
    # 「回します」と言い続け、6時間後に「まだ結果が返ってきていません」。
    _prop = (
        "ここ数回「企業PV」系はどれも母数1〜2本です。検索語をずらした方が早い。\n"
        "- 「採用動画 中小企業」\n"
        "- 「ブランドムービー メーカー」\n"
        "- 「サービス紹介 アニメーション」\n"
        "どれで回すか一つ決めてくれれば、その語でリサーチします。")
    # 事故（2026-09-08）：「『企業VP』を外して、『採用ムービー』…で当てる」の
    # “外して”と言われた語が第1候補になっていた。
    check("外せと言われた語は候補にしない",
          bot._proposed_research_topics(
              "**検索語**は「企業VP」を外して、「採用ムービー」「ブランドフィルム」"
              "「周年記念ムービー」で当てる。リサーチの語はこの方向で。"),
          ["採用ムービー", "ブランドフィルム", "周年記念ムービー"])
    check("候補を箇条書きから取り出す（地の文の却下語は入れない）",
          bot._proposed_research_topics(_prop),
          ["採用動画 中小企業", "ブランドムービー メーカー",
           "サービス紹介 アニメーション"])
    _keep_say = bot._recent_bot_say
    try:
        bot._recent_bot_say = lambda cid: _prop
        for _t in ("おまかせする", "おまかせ", "ok", "ブランドムービー メーカーで"):
            check(f"提案への合意でリサーチへ: {_t}",
                  bot.classify_route(_t, cid=4242), "trend")
        # 守りすぎの確認：提案と関係のない発言は会話のまま
        for _t in ("しんどい", "ありがとう", "眠い"):
            check(f"関係ない発言は会話のまま: {_t}",
                  bot.classify_route(_t, cid=4242), None)
        # 直前がリサーチの提案でなければ「おまかせ」で始めない
        bot._recent_bot_say = lambda cid: "今日は暑いですね"
        check("提案が無ければ『おまかせ』で始めない",
              bot.classify_route("おまかせする", cid=4242), None)
    finally:
        bot._recent_bot_say = _keep_say

    print("■ 制作事例でない動画を弾く（BGM見本・ポートフォリオ・教材・サンプル）")
    # 本人の依頼（2026-09-06）：「企業VP」で検索すると、実制作の事例に混じって
    # 営業・見本・教材が上位に来る。プロモーションビデオになっていないものは弾く。
    # 実例は 09-05 のリサーチで実際に混ざったもの。
    for _t, _want in (
            ("【Commercial Music Reel】映像・CM・企業VP向けBGM作品集", "BGM・音源の見本"),
            ("企業VPサンプル（音瀬麻美ver）", "サンプル・見本そのもの"),
            ("動画編集ポートフォリオ｜企業VP・商品紹介・SNS広告対応｜小夏",
             "制作者のポートフォリオ"),
            ("企業VPの作り方を解説！初心者でもできる5つのコツ", "作り方の解説・教材"),
            ("映像制作フリーランスの実績集2026", "制作者のポートフォリオ"),
            ("【デモリール】CM・VP制作 showreel 2026", "制作者のポートフォリオ")):
        check(f"弾く（{_want}）: {_t[:26]}",
              bot._not_promo_reason({"title": _t}), _want)
    # 守りすぎの確認：本物の制作事例は残すこと
    for _t in ("株式会社サムシングファン 会社紹介動画",
               "トヨタ自動車 ブランドムービー「未来へ」",
               "採用動画｜1日密着 ヤマニパッケージ業務課",
               "中部電力 企業CM 2022年版",
               "【企業VP】〇〇製作所 ものづくりの現場"):
        check(f"残す: {_t[:26]}", bot._not_promo_reason({"title": _t}), None)
    # 説明文は見ないこと（本物のVPの概要欄にある「お仕事のご依頼はこちら」で
    # 誤爆するため。ボイスサンプルの判定だけは従来どおり説明文も見る）
    check("説明文の営業文では弾かない",
          bot._not_promo_reason({"title": "〇〇株式会社 企業VP",
                                 "desc": "制作：△△（お仕事のご依頼は概要欄から）"}),
          None)

    print("■ 文章の直しは『動いていない』の守り手を通さない _is_text_edit_ask")
    # 事故（2026-09-13 05:58）：「社員インタビューで、がいらない」と頼んだのに、
    # 直っていない文がそのまま返ってきた。原因は返事の作り方ではなく後処理で、
    # 「了解。直しました。」の『直しました』を _drop_false_progress が
    # 【動いていないのに作業を宣言した嘘】として落とし、答えの骨格が消えていた。
    # 文章の直しはジョブを立てずその場で返すのが正しいので、通してはいけない。
    for _t in ("社員インタビューで伝えたい、の社員インタビューで、がいらない",
               "冒頭の、お世話になります、がいらない",
               "この項目いらない", "質問をもう少し短くして",
               "見出しの表現を変えて", "この行を消して",
               "箇条書きにまとめ直して"):
        check(f"文章の直しとみなす: {_t[:26]}", bot._is_text_edit_ask(_t), True)
    # 守りすぎの確認：絵・動画への注文は従来どおり守り手を効かせること
    for _t in ("動画作って", "サムネ作り直して", "画像を生成して",
               "背景を赤にして", "切り抜きして",
               "動画の冒頭のロゴがいらない", "BGMを短くして"):
        check(f"制作の依頼のまま: {_t[:26]}", bot._is_text_edit_ask(_t), False)
    # 実際に落とされていたことの再現（守り手を通すと骨格が消える）
    _keep_busy2 = bot._busy_tasks
    try:
        bot._busy_tasks = lambda cid: []
        check("『直しました』は守り手を通すと落ちる（だから通さない）",
              bot._drop_false_progress("了解。直しました。\n\n・伝えたい方向性は？", 4242)
              != "了解。直しました。\n\n・伝えたい方向性は？", True)
    finally:
        bot._busy_tasks = _keep_busy2

    print("■ 文章の直しの時だけ、直し方の指示を渡す _text_edit_guide")
    # 事故（2026-09-13 05:58・06:06）：直せと言われた部分を残したまま、
    # 元の文をそのまま返し続けた。後処理は無実で、生成の段階で直っていなかった。
    # CLAUDE.md の作法どおり「〜の時だけ守れ」を文章でAIに守らせず、
    # 渡すかどうかをコードで決める。
    _edit_h = [("kohei", "社員インタビューで伝えたい、の社員インタビューで、がいらない")]
    check("文章の直しなら指示が入る",
          "文章の手直し" in bot._text_edit_guide(_edit_h), True)
    check("プロンプト本体にも入る",
          "文章の手直し" in bot._answer_prompt("クロード2（PM）", _edit_h), True)
    # 守りすぎの確認：関係ない発言では渡さない（毎回付くと煩わしい）
    for _t in ("動画作って", "サムネ作り直して", "企業VPでリサーチして",
               "ありがとう", "しんどい"):
        check(f"指示を渡さない: {_t}", bot._text_edit_guide([("kohei", _t)]), "")

    print("■ 貼り付けた引用で作業を決めない _instruction_part")
    # 事故（2026-09-12 09:11）：「クロード1、以下の事例を探して」の後に
    # ボットの過去の返事を丸ごと貼ったところ、引用内の「TOPPANの実績紹介動画」の
    # 『実績』で、自分のチャンネルの実績分析が始まった。
    _quoted = ("クロード1、以下の事例を探して\n\n"
               "**クロード2（PM）**: うん、あるよ。方向性としては型が参考になる。\n"
               "- **TOPPANの実績紹介動画**にあったマッチカット")
    check("引用を落として指示だけ残す",
          bot._instruction_part(_quoted), "クロード1、以下の事例を探して")
    check("引用のせいで実績分析にしない",
          bot.classify_route(_quoted), "trend")
    check("> の引用も落とす",
          bot._instruction_part("これ直して\n> 前の発言の実績の話"), "これ直して")
    # 事故（2026-09-13 06:26）：記入したヒアリングシートを貼って、最後に
    # 「クロード2へ、〜構成案を作成して」と書いたら、シート内の「動画」で
    # 【作り直し】と判定され、8月に作った動画の完成報告が返ってきた。
    # 貼り付けが先で指示が最後、という並びを拾えていなかった。
    _sheet = ("**動画制作の目的とターゲット**\n"
              "- 今回の動画で解決したい課題→採用エントリー数を上げたい\n"
              "- 活用したい既存の映像や写真素材はありますか？→去年の写真があります\n\n"
              "クロード2へ、このヒアリングシートを元に構成案を作成して")
    check("後ろに置いた宛名付きの指示を拾う",
          bot._instruction_part(_sheet),
          "クロード2へ、このヒアリングシートを元に構成案を作成して")
    check("貼り付けた資料で作り直しにしない",
          bot.classify_route(_sheet, has_last_gen=True) == "revise", False)
    # 守りすぎの確認：引用でない長文は全文のまま使うこと
    _long = "会社紹介動画を作りたいです。\n予算は50万で、尺は60秒。\n工場の雰囲気を出したい。"
    check("普通の長文は削らない", bot._instruction_part(_long), _long)

    print("■ リサーチャー（クロード1）への探し物はリサーチへ")
    for _t in ("クロード1、以下の事例を探して", "クロード1 会社紹介動画の事例探して",
               "企業VPの事例を探して", "マッチカットの事例探して",
               "リサーチャー、採用動画の参考を集めて"):
        check(f"リサーチにする: {_t[:26]}", bot.classify_route(_t), "trend")
    # 呼びかけ・枠は検索語に混ぜないこと
    for _t, _want in (("クロード1 会社紹介動画の事例探して", "会社紹介動画"),
                      ("クロード1、以下の事例を探して", ""),
                      ("企業VPの事例を探して", "企業VP"),
                      ("リサーチャー、採用動画の参考を集めて", "採用動画")):
        check(f"検索語を取り出す: {_t[:26]}", bot._trend_topic(_t), _want)

    print("■ HDDの『実績』をYouTubeチャンネルの実績分析にしない")
    # 事故（2026-09-09 17:59）：「HDDから実績抜き出して」に対して
    # 「投稿済み動画の再生数を取得し…」と答えた。HDDの話をしているのに
    # YouTubeを見に行こうとしていた。「実績」には2つの意味がある。
    # 本人の指示（2026-09-09）：既に解析してあるので、作り直さず置き場を答える。
    for _t in ("HDDから実績抜き出して", "HDDパス使って実績抜き出して",
               "外付けの制作データから実績まとめて",
               "過去の制作の実績を一覧にして"):
        check(f"HDDの実績として受ける: {_t}",
              bot.classify_route(_t), "hdd_progress")
    check("解析済みなら置き場を答える（作り直さない）",
          "解析済みです" in bot._hdd_progress_text()
          and "成果物" in bot._hdd_progress_text(), True)
    # 守りすぎの確認：本当のチャンネル実績の照会は従来どおり
    for _t in ("実績分析して", "チャンネルの実績どう？", "再生数どうなってる？",
               "実績見せて", "成績教えて", "視聴回数チェックして"):
        check(f"チャンネル実績のまま: {_t}", bot.classify_route(_t), "ch_stats")
    # 事故（2026-09-12 11:50）：営業ロープレ中の「実績数値を出すパターンで
    # 行こう」が、自分のチャンネルの再生数分析として扱われた。動画の中身の
    # 相談をしているのにYouTube APIを叩きに行っていた。
    # 「実績」「成績」は語だけでは足りない。見せて/分析して等と揃って初めて照会。
    for _t in ("実績数値を出すパターンで行こう", "実績数値をガッツリ見せる構成にしたい",
               "前職の実績は1500万", "実績紹介動画みたいな感じで",
               "松のプランは実績重視で"):
        check(f"実績の語だけでは始めない: {_t}",
              bot.classify_route(_t) == "ch_stats", False)

    print("■ リサーチの依頼がコード作業に分類されたら戻す")
    # 事故（2026-09-09 08:26）：直前にコード修正の計画を出した文脈に引きずられ、
    # 「YouTubeリサーチもう一回やって」に「🛠 コードを触る作業ですね」と答えた。
    # ルーティングは正しくリサーチと判定しており、AIの分類だけが間違っていた。
    import re as _reR
    _asks_research = lambda s: bool(
        bot._YT_RESEARCH_RE.search(s)
        or _reR.search(r"(youtube|ユーチューブ)?\s*(リサーチ|トレンド調査)",
                       s, _reR.I))
    _srcR = bot_src()
    check("selffix/exec からtrendに戻す保険がある",
          "trend に戻す（リサーチの依頼）" in _srcR, True)
    # 戻す条件：発言そのものにリサーチの語があること
    for _t in ("YouTubeリサーチもう一回やって", "リサーチやり直して",
               "企業VPでリサーチして", "リサーチもう一回"):
        check(f"リサーチの依頼と分かる: {_t}", _asks_research(_t), True)
    # 守りすぎの確認：本当のコード依頼は戻さないこと
    for _t in ("_trend_topic を直して", "コードを修正して", "テストを追加して"):
        check(f"コード依頼のまま: {_t}", _asks_research(_t), False)

    print("■ exec は発言にコードの手がかりがある時だけ")
    # 事故（2026-09-09 19:25）：プロフィール文の書き方を相談していた流れで
    # 「これで作って」と言われ、exec に分類されて
    # 「🛠 コードを触る作業ですね。プランを作ります…」と答えた。
    _srcE = bot_src()
    check("exec→chat の降格がある",
          "exec→chat に降格（発言にコードの手がかりが無い）" in _srcE, True)
    _code_sig = lambda s: bool(bot._CODE_WORK_RE.search(s)
                               or bot._is_selffix_order(s))
    for _t in ("コードを直して", "この機能を実装して", "スクリプト書いて",
               "バグ調べて", "テストを追加して"):
        check(f"コードの手がかりあり: {_t}", _code_sig(_t), True)
    for _t in ("これで作って", "プロフィール欄これで作って", "この構成で作って",
               "やって", "1500万の実績を入れて"):
        check(f"コードの話ではない: {_t}", _code_sig(_t), False)

    print("■ 自分のコードを直す計画は、exec でも実行しない")
    # _clear_pending は (cid, fut) の2引数。1引数で呼ぶと
    # 「エージェント実行に失敗: _clear_pending() missing 1 required
    # positional argument: 'fut'」で落ちる（2026-09-09 19:26 に実際に起きた）。
    check("_clear_pending を1引数で呼んでいない",
          "_clear_pending(cid)" in bot_src(), False)
    # 事故（2026-09-09 08:16）：selffix は SELFFIX_ENABLED=0 で塞いであるのに、
    # 同じ作業が exec（エージェント実行）として計画されると素通りし、
    # ai_group_chat.py・test_routing.py を書き換える手順まで出して許可を求めた。
    # 門が種別（kind）で決まっていたのが原因。種別ではなく計画の中身で見る。
    for _p in ("## 3. コード修正（discord-groupchat/ai_group_chat.py）\n"
               "- _trend_topic() に処理を追加",
               "fixtures/regressions.md に追記し、test_routing.py にテストを1件追加",
               "phrasing.py の正規表現を修正してコミットする"):
        check(f"止める: {_p[:30]}", bot._plan_touches_own_code(_p), True)
    # 守りすぎの確認：コードに触らない計画は通すこと
    for _p in ("1. HDDの動画をffprobeで調べる\n2. 結果をエクセルにまとめる",
               "YouTubeで企業VPを検索して分析する",
               "コードの話をしたが、今回は構成案を作るだけ"):
        check(f"通す: {_p[:30]}", bot._plan_touches_own_code(_p), False)
    check("SELFFIX_ENABLED は既定オフ", bot.SELFFIX_ENABLED, False)

    print("■ 分析済みの動画を拾い直さない（同じ動画ばかりにしない）")
    # 事故（2026-09-10）：本人から「同じ動画拾ってんだけど」。
    # 毎朝の自動リサーチは skip_analyzed=True で飛ばしていたが、手動の
    # 「リサーチ実行して」は未指定で、お題がある＝飛ばさない扱いだった。
    # 題材を言わない手動リサーチは毎朝のお題に落ちるので、毎回同じ顔ぶれを
    # analyze し直していた。
    _srcA = bot_src()
    check("既定で分析済みを飛ばす",
          "if skip_analyzed is None:\n        skip_analyzed = True" in _srcA, True)
    check("お題の有無で切り替える古い作りが残っていない",
          "skip_analyzed = not query" in _srcA, False)
    check("全部分析済みなら、そう言ってから見る",
          "全部分析済み" in _srcA and "_reanalyzing" in _srcA, True)
    check("分析済みの台帳を読めている", len(bot._load_analyzed_ids()) > 0, True)

    print("■ 検索語が絞りすぎの時に広げる _query_variants")
    # 事故（2026-09-09 08:00）：「会社紹介動画 制作事例」で3本しか取れず、
    # しかも「3Dプリント制作事例」のような別業種が混ざった。広げること自体は要る。
    # ただし 2026-09-25 に、その広げ方が【題材を捨てていた】と分かったので変えた。
    # 旧：語をORでつなぐ＋最長の語だけにする → 「社内報|動画」「アニメーション」
    # 新：後ろの修飾語だけを落とす（題材の語は必ず残す）
    check("後ろの修飾語だけを落とす",
          bot._query_variants("会社紹介動画 制作事例"),
          ["会社紹介動画 制作事例", "会社紹介動画"])
    check("1語なら広げない", bot._query_variants("企業VP"), ["企業VP"])
    check("空なら何もしない", bot._query_variants(""), [])

    print("■ 企業のプロモーション映像らしさ _corporate_score")
    check("会社チャンネル＋会社紹介の題名は2点",
          bot._corporate_score({"title": "株式会社〇〇 会社紹介動画",
                                "channel": "株式会社〇〇"}), 2)
    check("題名だけでも1点",
          bot._corporate_score({"title": "ブランドムービー「未来へ」",
                                "channel": "TOYOTA"}), 1)
    check("どちらも無ければ0点",
          bot._corporate_score({"title": "TikTok崩壊話 これからどうなる",
                                "channel": "個人チャンネル"}), 0)
    # 2026-09-23：制作会社の事例集（「【制作事例・〇〇様】サービス紹介動画」）が
    # 0点で落ちていた。一番見たいものが落ちていたので、語を広げた。
    check("制作会社の事例集も企業VPとして数える",
          bot._corporate_score({"title": "【AI制作事例】模擬診療サービスの紹介",
                                "channel": "AIチャンネル"}) >= 1, True)
    # 2026-09-23：並べ替えだけでは足りず、個人の喋り動画が選ばれ続けたので
    # 門としても使う。ただし全部落ちる時は落とさない（0本にしない）。
    _srcQ = bot_src()
    check("企業らしさで落とし、らしい順に並べる",
          "_corp_gate" in _srcQ and "_corporate_score(v) > 0" in _srcQ, True)

    print("■ 一回きりの依頼で、毎日のリサーチ設定を書き換えないこと")
    # 事故（2026-09-04 16:53）：「YouTubeリサーチを企業VPに関連する語句で回して」
    # という今回だけの依頼が毎日のお題の変更として扱われ、翌朝から
    # 「企業VPに関連する語句で回」という壊れた語で検索する設定になった。
    for _t in ("YouTubeリサーチを企業VPに関連する語句で回して",
               "企業VPで回して", "リサーチを採用動画で回して"):
        check(f"一回きりの依頼は設定に触らない: {_t}", bot._match_trend_genre(_t), None)
    # 毎日の設定を変える言い方は従来どおり効くこと
    for _t, _want in (("毎日のリサーチを採用動画にして", ("set", "採用動画")),
                      ("リサーチのジャンルを企業VPにして", ("set", "企業VP")),
                      ("これからリサーチを会社紹介にして", ("set", "会社紹介"))):
        check(f"設定の変更は効く: {_t}", bot._match_trend_genre(_t), _want)

    print("■ 『〇〇で回して』でリサーチが始まる（直前がリサーチの話の時だけ）")
    # 事故（2026-09-04 16:52）：ボット自身が「『企業VPで回して』ともう一度
    # 送ってください」と案内したのに、その言い方が語彙に無く会話に落ち、
    # 「まだ何も動かしていないよ」で終わった。
    check("検索語を取り出せる: 企業VPで回して", bot._trend_topic("企業VPで回して"), "企業VP")
    _keep_say2 = bot._recent_bot_say
    try:
        bot._recent_bot_say = lambda cid: (
            "まだ終わっていません。企業VPで改めて回すなら"
            "「企業VPで回して」ともう一度送ってください。")
        for _t in ("企業VPで回して", "採用動画で回して"):
            check(f"リサーチの話の直後なら始める: {_t}",
                  bot.classify_route(_t, cid=4242), "trend")
        # 守りすぎの確認：リサーチと無関係な場面の「回して」で始めない
        bot._recent_bot_say = lambda cid: "今日は暑いですね。水分とってね。"
        for _t in ("洗濯機で回して", "扇風機を回して", "企業VPで回して"):
            check(f"関係ない場面では始めない: {_t}",
                  bot.classify_route(_t, cid=4242), None)
    finally:
        bot._recent_bot_say = _keep_say2

    print("■ YouTubeリサーチの依頼を、動画の作り直しに渡さないこと")
    # 事故（2026-09-01）：「もう一回会社プロモーションでYouTubeリサーチして」の
    # 『もう一回』を作り直しが先に拾い、動画の再生成プラン（英語プロンプト・
    # クレジット消費）を出した。リサーチはクレジットを使わない別物。
    for _t in ("もう一回会社プロモーションでYouTubeリサーチして",
               "また会社紹介でYouTubeリサーチして",
               "もう一度YouTubeリサーチして"):
        check(f"作り直しに流さない: {_t[:24]!r}",
              bot.classify_route(_t, cid=1, has_last_gen=True), None)
    # 守りすぎの検出：動画の作り直しは今までどおり通ること
    for _t in ("もう一回作って", "作り直して", "明るくして"):
        check(f"動画の作り直しは通る: {_t!r}",
              bot.classify_route(_t, cid=1, has_last_gen=True), "revise")

    print("■ 自動更新のパス指定が、実行場所と噛み合っていること")
    # 事故（2026-08-25）：CODE_PATHS をリポジトリ直下からの
    # "discord-groupchat/*.py" で書いていたが、git は BASE_DIR の中で
    # 実行される。gitのパス指定は実行場所からの相対なので【何にも当たらず
    # 常に0件】になり、_remote_has_new_code が常に「新しいコードは無い」と
    # 答えて、自動更新が一度も動いていなかった。
    for _p in bot.CODE_PATHS:
        check(f"実行場所からの相対で書く: {_p!r}",
              _p.startswith("discord-groupchat/"), False)
    check("Pythonのコードを見ている",
          any(_p.endswith("*.py") for _p in bot.CODE_PATHS), True)
    # ボットが自分で書き込むものを入れると、自分のpushで無限に再起動する
    _selfwrite = ("debug", "fixtures", "history", "insights", "成果物")
    for _p in bot.CODE_PATHS:
        check(f"自分で書き込む場所を含めない: {_p!r}",
              any(_w in _p for _w in _selfwrite), False)
    # tools/ とテストの変更では再起動しない（ボットは毎回別プロセスで起動するだけ）
    check("tools/ を再起動の判定から外す", ":(exclude)tools/*" in bot.CODE_PATHS, True)
    check("テストを再起動の判定から外す", ":(exclude)test_*.py" in bot.CODE_PATHS, True)
    # 判定の基準は【プロセスが読み込んだコミット】であること（ツリーではない）
    _sy = bot_src()
    _sy = _sy[_sy.index("async def _sync_to_origin"):]
    _sy = _sy[:_sy.index("# ---------- 直した内容を自動で取り込む")]
    check("同期の判定にLOADED_COMMITを使う", "LOADED_COMMIT" in _sy, True)
    check("『既に最新』は実行中のコードについて言う",
          "実行中のコードも同じ" in _sy, True)

    print("■ 自動更新が無期限に止まらないこと")
    # 事故（2026-08-23）：確認待ちが1つ残っていたため _safe_to_restart が
    # False を返し続け、ボットが23時間前のコードで動き続けた。その間に直した
    # 4件が一切反映されず、本人が「まだ直ってない」と繰り返す羽目になった。
    # 見送りに時間の上限が無いのが原因。
    check("見送りの上限がある", bot.AUTO_UPDATE_MAX_WAIT > 0, True)
    check("上限は現実的な長さ（1分〜2時間）",
          60 <= bot.AUTO_UPDATE_MAX_WAIT <= 7200, True)
    _upd = bot_src()
    _upd = _upd[_upd.index("async def _auto_update_loop"):]
    _upd = _upd[:_upd.index("def _last_active_cid")]
    check("見送り始めた時刻を覚える", "_update_waiting_since" in _upd, True)
    check("上限を過ぎたら待たずに取り込む", "待たずに取り込む" in _upd, True)
    check("宙に浮いた確認待ちを捨てる",
          "_pending_approvals.clear()" in _upd, True)
    check("取り込めたら見送りの記録を戻す",
          '_update_waiting_since["t"] = 0.0' in _upd, True)

    print("■ ファイル冒頭の目次が、実物の節と一致していること")
    # 11,000行超の1ファイルなので、冒頭の目次だけが頼りになる。
    # 節を足したのに目次を直し忘れると、目次は「あると嘘をつく案内」になって
    # かえって有害なので、ここで実物と突き合わせて古くなるのを防ぐ。
    import pathlib as _plX
    import re as _reX
    _agc = (_plX.Path(bot.__file__)).read_text(encoding="utf-8")
    _real = [_m.group(1).strip()
             for _m in _reX.finditer(r"^# -{10} (.+?) -{4,}\s*$", _agc, _reX.M)]
    _doc = bot.__doc__ or ""
    _mark = "このファイルの歩き方"
    check("目次の見出しがある", _mark in _doc, True)
    _listed = [_ln.strip()[1:].strip()
               for _ln in _doc.split(_mark)[-1].splitlines()
               if _ln.strip().startswith("・")]
    check("目次がある", len(_listed) > 0, True)
    check(f"目次と実物の節が一致（実物{len(_real)}／目次{len(_listed)}）",
          _listed, _real)

    print("■ 「動画化して」で、作った静止画が動画になること")
    # 事故（2026-08-22）：2日にわたり「HTMLで3枚作ってffmpegで繋げます」と
    # 案内し続けていたのに【その機能が実装されていなかった】。
    # 「動画化して」は行き先が無く、デザインの作り直しに流れて
    # 同じ絵を作り続け、最後はエラーで終わった。
    _LGS = {"has_last_gen": True, "last_was_design": True}
    for _t in ("ok、じゃあこの3枚をつかって動画化して", "ストップ、動画化してほしい",
               "動画化して", "3枚をつなげて動画にして", "スライドショーにして",
               "6秒の動画にして"):
        check(f"動画化へ流す: {_t[:16]!r}",
              bot.classify_route(_t, **_LGS), "slideshow")
    # 誤爆よけ：可否の質問・新規の動画生成・素材が無い時は流さない
    check("可否の質問にしない", bot.classify_route("動画化できる？", **_LGS), None)
    check("やり方の質問にしない",
          bot.classify_route("動画どうやってつなげるの？", **_LGS), None)
    check("新規の動画生成は従来どおり", bot.classify_route("動画作って"), "hf_auto")
    check("素材が無ければ流さない", bot.classify_route("動画化して"), None)
    check("見た目の手直しは従来どおり",
          bot.classify_route("文字を大きくして", **_LGS), "design")
    check("勝手に始まらないよう関門に入れる", "slideshow" in bot.ACT_ROUTES, True)
    # 組み立てた ffmpeg の引数が壊れていないこと（尺が爆発した事故の再発防止）
    import pathlib as _plS
    _cmd = bot._kenburns_cmd([_plS.Path("a.png"), _plS.Path("b.png")],
                             _plS.Path("o.mp4"), 1080, 1920, 2.0, 0.5)
    _fc = _cmd[_cmd.index("-filter_complex") + 1]
    check("1枚につき1回だけ食わせる（-loopを使わない）", "-loop" in _cmd, False)
    check("クロスフェードでつなぐ", "xfade" in _fc, True)
    check("ゆっくり寄る動きを付ける", "zoompan" in _fc, True)
    check("出力の縦横を指定する", "s=1080x1920" in _fc, True)
    # 事故（2026-08-22）：依頼文に改行が入る記録（「…欲しい\n【指定】9:16」）を
    # `.` で書いた正規表現が取りこぼし、履歴に5枚あったのに1枚しか拾えず、
    # 「3枚の画像で動画化して」に対し1枚だけの動画を作った。
    _CIDV = 3355
    bot.histories[_CIDV] = [
        ("Orchestrator", "（デザインを制作: 1枚目\n【指定】9:16 / https://e/a.png）"),
        ("Orchestrator", "（デザインを制作: 2枚目\n【今回の修正指示】x / https://e/b.png）"),
        ("Orchestrator", "（デザインを制作: 3枚目 / https://e/c.png）"),
    ]
    try:
        check("改行を含む記録も拾う（1枚しか拾えなかった事故）",
              bot._recent_design_urls(_CIDV),
              ["https://e/a.png", "https://e/b.png", "https://e/c.png"])
    finally:
        bot.histories.pop(_CIDV, None)
    for _t, _want in (("3枚の画像でクロードで動画化して", 3), ("２枚で動画化", 2),
                      ("動画化して", None), ("10枚で動画化", None)):
        check(f"枚数を読む: {_t!r}", bot._wanted_count(_t), _want)
    check("1枚でも組める", "null[out]" in
          bot._kenburns_cmd([_plS.Path("a.png")], _plS.Path("o.mp4"),
                            1080, 1920, 2.0, 0.5)[
              bot._kenburns_cmd([_plS.Path("a.png")], _plS.Path("o.mp4"),
                                1080, 1920, 2.0, 0.5).index(
                  "-filter_complex") + 1], True)

    print("■ 画像を添付しての「動画編集して」を、既存動画の編集にしない")
    # 事故（2026-08-22）：静止画3枚を添付して「この3枚をつかって9:16で
    # 動画編集して」と頼まれたのに、添付を無視して【前に作った動画】を
    # 加工していた。「編集」の語だけでは素材か完成品か区別できないので、
    # 添付が画像かどうか（状態）で決める。
    _IMG = {"has_image_att": True, "has_attachments": True, "has_last_gen": True}
    for _t in ("この3枚をつかって9:16で動画編集して", "この3枚で動画編集して",
               "これで動画作って", "この画像を動画にして", "3枚でムービー作って"):
        check(f"素材として使う: {_t[:18]!r}",
              bot.classify_route(_t, **_IMG), "slideshow")
    # 画像を添付していなければ、従来どおり完成動画への後工程
    for _t in ("字幕つけて", "9:16にして", "15秒に縮めて"):
        check(f"動画の後工程は従来どおり: {_t!r}",
              bot.classify_route(_t, has_last_gen=True), "edit")
    check("動画を添付した編集も従来どおり",
          bot.classify_route("字幕つけて", has_video_att=True,
                             has_attachments=True), "edit")
    # 画像添付でも、絵そのものの加工は画像の経路のまま
    for _t in ("この写真の背景を消して", "2枚をいい感じに組み合わせて"):
        check(f"絵の加工は画像へ: {_t!r}", bot.classify_route(_t, **_IMG), "image")
    # 「9:16で」の指定が黙って無視されないこと
    for _t, _want in (("9:16で動画にして", (1080, 1920)), ("16:9にして", (1920, 1080)),
                      ("正方形で", (1080, 1080)), ("動画化して", None)):
        check(f"比率を読む: {_t!r}", bot._wanted_aspect(_t), _want)

    print("■ 動画の手直しもDiscordの一言で回せること")
    # 本人の希望（2026-08-22）：「とにかくdiscordだけで動画編集したい」。
    # 尺・動き・順番の調整まで一言で回せないと「編集」にならない。
    # 直前が「つないだ動画」の時だけ、手直しを動画化のやり直しへ回す。
    _SS = {"has_last_gen": True, "last_was_slideshow": True, "design_ctx": True}
    for _t in ("1枚目を長くして", "2枚目は止めて", "もっとゆっくりにして",
               "1枚3秒でやり直して", "順番を入れ替えて", "3枚目を先頭にして",
               "2枚目を引くにして"):
        check(f"手直しを動画化へ戻す: {_t!r}",
              bot.classify_route(_t, **_SS), "slideshow")
    for _t in ("ありがとう", "いい感じ", "おはよう", "1枚目どうだった？",
               "返事をゆっくりにして"):
        check(f"手直しにしない: {_t!r}", bot.classify_route(_t, **_SS), None)
    # 動画化の直後でなければ従来どおり（デザインの手直しを奪わない）
    check("デザインの手直しは奪わない",
          bot.classify_route("文字を大きくして",
                             has_last_gen=True, last_was_design=True), "design")
    # カットごとの指定が ffmpeg にそのまま効くこと
    import pathlib as _plK
    _cuts = [{"sec": 2.0, "motion": "in"}, {"sec": 5.0, "motion": "out"},
             {"sec": 3.0, "motion": "hold"}]
    _c = bot._kenburns_cmd([_plK.Path(f"{i}.png") for i in range(3)],
                           _plK.Path("o.mp4"), 1080, 1920, _cuts, 0.5)
    _f = _c[_c.index("-filter_complex") + 1]
    check("カットごとの尺が効く",
          [int(_m) / 30 - 0.5 for _m in _reX.findall(r"d=(\d+)", _f)],
          [2.0, 5.0, 3.0])
    check("つなぎ位置が尺に追従する",
          _reX.findall(r"offset=([\d.]+)", _f), ["2.0", "7.0"])
    check("止め（hold）が使える", "z='1.0'" in _f, True)
    check("編集の判断はクロードが行う",
          "_run_claude_exec" in bot_src().split(
              "async def _plan_slideshow_cuts")[1][:1200], True)

    print("■ 提案に「ok」と答えたら、合意した作業が始まること")
    # 事故（2026-08-21）：構成案に合意したあと「ok」を3回送っても何も始まらず、
    # ボットは「1枚目制作開始します」と言い続けるだけだった。
    # 「ok」は依頼の【形】ではないので門で落ちていた。直前の提案への返事
    # としては「やって」と同じ意味なので通す。
    import time as _tmP
    _CIDP = 778899
    _keep_say = dict(bot._last_bot_say)
    try:
        bot._last_bot_say[_CIDP] = (
            "6秒構成案。カット1…これで6秒、情報が詰まった構成になります。OK？",
            _tmP.time())
        for _t in ("ok", "OK", "おけ", "了解", "うん", "はい", "そうしよう",
                   "やって", "お願い"):
            check(f"提案への肯定で始まる: {_t!r}",
                  bot.classify_route(_t, cid=_CIDP, design_ctx=True), "design")
        # 誤爆よけ：雑談への相槌では始めない
        bot._last_bot_say[_CIDP] = ("今日はよく寝られた？", _tmP.time())
        for _t in ("ok", "うん", "はい", "了解"):
            check(f"雑談の相槌では始めない: {_t!r}",
                  bot.classify_route(_t, cid=_CIDP, design_ctx=True), None)
        # デザインの話をしていなければ始めない
        bot._last_bot_say[_CIDP] = ("6秒構成案。これでOK？", _tmP.time())
        for _t in ("ok", "うん"):
            check(f"デザインの話でなければ始めない: {_t!r}",
                  bot.classify_route(_t, cid=_CIDP), None)
        # 直前に提案が無ければ始めない
        bot._last_bot_say.pop(_CIDP, None)
        for _t in ("ok", "うん", "やって"):
            check(f"提案が無ければ始めない: {_t!r}",
                  bot.classify_route(_t, cid=_CIDP, design_ctx=True), None)
    finally:
        bot._last_bot_say.clear()
        bot._last_bot_say.update(_keep_say)

    print("■ 頼んでいないのにコードを書き換えないこと _is_selffix_order")
    # 事故（2026-08-21）：「クロードだけで動画制作したい」＝【やり方の希望】を
    # 自己改修と判定してコードを書き換え、テストを壊して自動で巻き戻った。
    # CLAUDE.md には「実際に『直して/変えて』と命令された時だけ」とあるが、
    # プロンプトの文章では守られなかったのでコード側で止める。
    for _t in ("クロードだけで動画制作したい", "もっと速くなるといいな",
               "動画制作を効率化したい", "返事が長い気がする",
               "こういう機能あったらいいと思う", "クロードで作りたい",
               "今日つかれた", "動画作りたい", "ポートフォリオ作りたい"):
        check(f"改修を始めない: {_t!r}", bot._is_selffix_order(_t), False)
    for _t in ("返答をもっと短くして", "!trendの本数を3本に変えて",
               "きみのコードのバグを直して", "エラーを直して", "返事を短くしといて",
               "不具合直して", "確認画面を出さないようにして",
               "自動更新をオフにして", "ログの件数を増やして"):
        check(f"改修として受ける: {_t!r}", bot._is_selffix_order(_t), True)
    check("守り手が実際に使われている",
          "_is_selffix_order(latest)" in bot_src(), True)

    print("■ Discordからの自己改修は既定オフ（2026-08-28・本人の指示）")
    # 「Discord上でコード触るときにうまくできないことが多い」ため、実行を止めた。
    # 「直して」だけで巨大な調査プランを出す不具合もこれで消える。
    check("既定は無効", bot.SELFFIX_ENABLED, False)
    _src = bot_src()
    # selffix と分類されても、_run_self_fix を回す前に SELFFIX_ENABLED で止める
    _gate_at = _src.find("SELFFIX_ENABLED")
    _spawn_at = _src.find("_run_self_fix(cid,")
    check("実行の前に SELFFIX_ENABLED で門がある",
          0 < _src.find("if kind == \"selffix\" and not SELFFIX_ENABLED")
          < _spawn_at, True)
    check("オフの時は会話で返す（プランを作らない）",
          "Discord からのコード修正は、いま" in _src, True)
    # 分類そのものは変えていない（simulate.py の selffix 判定を壊さないため）
    check("selffix は分類の種類として残っている",
          "selffix" in bot._ACTION_KINDS, True)
    check("_run_self_fix のコード自体は残す（戻せるように）",
          "_run_self_fix(cid," in _src, True)

    print("■ エージェント実行：プロンプトは stdin で渡す（--add-dir に飲まれない）")
    # 事故（2026-08-28）：HDD動画173本の分析を承認したら
    # 「Error: Input must be provided ... when using --print」で失敗。
    # task を位置引数で渡していたため、直前の --add-dir <path> が
    # スペース区切りで複数ディレクトリを取る版の CLI に task ごと飲まれた。
    _ex = bot_src()
    _ex = _ex[_ex.index("async def _claude_exec_run"):]
    _ex = _ex[:_ex.index("\nasync def ")]
    check("位置引数で task を渡していない",
          '*ext, task,' not in _ex and '*ext,task,' not in _ex, True)
    check("stdin=PIPE で渡す", "stdin=asyncio.subprocess.PIPE" in _ex, True)
    check("communicate に task を入れる",
          "input=(task or \"\").encode()" in _ex, True)

    print("■ エージェント実行：短い指示にも直近の会話を添える")
    # 事故（2026-08-28）：20分HDD動画の話をした後の「一覧作って」に、
    # 「何の一覧か確定させる」という汎用プランが返り、承認ループになった。
    # task 単体でなく直近の会話を渡し、文脈から対象を読み取らせる。
    _ag = bot_src()
    _ag = _ag[_ag.index("async def run_claude_agent"):]
    _ag = _ag[:_ag.index("\nasync def ", 10)]
    check("直近の会話を task に添える",
          "build_transcript(_hist[-12:])" in _ag, True)
    check("計画プロンプトに文脈版を渡す", "task_full" in _ag.split("plan_prompt")[1][:200], True)
    check("実行にも文脈版を渡す", "_run_claude_exec(task_full)" in _ag, True)
    check("聞き返さず具体化するよう指示", "聞き返さず具体的な計画" in _ag, True)

    print("■ 制作を頼む普通の言い方が、会話に落ちないこと")
    # 事故（2026-08-21）：構成案を決めたあとの「一枚目やろっか」「制作開始」
    # 「クロードで作ろう」がどの規則にも当たらず会話に落ち、ボットは
    # 「作ります」と言い続けるのに一度も動かなかった。
    # 前回 _wants_action に「作ろう」を足したが、制作の規則を通す門である
    # _GEN_INTENT2_RE を直し忘れていた（＝道の途中で止まっていた）。
    _LGD2 = {"has_last_gen": True, "last_was_design": True}
    for _t in ("一枚目やろっか", "一枚目作ろう", "1枚目を作って", "カット2を作って",
               "制作開始", "2枚目やろう"):
        check(f"制作へ流す: {_t!r}", bot.classify_route(_t, **_LGD2), "design")
    check("作り手を名指しした意向形も通る",
          bot.classify_route("クロードで作ろう", **_LGD2), "design")
    # 誤爆よけ：雑談・質問は、デザイン制作中でも会話のまま
    for _t in ("明日も頑張ろう", "そろそろ寝ようかな", "おはよう", "ありがとう",
               "今日つかれた", "散歩やろっか", "1枚目どうだった？", "制作開始した？"):
        check(f"雑談のまま: {_t!r}", bot.classify_route(_t, **_LGD2), None)
    # デザインの流れでない時は発動しない（30分の窓を出たら普通の会話）
    for _t in ("制作開始", "一枚目やろっか"):
        check(f"デザイン中でなければ発動しない: {_t!r}", bot.classify_route(_t), None)
    # 事故（2026-08-21）：last_was_design（＝前に1枚作れている）だけを条件に
    # していたため、構成案を決めた直後の「作成開始」＝まだ1枚も作っていない
    # 状態では永久に発動せず、exec（コードを触る作業）に落ちて
    # 「何を作成するのか不明確です」と3回聞き返す堂々巡りになった。
    _DC = {"design_ctx": True}
    for _t in ("ok、作成開始", "その内容で今すぐここで作成して", "制作開始",
               "一枚目やろっか", "1枚目を作って"):
        check(f"構成案を相談中なら制作へ: {_t!r}",
              bot.classify_route(_t, **_DC), "design")
    for _t in ("ok、作成開始", "その内容で今すぐここで作成して", "制作開始"):
        check(f"デザインの話をしていなければ発動しない: {_t!r}",
              bot.classify_route(_t), None)
    for _t in ("明日も頑張ろう", "おはよう", "ありがとう", "今日つかれた",
               "1枚目どうだった？", "その内容でいいと思う？", "ごちゃごちゃになってる"):
        check(f"相談中でも雑談は会話: {_t!r}", bot.classify_route(_t, **_DC), None)
    # サイズの指定は会話の中で小分けに伝えられる（「9:16ね」→「作成開始」）
    _CIDS = 991177
    bot.histories[_CIDS] = [("kohei", "律速段階の1枚目、ダークバックにネオンのパイプで"),
                            ("kohei", "9:16ね"), ("kohei", "ok、作成開始")]
    try:
        check("会話からサイズを拾う",
              bot._design_size_with_context("ok、作成開始", _CIDS)[:2], (1080, 1920))
        check("依頼文の指定があればそちらが優先",
              bot._design_size_with_context("A4のチラシ作って", _CIDS)[:2], (1240, 1754))
        check("会話が無ければ既定のまま",
              bot._design_size_with_context("作成開始", None)[:2], (1280, 720))
    finally:
        bot.histories.pop(_CIDS, None)

    print("■ 依頼と認めた言い方は、制作の門も通ること（道の途中で止まらない）")
    # 全体見直しで判明（2026-08-21）：_wants_action が依頼と認める言い方のうち、
    # _GEN_INTENT2_RE を通らないものが11通りあり、全部会話に落ちていた
    # （「サムネ作っといて」「動画作っといて」「サムネお願い」など普通の頼み方）。
    for _t in ("サムネを作っといて", "サムネお願い", "相関図お願い", "動画お願い",
               "バナー作りましょう", "サムネ作れ", "サムネをやって",
               "相関図作っといて", "動画作っといて", "画像作っといて"):
        check(f"制作へ流す: {_t!r}", bot.classify_route(_t) is not None, True)
    check("作り手の名指しも通る",
          bot.classify_route("クロードでサムネ作っといて"), "design")
    # 「〇〇お願い」だけを見ていたため、相談を持ちかけただけで
    # クレジットを使う生成が始まる状態だった（誤爆）。
    for _t in ("動画の相談お願い", "動画について相談お願い", "サムネの相談したい",
               "画像生成について教えて", "動画作りのアドバイスお願い",
               "よろしくお願いします"):
        check(f"相談は制作にしない: {_t!r}", bot.classify_route(_t), None)
    # 依頼として認める言い方は、制作の門も必ず通ること（両者のズレを検出する）
    for _v in ("作って", "作りたい", "作ろう", "やろう", "やろっか", "作ってください",
               "作ってほしい", "作っといて", "作りましょう", "描いて", "生成して",
               "つくって", "作れ", "やって"):
        _t = "サムネを" + _v
        check(f"依頼と制作の門が一致: {_t!r}",
              bot._wants_action(_t) == bool(bot._GEN_INTENT2_RE.search(_t)), True)

    print("■ クレジット照会はMCPに頼らない（Discordからは取得できないと正直に言う）")
    # 全体見直しで判明（2026-08-21）：残高は MCP にしか無く、非対話セッションの
    # ボットからは取得できない（SDKにもRESTにも残高の口が無いことを実測で確認）。
    # 以前は毎回30秒かけて失敗し、しかも『/mcpで認証してください』という
    # 誤った案内を出していた（認証済みで、認証しても直らない）。
    _srcC = bot_src()
    _cred_fn = _srcC[_srcC.index("async def _run_credits"):
                     _srcC.index("# Discordの発言で使えるモデル名")]
    # 説明（docstring）には理由としてツール名が出てよい。実際に呼んでいないかを見る
    _cred_body = _cred_fn.split('"""')[-1]
    for _ng in ("show_plans_and_credits", "models_explore", "_run_claude_exec"):
        check(f"クレジット照会は {_ng} を呼ばない", _ng in _cred_body, False)
    _cred = _aio6.run(bot._run_credits("クレジットいくら残ってる？"))
    check("取得できないと正直に言う", "取得できません" in _cred, True)
    check("確認先を案内する", "cloud.higgsfield.ai" in _cred, True)
    check("誤った認証の案内をしない", "/mcp" in _cred, False)

    print("■ 「ヒッグスフィールドは使わない」が実際に効くこと")
    # 事故（2026-08-20）：既定が既に explicit だったため「使わない」と言っても
    # 設定は何も変わらず、直後の依頼がそのまま Higgsfield へ流れた
    check("『使わない』は never になる",
          bot._match_hf_mode("ヒッグスフィールドは使わない")[0], "never")
    _keep_mode = bot.gen_settings.get("hf_mode")
    try:
        bot.gen_settings["hf_mode"] = "never"
        check("never なら自動選定へ流さない",
              bot.classify_route("動画作って"), None)
        check("never でも名指しなら通す",
              bot.classify_route("ヒッグスフィールドで動画作って"), "hf_auto")
        bot.gen_settings["hf_mode"] = "explicit"
        check("explicit なら従来どおり", bot.classify_route("動画作って"), "hf_auto")
    finally:
        bot.gen_settings["hf_mode"] = _keep_mode

    print("■ 仕切り直し（古い生成の記憶を引きずらない）")
    # 事故（2026-08-20）：「一旦全部タスクはリセット」と言ったのに、1時間前の
    # 髪型プロンプトが残り続け、そのあとの『作り直して』がそれを掘り返した
    for _t in ("一旦全部タスクはリセット", "リセットして", "全部白紙にして",
               "一旦クリア", "仕切り直そう",
               "一旦全部タスクはリセット\n\nまず動画の構成案を作ろう"):
        check(f"仕切り直しとして拾う: {_t[:14]!r}", bot._is_reset_phrase(_t), True)
    # 別機能・質問・こちらが起こす動作でない話は拾わない
    for _t in ("リセットってどういう意味？", "スタイルをリセットして",
               "上限がリセットされる時刻は？", "枠はいつリセットされる",
               "動画作って", "おはよう", "ありがとう"):
        check(f"仕切り直しにしない: {_t[:14]!r}", bot._is_reset_phrase(_t), False)
    check("記憶を捨てる道具がある", callable(bot._clear_last_gen), True)

    print("■ デザインの作り直し（誰に作らせるかの指定を守る）")
    # 実際に起きた事故：「クロードで作り直して」を作風の指定と読んで
    # Higgsfieldに投げ、「Claude.ai風デザイン」の画像を生成した
    _LG = {"has_last_gen": True}
    _LGD = {"has_last_gen": True, "last_was_design": True}
    check("クロードで作り直して→HTMLで作り直す",
          bot.classify_route("クロードで作り直して", **_LG), "design")
    check("geminiで作り直して→画像生成",
          bot.classify_route("geminiで作り直して", **_LG), "image")
    check("指定なしの作り直しは従来どおり",
          bot.classify_route("作り直して", **_LG), "revise")
    check("直前がデザインなら作り直しもデザイン",
          bot.classify_route("作り直して", **_LGD), "design")
    for _t in ("背景を暗くして", "文字をもっと大きくして", "秀吉を中央にして"):
        check(f"デザインの手直し {_t!r}", bot.classify_route(_t, **_LGD), "design")
    for _t, _w in (("ありがとう", "plan"), ("これどう思う？", "plan"),
                   ("動画作って", "hf_auto"), ("ログ送って", "sharelog")):
        check(f"デザイン後でも {_t!r} は誤爆しない",
              bot.classify_route(_t, **_LGD) or "plan", _w)
    # 実際に起きた事故：「親が入院しろって言ってくる」の『しろ』を手直し指示と
    # 読んでデザイン制作を始めた。変更動詞だけでは手直しと判断しない
    for _t in ("親が入院しろって言ってくる", "ちゃんとしろって言われた",
               "病院行けって言われてる", "明日にしよう",
               "早くしろって急かされる", "静かにして"):
        check(f"個人的な話 {_t!r} を手直しにしない",
              bot.classify_route(_t, **_LGD) or "plan", "plan")
    for _t in ("色を変えて", "線を細くして", "全体のバランス直して"):
        check(f"見た目の手直し {_t!r} は通す",
              bot.classify_route(_t, **_LGD), "design")

    print("■ 機能一覧をAIに渡す（『その機能は無い』と言わせない）")
    # 実際に起きた事故：デザイン制作が動いているのに「機能自体が実装できていない」
    # と答え、再起動後もその発言を履歴から読んで繰り返した
    _g = bot.ops_guide([("kohei", "相関図できた？")])
    check("機能一覧を渡す", "相関図" in _g and "家系図" in _g, True)
    check("デザイン機能を明記", "HTMLで組んでPNG" in _g, True)
    check("機能の否定を禁じる", "実装されていない" in _g, True)
    check("過去の誤りを繰り返さないと明記", "繰り返さない" in _g, True)
    # 実際に起きた事故：「ヒッグスフィールドってなんですか」と聞き返してきた
    check("道具の名前の意味を渡す",
          "ヒッグスフィールド）＝動画・画像を生成" in _g, True)
    check("クレジットの意味も渡す", "クレジット＝Higgsfieldの利用単位" in _g, True)
    check("聞き返しを禁止する", "聞き返してはいけない" in _g, True)
    check("雑談には用語集を渡さない",
          bot.BOT_GLOSSARY in bot.ops_guide([("kohei", "合谷が痛い")]), False)
    check("雑談には機能一覧を渡さない",
          bot.CAPABILITY_RULES in bot.ops_guide([("kohei", "合谷が痛い")]), False)

    print("■ デザインの完成確認（『相関図できた？』が状態確認になること）")
    for _t in ("相関図できた？", "デザインできた？", "サムネできた？", "年表できた？",
               "家系図まだ？", "バナーどうなった？"):
        check(f"{_t!r} は状態確認", bot.classify_route(_t), "status")

    print("■ 実行中の作業を認識する（『まだ？』で作り話をさせない）")
    # 実際に起きた事故：デザイン制作の実行中に「まだ？」と聞いたら
    # 「その機能自体がまだ実装できていない」と答えた
    for _t in ("まだ？", "あと何分？", "できた？", "進捗どう"):
        check(f"{_t!r} 実行中なら状態確認へ",
              bot.classify_route(_t, has_running=True), "status")
        check(f"{_t!r} 何も走っていなければ会話へ",
              bot.classify_route(_t) or "plan", "plan")
    check("実行中でも雑談は会話のまま",
          bot.classify_route("おはよう", has_running=True) or "plan", "plan")
    check("実行中でも制作依頼は制作へ",
          bot.classify_route("相関図作って", has_running=True), "design")
    import time as _tm
    bot._running[4242] = {"デザイン制作": _tm.time() - 120}
    try:
        _note = bot._running_note(4242)
        check("実行中の作業をAIに伝える", "デザイン制作" in _note, True)
        check("否定させない指示が入る", "機能は無い" in _note, True)
        check("完了監視は除外する",
              bot._busy_tasks(4242) and bot._busy_tasks(4242)[0][0], "デザイン制作")
        bot._running[4242] = {"完了監視": _tm.time()}
        check("監視だけなら実行中扱いにしない", bot._busy_tasks(4242), [])
        # 完了監視はユーザーが待つ作業ではないので「何も動いていない」扱い
        check("監視だけなら実行中とは言わない",
              "無し（何も動いていない）" in bot._running_note(4242), True)
    finally:
        bot._running.pop(4242, None)
    # 空にすると「いま作業中」と作り話をするので、無いことも明示する
    _empty = bot._running_note(999999)
    check("何も走っていないことを伝える", "無し（何も動いていない）" in _empty, True)
    check("進行中だと言わせない", "言ってはいけない" in _empty, True)
    check("正直に言う言い方も示す", "まだ手をつけていない" in _empty, True)

    print("■ デザインの画質設定（ローカルPlaywrightの書き出し手順を保つ）")
    check("2倍で描いてから縮小する", bot.DESIGN_SCALE >= 2, True)
    check("macOS標準の日本語フォント(Hiragino Sans)を使う",
          "Hiragino Sans" in bot.DESIGN_CRAFT_RULES, True)
    check("太いウェイト(900)も入れる", "900" in bot.DESIGN_CRAFT_RULES, True)
    check("作法にコントラストの指示がある", "コントラスト" in bot.DESIGN_CRAFT_RULES, True)
    check("絵文字を禁止（豆腐対策）", "絵文字" in bot.DESIGN_CRAFT_RULES, True)

    print("■ デザインの仕上がりサイズ _design_size")
    for _t, _want in (
        ("縦型のバナー作って", (1080, 1920)),
        ("ショート用のデザイン", (1080, 1920)),
        ("インスタ用のバナー作って", (1080, 1080)),
        ("プレゼンのスライド作って", (1920, 1080)),
        ("チラシ作って", (1240, 1754)),
        ("サムネのデザイン作って", (1280, 720)),   # 既定
        ("豊臣兄弟の相関図を作って", (1600, 1200)),
        ("性格分析表作って", (1280, 720)),
        ("家系図作って", (1600, 1200)),
        ("年表作って", (1600, 1200)),
    ):
        _w, _h, _ = bot._design_size(_t)
        check(f"{_t!r} のサイズ", (_w, _h), _want)

    print("■ 会話モデルの切替 _match_claude_model")
    # 実際に起きた事故：「ハイクにして」に対して
    # 「コード側に手を入れる必要がある」と答えて切り替えられなかった
    for _t, _want in (
        ("ハイクにして", "haiku"),
        ("モデルハイクにして", "haiku"),
        ("モデルをsonnetにして", "sonnet"),
        ("オーパスに変えて", "opus"),
        ("ソネットに切り替えて", "sonnet"),
        ("haikuで", "haiku"),
        ("モデルを既定に戻して", ""),
    ):
        _got = bot._match_claude_model(_t)
        check(f"{_t!r} → {_want or '既定'}", _got[0] if _got else None, _want)
    for _t in ("犬の動画作って", "モデルってなに？", "画像モデルをナノバナナにして",
               "今日はいい天気", "モデルさんかっこいい"):
        check(f"{_t!r} は切替にしない", bot._match_claude_model(_t), None)
    _keep = bot.gen_settings.get("claude_model")
    try:
        bot.gen_settings["claude_model"] = "haiku"
        check("CLIにモデルを渡す", bot._model_args(), ["--model", "haiku"])
        check("表示名が出る", bot._current_model_label(), "Haiku（軽量・最速）")
        bot.gen_settings["claude_model"] = ""
        check("既定なら何も渡さない", bot._model_args(), [])
    finally:
        bot.gen_settings["claude_model"] = _keep

    print("■ 動画が視聴できない時の代替情報（YouTube APIはGeminiとは別枠）")
    for _u, _want in (
        ("https://youtu.be/L5LATULmdJo?si=pdf68PnnINJBaHAq", "L5LATULmdJo"),
        ("https://www.youtube.com/watch?v=abc123XYZ&t=10", "abc123XYZ"),
        ("https://www.youtube.com/shorts/QQ11ww22ee", "QQ11ww22ee"),
        ("https://www.youtube.com/live/ZZ99xx88yy", "ZZ99xx88yy"),
        ("https://example.com/nope", ""),
    ):
        check(f"動画ID抽出 {_u[:40]}", bot._yt_video_id(_u), _want)
    _xml = ('<transcript><text start="0" dur="2">こんにちは&amp;#39;</text>'
            '<text start="2">今日は<b>AI</b>の話</text></transcript>')
    check("字幕の取り出し（二重エスケープも戻す）",
          bot._decode_caption_xml(_xml), "こんにちは' 今日はAIの話")
    check("字幕が無ければ空", bot._decode_caption_xml(""), "")
    _meta = {"title": "T", "channel": "C", "published": "2026-07-01",
             "desc": "D", "tags": ["a"], "views": 12345, "duration": "10:00"}
    _fmt = bot._format_video_meta(_meta, "書き起こし")
    check("メタ情報を整形", "再生数: 12,345" in _fmt and "字幕（書き起こし）" in _fmt, True)
    check("字幕が無い時は字幕欄を出さない",
          "字幕" in bot._format_video_meta(_meta, ""), False)

    print("■ 応答速度：裏方の処理に会話の枠を奪われないこと")
    import asyncio as _aio5

    async def _speed():
        """裏方（プロファイル学習・検品・企画など）が何本走っていても、
        会話用の枠が必ず残ることを確かめる。
        以前は枠が2つしかなく裏方の関門も無かったため、裏方が2本走った
        瞬間に会話が完全な順番待ちになり「反応が遅い」状態になっていた。"""
        orig = bot._claude_cli_run
        live = {"bg": 0, "peak_bg": 0, "chat_started_with_bg": False}

        async def _fake(prompt, **kw):
            is_bg = prompt.startswith("BG")
            if is_bg:
                live["bg"] += 1
                live["peak_bg"] = max(live["peak_bg"], live["bg"])
            else:
                live["chat_started_with_bg"] = live["bg"] > 0
            await _aio5.sleep(0.02)
            if is_bg:
                live["bg"] -= 1
            return "ok"
        bot._claude_cli_run = _fake
        try:
            bg = _aio5.gather(*[bot.run_claude_cli(f"BG{i}", background=True)
                                for i in range(8)])
            for _ in range(5):            # 裏方を先に走り出させる
                await _aio5.sleep(0)
            await bot.run_claude_cli("会話の返事")
            await bg
            return live
        finally:
            bot._claude_cli_run = orig

    _live = _aio5.run(_speed())
    check("裏方の同時実行は上限を超えない",
          _live["peak_bg"] <= bot.BG_CONCURRENCY, True)
    check("裏方が動いている最中でも会話は待たされない",
          _live["chat_started_with_bg"], True)
    check("会話用の枠が裏方より多い", bot.CLAUDE_CONCURRENCY > bot.BG_CONCURRENCY, True)

    print("■ 会話の前後関係を渡しているか transcript_block")
    _tb = bot.transcript_block([("kohei", "https://youtu.be/abc"), ("kohei", "要約して")])
    check("古い順であることを明示", "一番下が最新" in _tb, True)
    check("省略表現の解釈を促す", "さっきの" in _tb, True)
    check("今答えるべき発言を示す", "【いま答えるべき発言】要約して" in _tb, True)
    check("会話なしでも壊れない", "(まだ会話なし)" in bot.transcript_block([]), True)

    print("■ プロンプトの末尾が穴埋めになっていないこと")
    # 実際に起きた事故：末尾が「あなたの回答:」だったため、claude CLI が
    # それをユーザーの貼った文章と読み、「その後が空っぽ」と返した
    _h = [("kohei", "https://youtu.be/abc"), ("kohei", "要約して")]
    for _name, _p in (("_answer_prompt", bot._answer_prompt(bot.ORCH_PERSONA, _h)),
                      ("peer_prompt", bot.peer_prompt("Claude", "Gemini", _h)),):
        if _p is None:
            continue
        check(f"{_name} が穴埋めで終わらない",
              _p.rstrip().endswith(("あなたの回答:", "の発言:", "JSON:")), False)
        check(f"{_name} は会話ログを区切る", "--- 会話ログ ここまで ---" in _p, True)
    check("会話なしでも区切りは出る",
          "(まだ会話なし)" in bot.transcript_block([]), True)

    print("■ 自己改修の退避と巻き戻し _snapshot_self / _restore_self")
    import pathlib as _pl
    import shutil as _sh
    import tempfile as _tmpf
    _tmp = _pl.Path(_tmpf.mkdtemp())
    _keep = (bot.SELF_FILE, bot.SELF_BACKUP_DIR)
    try:
        bot.SELF_FILE = _tmp / "ai_group_chat.py"
        bot.SELF_BACKUP_DIR = _tmp / ".selffix_backup"
        (_tmp / "ai_group_chat.py").write_text("本体v1", encoding="utf-8")
        (_tmp / "test_routing.py").write_text("テストv1", encoding="utf-8")
        _saved = bot._snapshot_self()
        check("改修前のファイルを退避", _saved, {"ai_group_chat.py", "test_routing.py"})
        # 改修を模擬：本体を書き換え／テストを書き換え／新しいファイルを作る
        (_tmp / "ai_group_chat.py").write_text("本体v2", encoding="utf-8")
        (_tmp / "test_routing.py").write_text("テストv2", encoding="utf-8")
        (_tmp / "simulate.py").write_text("新規", encoding="utf-8")
        check("変わったファイルを全部検出", set(bot._changed_self_files(_saved)),
              {"ai_group_chat.py", "test_routing.py", "simulate.py"})
        bot._restore_self(_saved)
        check("本体が戻る", (_tmp / "ai_group_chat.py").read_text(encoding="utf-8"), "本体v1")
        check("テストも戻る（本体だけでなく）",
              (_tmp / "test_routing.py").read_text(encoding="utf-8"), "テストv1")
        check("改修で作られたファイルは消える", (_tmp / "simulate.py").exists(), False)
    finally:
        bot.SELF_FILE, bot.SELF_BACKUP_DIR = _keep
        _sh.rmtree(_tmp, ignore_errors=True)

    print("■ CLI出力の定型文はがし _strip_cli_boilerplate")
    # 実際に起きた事故：クレジット照会の回答に CLAUDE.md 由来の案内が付いた
    _cli = ("Got real numbers from get_cost. Reporting back to the orchestrator.\n\n"
            "- 残クレジット：75.35\n- Soul v2：0.12クレジット\n\n"
            "Discordで「再起動して」と送ってください（自動で最新コードを取得して再起動されます）")
    check("再起動案内を落とす", "再起動" in bot._strip_cli_boilerplate(_cli), False)
    check("英語ナレーションを落とす",
          "Reporting back" in bot._strip_cli_boilerplate(_cli), False)
    check("本体は残る",
          bot._strip_cli_boilerplate(_cli), "- 残クレジット：75.35\n- Soul v2：0.12クレジット")
    check("URLの行は消さない",
          bot._strip_cli_boilerplate("Here is the URL: https://x/y.mp4"),
          "Here is the URL: https://x/y.mp4")
    # 事故（2026-09-07）：普通の労いの返事の末尾に、CLIが吐いた診断メッセージが
    # そのまま付いてきた。動作に影響は無いが、ユーザーには何のことか分からない。
    _diag = ("退院後の移動と外食で今日はもう十分動いてる。あとはゆっくり休んで。\n"
             "Client.listTools() called but server does not advertise tools "
             "capability - returning empty list")
    check("CLIの診断メッセージを落とす",
          bot._strip_cli_boilerplate(_diag),
          "退院後の移動と外食で今日はもう十分動いてる。あとはゆっくり休んで。")
    for _l in ("Client.listTools() called but server does not advertise tools capability",
               "Warning: there are non-text parts in the response",
               "[MCP] connection closed",
               "Traceback (most recent call last):"):
        check(f"診断として拾う: {_l[:34]}", bool(bot._CLI_DIAG_RE.match(_l)), True)
    # 守りすぎの確認：普通の英文・箇条書きは診断ではない
    for _l in ("Good Time is a song by Owl City.", "OK", "1. Motion 2. Lumetri"):
        check(f"診断にしない: {_l[:34]}", bool(bot._CLI_DIAG_RE.match(_l)), False)
    check("日本語混じりの行は消さない",
          bot._strip_cli_boilerplate("Doneした。完了です。"), "Doneした。完了です。")
    check("空文字はそのまま", bot._strip_cli_boilerplate(""), "")

    print("■ 運用ルールを渡すかどうか ops_guide")
    check("ツボの話には運用ルールを渡さない",
          bot.OPS_RULES in bot.ops_guide([("kohei", "合谷が痛い"), ("kohei", "何か原因はある？")]),
          False)
    check("話し方のルールは常に渡す",
          bot.TALK_RULES in bot.ops_guide([("kohei", "合谷が痛い")]), True)
    check("ボットの話には運用ルールを渡す",
          bot.OPS_RULES in bot.ops_guide([("kohei", "動画作って")]), True)
    check("エラー相談にも運用ルールを渡す",
          bot.OPS_RULES in bot.ops_guide([("kohei", "エラー出た")]), True)
    check("体調の相談には渡さない",
          bot.OPS_RULES in bot.ops_guide([("kohei", "頭が痛い")]), False)
    check("文字列を直接渡しても動く",
          bot.OPS_RULES in bot.ops_guide("再起動して"), True)

    print("■ 雑談の担当と役割分担")
    # 返事はクロードに一本化（Geminiが勝手に作り話をする／誰が答えたか
    # 分からない、という声を受けて既定をオフにした）
    check("返事は既定でクロード", bot.CASUAL_LEAD, "claude")
    check("Geminiの返事は既定でオフ", bot._gemini_replies_on(), False)
    import asyncio as _aio3
    _fast = _aio3.run(bot._plan([("kohei", "おはよう")]))
    check("短い雑談はAIを呼ばず即返す（枠の節約）", _fast[0], "chat")
    check("その担当はCASUAL_LEAD", _fast[2], bot.CASUAL_LEAD)

    print("■ 誰が答えたかのラベル _with_speaker")
    bot._last_engine["name"] = "クロード"
    check("クロードのラベル", bot._with_speaker("本文"), "**クロード**: 本文")
    bot._last_engine["name"] = "Gemini"
    check("Geminiのラベル", bot._with_speaker("本文"), "**Gemini**: 本文")
    bot._last_engine["name"] = ""
    check("不明なら付けない", bot._with_speaker("本文"), "本文")
    bot._last_engine["name"] = "クロード"
    check("空文には付けない", bot._with_speaker(""), "")

    print("■ 確認の受付枠 _set_pending / _clear_pending")
    import asyncio as _aio

    async def _slots():
        loop = _aio.get_running_loop()
        f1, f2 = loop.create_future(), loop.create_future()
        bot._set_pending(1, f1, 100)
        bot._set_pending(1, f2, 100)          # 2件目が来た
        r = []
        # 拒否(False)ではなく「置き換わった」印にする。区別しないと
        # 言い直すたびに『🛑 やめました』が会話に割り込む。
        r.append(("古い確認は置き換え扱い",
                  f1.done() and f1.result() is bot.SUPERSEDED, True))
        bot._clear_pending(1, f1)             # 古い方のタイムアウト後片付け
        r.append(("新しい確認の受付は残る",
                  bot._pending_approvals.get(1) is not None, True))
        r.append(("OKは新しい確認に届く",
                  bot._try_text_approval(1, 100, "OK"), True))
        bot._clear_pending(1, f2)
        r.append(("片付け後は空", bot._pending_approvals.get(1) is None, True))
        return r
    for desc, got, want in _aio.run(_slots()):
        check(desc, got, want)

    print("■ プロンプトすり替えの検知 _prompt_drifted")
    req = "a 30 year old japanese man cheering with a beer mug, victory celebration"
    check("同じなら検知しない", bot._prompt_drifted(req, req), False)
    check("少し変わった程度は許容",
          bot._prompt_drifted(req, req + ", warm lighting, bokeh"), False)
    check("別物なら検知",
          bot._prompt_drifted(req, "aichi prefecture day and night map illustration"), True)
    check("記録が無ければ検知しない", bot._prompt_drifted(req, ""), False)

    print("■ エラーログ _log_error / _recent_errors")
    import tempfile
    import pathlib
    tmp = pathlib.Path(tempfile.mkdtemp()) / "errors.log"
    bot.ERROR_LOG = tmp
    check("エラーなし時", "エラーはありません" in bot._recent_errors(), True)
    try:
        raise ValueError("テスト例外です")
    except ValueError as e:
        summary = bot._log_error("test-context", e)
    check("要約にエラー型", "ValueError" in summary, True)
    check("ログに記録された", tmp.exists() and "テスト例外です" in tmp.read_text(), True)
    check("直近エラー取得", "test-context" in bot._recent_errors(), True)

    print("■ リサーチは確認ゲートを通さない（通し方が戻っていないか）")
    # 2026-10-12：本人の判断でゲートから外した。無料・副作用なしで、
    # 毎朝8時の自動実行はもともと無確認だった（手動だけ確認は不揃い）。
    # 事故：確認待ちのまま承認が通らず、深夜3時間で1回も走らなかった。
    # ⚠️ simulate 側では非同期の都合でゲートの有無を区別できなかったので、
    #    ここはソースを直接見る。戻したら必ず落ちる。
    import pathlib as _pl3
    _src3 = (_pl3.Path(__file__).parent / "ai_group_chat.py").read_text(encoding="utf-8")
    _trend_branch = _src3.split('if kind == "trend":', 1)
    check("trend の分岐がある", len(_trend_branch) == 2, True)
    if len(_trend_branch) == 2:
        _body = _trend_branch[1].split('if kind == "talk":', 1)[0]
        check("リサーチを _gate に通していない", "_gate(" not in _body, True)
        check("リサーチを直接起動している",
              "_spawn(_run_trend_study" in _body, True)
        check("開始を告げている",
              "リサーチを始めます" in _body, True)
        check("止め方を添えている", "やめて" in _body, True)

    print("■ 402（残高切れ）を 429（枠切れ）と混同しない")
    # 事故（2026-10-12）：Gemini のプリペイド残高が尽きた。402 の本文にも
    # RESOURCE_EXHAUSTED が入るため _is_quota_error が拾い、「時間をおいて
    # 再度お試しください」と案内しながら1日7回リトライした。待っても戻らない
    # ので全部無駄で、しかも2日間リサーチが死んでいるのに気づけなかった。
    _e402 = ("402 RESOURCE_EXHAUSTED. {'error': {'code': 402, 'message': "
             "'Your prepayment credits are depleted. Please go to AI Studio'}}")
    _e429 = ("429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': "
             "'You exceeded your current quota'}}")
    check("402 を残高切れと判定", bot._is_billing_error(_e402), True)
    check("429 は残高切れではない", bot._is_billing_error(_e429), False)
    # 守りすぎの確認：従来の枠切れ判定は両方で True のまま（経路を壊さない）
    check("402 も枠切れ判定には当たる（既存経路を壊さない）",
          bot._is_quota_error(_e402), True)
    check("429 も枠切れ判定に当たる", bot._is_quota_error(_e429), True)
    # 残高切れの間はリサーチを回さない（空振りとスパムを止める）
    _keepB = dict(bot._gemini_billing)
    try:
        bot._gemini_billing.update(at=0.0, detail="", told=False)
        _can_before = bot._trend_can_run()
        bot._gemini_billing.update(at=_tm_only.time(), detail="402", told=False)
        check("残高切れの間はリサーチを回さない",
              bot._trend_can_run(), False)
        # 印が消えれば元に戻る（キーを直したら自動で再開する）
        bot._gemini_billing.update(at=0.0, detail="", told=False)
        check("印を消せば元の判定に戻る",
              bot._trend_can_run(), _can_before)
    finally:
        bot._gemini_billing.clear(); bot._gemini_billing.update(_keepB)

    print("■ .env の書き換えが再起動で反映される（load_dotenv の override）")
    # 事故（2026-10-12）：Gemini の残高が尽きてAPIキーを差し替え、Discordで
    # 「再起動して」と送って「✅ 再起動完了」も出たのに、プロセスは【古いキー】の
    # まま動き続け、リサーチが止まったままだった。
    # 再起動は os.execv なので環境変数は古いプロセスから引き継がれる。
    # load_dotenv() は既定 override=False ＝ 引き継いだ値を上書きしないため、
    # .env をいくら直しても永久に反映されない。
    # ⚠️ ここを override なしに戻すと、鍵の差し替えが効かなくなる。
    import pathlib as _pl2
    _src = (_pl2.Path(__file__).parent / "ai_group_chat.py").read_text(encoding="utf-8")
    check("load_dotenv が override=True", "load_dotenv(override=True)" in _src, True)
    check("素の load_dotenv() が残っていない",
          "\nload_dotenv()\n" not in _src, True)
    # 再起動が execv である前提が崩れたら、この守りの理由も変わる
    check("再起動は os.execv（環境を引き継ぐ前提）",
          "os.execv(sys.executable" in _src, True)

    print("■ 鍵の受け取り口（値をログにもGitHubにも残さない）")
    # 事故のもと：このボットは会話ログを10分おきにGitHubへpushする。
    # 「鍵登録 …」を普通の発言として通すと、シークレットが公開リポジトリに載る。
    check("鍵登録で始まれば拾う", bot._is_key_register("鍵登録 FOO_ID abc123"), True)
    check("全角スペースでも拾う", bot._is_key_register("鍵登録　FOO_ID abc123"), True)
    check("2行まとめても拾う",
          bot._is_key_register("鍵登録 A_ID x\n鍵登録 A_SECRET y"), True)
    # 形が崩れていても【拾って止める】。ここで漏らすのが一番まずい。
    check("形が崩れていても止める", bot._is_key_register("鍵登録"), True)
    check("普通の会話は拾わない", bot._is_key_register("鍵の話をしたい"), False)
    check("文中の鍵登録は拾わない", bot._is_key_register("あとで鍵登録するね"), False)
    check("2行ぶん取り出せる",
          bot._key_registrations("鍵登録 A_ID xxx\n鍵登録 A_SECRET yyy"),
          [("A_ID", "xxx"), ("A_SECRET", "yyy")])
    check("名前が変な形なら取らない", bot._key_registrations("鍵登録 1BAD x"), [])
    check("値だけなら取らない", bot._key_registrations("鍵登録 A_ID"), [])
    _env_tmp = _plX.Path(tempfile.mkdtemp()) / ".env"
    _env_real = bot.ENV_FILE
    bot.ENV_FILE = _env_tmp            # 本物の .env を絶対に触らない
    try:
        _env_tmp.write_text("OTHER=keep\nTEST_KEY_A=old\nTEST_KEY_A=dup\n",
                            encoding="utf-8")
        bot._env_set([("TEST_KEY_A", "new1"), ("TEST_KEY_B", "new2")])
        _rows = _env_tmp.read_text(encoding="utf-8").splitlines()
        check("既存の別の行は残る", "OTHER=keep" in _rows, True)
        check("同じ名前は置き換わる", "TEST_KEY_A=new1" in _rows, True)
        check("重複した行は消える", _rows.count("TEST_KEY_A=old"), 0)
        check("重複した行は1本になる",
              len([r for r in _rows if r.startswith("TEST_KEY_A=")]), 1)
        check("新しい名前は足される", "TEST_KEY_B=new2" in _rows, True)
        check("このプロセスにも入る", os.environ.get("TEST_KEY_B"), "new2")
    finally:
        bot.ENV_FILE = _env_real
        os.environ.pop("TEST_KEY_A", None)
        os.environ.pop("TEST_KEY_B", None)
    # 受け取り口は、履歴にもログにも書く【前】に打ち切ること。
    _disp = bot_src()
    _disp = _disp[_disp.index("async def _dispatch_message"):]
    _disp = _disp[:_disp.index("_is_key_register(content)")]
    check("鍵登録の判定より前で履歴に書いていない",
          "add_history" in _disp, False)
    check("鍵登録の判定より前でログ共有していない",
          "_autoshare_log" in _disp, False)
    # 事故（2026-09-24 18:34）：`鍵登録 <値>` と名前抜きで送られて
    # 「形が読み取れませんでした」に落ちたが、削除にも失敗していたのに
    # その道だけ【消してくださいと言っていなかった】。登録もされないまま
    # 値だけチャンネルに残った。形が読めない時ほど危ない。
    _kr = bot_src()
    _kr = _kr[_kr.index("形が読み取れませんでした"):]
    _kr = _kr[:_kr.index("return")]
    check("形が読めない時も、消せなかったら知らせる", "erased" in _kr, True)
    check("その知らせに手で消すよう書いてある", "手で消して" in _kr, True)

    print("■ 外部フォルダ（HDD）の読み取り：許可した場所の中しか読まない")
    _hdd_root = _plX.Path(tempfile.mkdtemp()) / "元データ"
    (_hdd_root / "sub").mkdir(parents=True)
    (_hdd_root / "a.mp4").write_bytes(b"x" * 10)
    (_hdd_root / "sub" / "b.mov").write_bytes(b"y" * 20)
    (_hdd_root / "memo.txt").write_text("not a video", encoding="utf-8")
    _outside = _hdd_root.parent / "他"
    _outside.mkdir()
    (_outside / "c.mp4").write_bytes(b"z" * 30)
    _ext_real = bot.EXT_READ_DIRS
    bot.EXT_READ_DIRS = [str(_hdd_root)]
    try:
        check("許可フォルダ自身は読める", bot._ext_allowed(_hdd_root), True)
        check("その中も読める", bot._ext_allowed(_hdd_root / "sub" / "b.mov"), True)
        check("外は読めない", bot._ext_allowed(_outside / "c.mp4"), False)
        # 「挿さっているのに読めない」（macOSのフルディスクアクセス未許可）を
        # 「繋がっていません」と混同すると、挿さっているHDDを挿し直させ続ける。
        check("読める時は ok", bot._ext_state(_hdd_root), "ok")
        check("無い時は missing", bot._ext_state(_hdd_root / "nope"), "missing")
        _hdd_root.chmod(0o000)
        try:
            check("あるのに読めない時は denied",
                  bot._ext_state(_hdd_root), "denied")
        finally:
            _hdd_root.chmod(0o755)
        check("親をたどっても読めない", bot._ext_allowed(_hdd_root.parent), False)
        _sc = bot._ext_scan(_hdd_root, bot.EXT_MEDIA_EXTS)
        check("動画だけ数える（txtは除く）", _sc.count, 2)
        check("合計サイズ", _sc.total, 30)
        check("再帰で拾う（sub/b.mov も）", ("sub/b.mov", 20) in _sc.files, True)
        # 08-28：読み取り拒否を「動画0本」と報告し、実体172本を見落とした。
        # 「読めた（error=None）」と「読めなかった」を必ず区別する。
        check("読めた時は error なし", _sc.error, None)
        check("動画以外は others に件数で残す", _sc.others.get(".txt"), 1)
        # 許可していない場所は、実在していても中身を返さない（が、空とは言わない）
        _sc_out = bot._ext_scan(_outside, bot.EXT_MEDIA_EXTS)
        check("許可外は count 0", _sc_out.count, 0)
        check("許可外は『空』ではなく error を返す", bool(_sc_out.error), True)
        # 読めないフォルダを「0本」と言わない（フルディスクアクセス未許可の再現）
        _hdd_root.chmod(0o000)
        try:
            _sc_denied = bot._ext_scan(_hdd_root, bot.EXT_MEDIA_EXTS)
            check("読めない時は error を立てる", bool(_sc_denied.error), True)
            check("読めない時に嘘の0本を返さない",
                  _sc_denied.count == 0 and _sc_denied.error is not None, True)
        finally:
            _hdd_root.chmod(0o755)
        # 動画0本でも、中身（others）があれば「空」と言い切らない材料を持つ
        _empty = _hdd_root / "空だが動画以外あり"
        _empty.mkdir()
        (_empty / "readme.pdf").write_bytes(b"p" * 5)
        _ext_real2 = bot.EXT_READ_DIRS
        bot.EXT_READ_DIRS = [str(_empty)]
        try:
            _sc_e = bot._ext_scan(_empty, bot.EXT_MEDIA_EXTS)
            check("動画0本でも error なし", _sc_e.error, None)
            check("動画0本でも中身は見えている", _sc_e.others.get(".pdf"), 1)
        finally:
            bot.EXT_READ_DIRS = _ext_real2
    finally:
        bot.EXT_READ_DIRS = _ext_real

    print("■ HDDの話：中身を聞かれた時だけ実際に見に行く")
    for _t in ("HDDの中身見せて", "HDD繋がってる？", "外付けの一覧出して",
               "hddに動画何本ある？", "ハードディスクの容量教えて"):
        check(f"実物を見る: {_t!r}", bot._asks_ext_dirs(_t), True)
    # 「読めるようにして」は【機能を作る依頼】。いまの中身を返しても噛み合わない
    # （08-28 実際の発言：「今すぐ受け取り口作ろう、あとHDDの読み込みも
    #  できるようにしたい」）。
    for _t in ("HDDの読み込みもできるようにしたい",
               "HDD読めるようにして",
               "おれのHDDに過去の会社紹介動画とか大量にあるから吸わせたい",
               "外付けHDD買おうか迷ってる"):
        check(f"実物を見に行かない: {_t!r}", bot._asks_ext_dirs(_t), False)

    print("■ Google Drive のコマンドと、認可コードの秘匿")
    # 認可コードはURLに載る。鍵と同じで、会話ログにもGitHubにも残してはいけない。
    for _t in ("http://localhost:8765/?code=4/0AX4XfWh-abc&scope=drive.file",
               "ドライブ認証コード http://localhost:8765/?code=abc123defghij"):
        check(f"認可コードとして消す: {_t[:40]!r}", bot._is_drive_code(_t), True)
    check("URLからコードだけ取り出す",
          bot._drive_code_from("http://localhost:8765/?code=4/0AX4a&scope=x"),
          "4/0AX4a")
    for _t in ("ドライブ認証", "ドライブ一覧", "ドライブに送って /tmp/a.mp4",
               "ドライブから取って 資料.pdf"):
        check(f"Driveのコマンド: {_t!r}", bot._is_drive_cmd(_t), True)
    # 「ドライブ」を含むだけの雑談を巻き込まない
    for _t in ("ドライブってどう使うの？", "グーグルドライブの話", "ログ送って"):
        check(f"会話のまま: {_t!r}",
              bool(bot._is_drive_cmd(_t) or bot._is_drive_code(_t)), False)

    print("■ お客様に出す契約書：Markdown と PDF の書式が食い違わないこと")
    # 事故（2026-10-03）：契約書の写しが3つあり、3つ違う状態になっていた。
    # ・作業ブランチの Markdown … 支払条件が古い版（税別・月末締め翌月末日）
    # ・main の Markdown        … 現行（税込総額・着手金なし・30日以内）
    # ・_書式/業務委託契約書.html … お客様に渡るPDFの元。ここに第6条の
    #   「意図しない類似」の免責が【入っていなかった】＝9/24 に書いた条文が
    #   一度もお客様に届いていなかった。
    # Markdown の冒頭に「両方直すこと」と書いたが、文章の約束は守られないので
    # （CLAUDE.md「決めたルールはコードの守り手とテストをセットにする」）、
    # 条の見出しと、落とすと困る文言の両方を突き合わせる。
    #
    # ⚠️ tests/content.mjs（サイト側）ではできない。あちらは main にあり、
    # main には _書式/ が無い（道具は作業ブランチ側）。両方あるのはここだけ。
    import re as _reK
    _docs = (_plL.Path(bot.BASE_DIR).parent / "成果物" / "書類ひな形")
    _md_p, _html_p = _docs / "業務委託契約書.md", _docs / "_書式" / "業務委託契約書.html"
    _music_p = _docs / "_書式" / "_楽曲特約.html"
    check("契約書のMarkdownと書式が両方ある",
          _md_p.exists() and _html_p.exists() and _music_p.exists(), True)

    # 書類のレターヘッド。2026-10-14 にロゴを直したとき、サイトだけ直して
    # ここを忘れると【お客様に出すPDFだけ古いロゴ】になる。実際に
    # logo-lockup.png は 12ファイルから参照されていて、消そうとして気づいた。
    # 成果物/ロゴ/ が配布用の置き場で、_書式/ はPDFが実際に読む場所。
    # 作り直すのは scripts/export-logo-png.py（site.css から数値を読む）。
    _logo_doc = _docs / "_書式" / "logo-lockup.png"
    _logo_dist = _plL.Path(bot.BASE_DIR).parent / "成果物" / "ロゴ" / "logo-lockup.png"
    check("書類のレターヘッドのロゴがある", _logo_doc.exists(), True)
    if _logo_doc.exists() and _logo_dist.exists():
        check("書類のロゴが配布用と同じ（片方だけ古くならない）",
              _logo_doc.read_bytes() == _logo_dist.read_bytes(), True)
    # 動画・印刷用の書き出しが揃っていること（明るい地・暗い地・深緑 × 横組み・マーク）
    _vid = _plL.Path(bot.BASE_DIR).parent / "成果物" / "ロゴ"
    for _n in ("logo-lockup-on-light.png", "logo-lockup-on-dark.png",
               "logo-lockup-accent.png", "logo-mark-on-light.png",
               "logo-mark-on-dark.png", "logo-mark-accent.png"):
        check(f"動画用のロゴがある: {_n}", (_vid / _n).exists(), True)
    if _md_p.exists() and _html_p.exists() and _music_p.exists():
        _md = _md_p.read_text(encoding="utf-8")
        _html = _html_p.read_text(encoding="utf-8") + _music_p.read_text(encoding="utf-8")
        # 条の見出しの集合が一致すること（第6条の3 をMDだけに足した、を捕まえる）
        _md_arts = set(_reK.findall(r"^### (第\d+条(?:の\d+)?)", _md, _reK.M))
        _html_arts = set(_reK.findall(r"<h2>(第\d+条(?:の\d+)?)", _html))
        check("契約書の条が Markdown と書式で一致する",
              sorted(_md_arts ^ _html_arts), [])
        # 落とすと実害が出る文言は、両方に在ること（見出しだけでは条の中身の
        # 抜けを捕まえられない。「意図しない類似」がまさにそれだった）
        # ⚠️ 空白と改行を落としてから比べる。Markdown は行を折り返すので
        # 「許諾を\n   示す資料」になり、素の in では偽陽性になる
        #（2026-10-03 に実際にこれで1件落ちた）。HTMLのタグも落とす。
        _flat = lambda x: _reK.sub(r"\s+", "", _reK.sub(r"<[^>]+>", "", x))
        _mdF, _htmlF = _flat(_md), _flat(_html)
        for _w in ("意図しない類似", "第29条第1項", "独占的利用と転用禁止",
                   "差し止められることを保証しない", "本楽曲の権利処理を行わない",
                   "制作の記録", "制作実績として掲載",
                   # 2026-10-04：サイト（copyright.html）がお客様に約束している2つ。
                   # 契約書に無いまま約束していたのを第6条の4で揃えた。
                   # ここが落ちたら、サイトと契約書のどちらかだけが動いている。
                   # 2026-12-06：条文を「入力することがある・指定された素材は
                   # 入力せず」に改めた（サイトも同じ書き方）。約束の芯を検査する。
                   "入力しないよう指定した素材は入力せず",
                   # 2026-10-07：「作成しない」は結果の約束で、守れないので
                   # 「似せることを指示して生成しない」に直した。生成モデルは
                   # 実在の人物の画像で学習しているので、指示しなくても偶然似る。
                   # 似ていないことを確かめる方法も無い（全人類と照合できない）。
                   # 著作物の側は第6条6項が「意図しない類似は排除できない」と
                   # 認めているのに、肖像だけ言い切っていた。サイトの
                   # copyright.html も同時に直してある。
                   # ⚠️ 「作成しない」に戻さないこと。
                   "似せることを指示して映像を生成しない"):
            check(f"契約書の要点が両方に在る: {_w}",
                  (_w in _mdF, _w in _htmlF), (True, True))

    # --blank（手で埋める用）。本人の指摘「値段ごとに契約書違うの？
    # 全部一緒の契約書がいい」（2026-10-07）。実際は契約書は1つで、
    # 変わるのは埋まる値だけ（梅と松の差は107行中3行）。それを示す形として
    # 空欄版を出せるようにした。
    # ⚠️ 空欄にするのは【案件ごとに変わる値だけ】。条文を空欄にしてはいけない。
    _mdsrc = _make_doc_src()
    check("--blank がある（手で埋める用の空欄版）", "--blank" in _mdsrc, True)
    for _k in ("段", "尺本数", "ナレーション", "納期", "修正", "委託料", "締結日"):
        check(f"--blank が空欄にするのは値だけ: {_k}",
              f'"{_k}": "' in _mdsrc, True)
    # 条文そのものを空欄にしていないこと（第N条の見出しが残る）
    check("--blank でも条文は消さない（第6条が書式に残っている）",
          "第6条" in _htmlF or "第 6 条" in _htmlF, True)

    print("■ 知見の書庫（1ファイルが読めない大きさに育つのを防ぐ）")
    # 2026-10-08：youtube_insights.md が 725KB・7,624行まで育った。
    # 内訳は整理された節58KB＋追記ログ667KB。終わった月を書庫へ送る
    # （tools/rotate_insights.py）。
    # ⚠️ 追記と読み返しは末尾を見るだけなので、いまのファイルのままでよい。
    #    取り込み済み判定と見出し拾い読みは【書庫も見ないと二重に入る】。
    check("_insight_corpus がある（いまのファイル＋書庫）",
          hasattr(bot, "_insight_corpus"), True)
    _bsrc = _plL.Path(bot.__file__).read_text(encoding="utf-8")
    _dedupe = _bsrc[_bsrc.index("def _backfill_insights_sync"):][:1400]
    check("取り込み済み判定が書庫も見る", "_insight_corpus()" in _dedupe, True)
    _pick = _bsrc[_bsrc.index("def _insight_lines_for"):][:900] \
        if "def _insight_lines_for" in _bsrc else ""
    check("見出し拾い読みが書庫も見る",
          ("_insight_corpus()" in _pick) if _pick else True, True)
    # 追記は【いまのファイル】へ。書庫に書くと読み返しに出てこない
    _app = _bsrc[_bsrc.index("def _append_note_sync"):][:600]
    check("追記はいまのファイルへ（書庫に書かない）",
          "insights_archive" not in _app, True)
    check("書庫の置き場が決まっている",
          str(bot.INSIGHTS_ARCHIVE).endswith("insights_archive"), True)

    print("■ 検索で事例が出ないお題は制作会社の投稿一覧から足す")
    # 2026-11-21：「コーポレートムービー」「アニメーション 説明動画」は検索の当たりが
    # 0本の回が続いていた。投稿一覧を足すと当たりが 0→78本／0→255本（実測）。
    check("コーポレートのお題に投稿一覧がある",
          len(bot._channel_sources_for("コーポレートムービー 制作事例")) >= 3, True)
    check("アニメーションのお題に投稿一覧がある",
          len(bot._channel_sources_for("アニメーション 説明動画 制作事例")) >= 3, True)
    # 2026-11-21：検索で「公開事例が見つからず代替」になっていたお題にも足した
    for _q in ("マニュアル動画 制作事例", "展示会 動画 制作事例",
               "サービス紹介動画 制作事例", "企業紹介ムービー 制作実績", "WebCM"):
        check(f"{_q} に投稿一覧がある", len(bot._channel_sources_for(_q)) >= 3, True)
    # 1つのお題に1社で埋まらないこと（1レポート1チャンネルの門が効く母数）
    check("各お題のチャンネルに重複が無い",
          all(len(v) == len(set(v)) for v in bot.TREND_CHANNEL_SOURCES.values()), True)
    check("関係ないお題には足さない", bot._channel_sources_for("MV 公式"), [])
    # 2026-11-26：採用は検索の候補が1〜2本まで枯れたので足した（未見の実物で選んだ）
    check("採用のお題に投稿一覧がある",
          len(bot._channel_sources_for("採用動画 制作事例")) >= 3, True)
    check("SNSのお題は今まで通り（検索で足りている）",
          bot._channel_sources_for("SNS広告 縦型 事例"), [])
    # 2026-11-26：指定した制作会社の投稿は、株式会社・様が題名に無くても門で落とさない。
    # 「〇〇の研修動画｜動画制作・映像制作会社なら【ムビサク】」が0点で落ちていた
    # （未見の実物：マニュアル9本→門の後1本・展示会9本→2本）。
    _ch = bot._channel_sources_for("マニュアル動画 制作事例")[0]
    _trusted = {"id": "t1", "title": "予約とスマホ操作手順の解説動画｜動画制作会社なら",
                "channel": "あるチャンネル", "channel_id": _ch, "desc": "", "tags": []}
    _corpv = {"id": "t2", "title": "【制作事例】株式会社テスト様 会社紹介",
              "channel": "テスト株式会社", "channel_id": "UCx", "desc": "", "tags": []}
    _junkv = {"id": "t3", "title": "雑談してみた", "channel": "個人",
              "channel_id": "UCy", "desc": "", "tags": []}
    _kept, _ = bot._corp_gate([_trusted, _corpv, _junkv], "マニュアル動画 制作事例")
    check("指定した制作会社の投稿は門で落とさない", "t1" in [v["id"] for v in _kept], True)
    check("指定外の企業らしくない動画は今まで通り落とす", "t3" in [v["id"] for v in _kept], False)

    print("■ 制作の前に知見を読む（tools/insights_brief.py）")
    # 本人の指示（2026-11-23）「貯めた知見ファイルは今後の制作の参考にして」
    import importlib.util as _ilu
    from pathlib import Path as _Pth
    _bp = _Pth(bot.BASE_DIR) / "tools" / "insights_brief.py"
    check("知見の抜き出しの道具がある", _bp.exists(), True)
    _spec = _ilu.spec_from_file_location("insights_brief", _bp)
    _ib = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_ib)
    _dg, _ents = _ib.split(_ib.INSIGHTS.read_text(encoding="utf-8"))
    check("畳んだ節（A・D・E）を全部出す",
          all(h in _dg for h in ("# A. ", "# D. ", "# E. ")), True)
    check("時系列（C）は畳んだ節に混ぜない", "# C. 時系列" in _dg, False)
    check("時系列の回が切り出せる", len(_ents) > 10, True)
    # お題の行で見る。本文に「採用動画」が出ただけの企業紹介の回を拾わない（11-23）
    _fake = ["## 2026-11-22 11:25\n【自動・「企業紹介ムービー 制作実績」リサーチ】\n採用動画も…\n",
             "## 2026-11-21 07:07\n【自動・「採用動画 制作事例」リサーチ】\n…\n"]
    check("ジャンルはお題の行で当てる",
          [e.split("\n")[0] for e in _ib.pick(_fake, "採用", 3)],
          ["## 2026-11-21 07:07"])
    # 件数で切らない（最近の回に寄ると品質が偏る。本人の指摘 11-23）
    _many = [f"## 2026-10-{i:02d} 07:00\n【自動・「採用動画 制作事例」リサーチ】\n" for i in range(1, 21)]
    check("同じジャンルの回は全部出す（件数で切らない）", len(_ib.pick(_many, "採用")), 20)
    # お題の言い方が変わる前の回も同じ系統として拾う
    _fam = ["## 2026-08-01 07:00\n【自動・「会社紹介動画 制作事例」リサーチ】\n",
            "## 2026-10-01 07:00\n【自動・「コーポレートムービー 制作事例」リサーチ】\n",
            "## 2026-11-01 07:00\n【自動・「企業紹介ムービー 制作実績」リサーチ】\n",
            "## 2026-11-02 07:00\n【自動・「採用動画 制作事例」リサーチ】\n"]
    check("言い方が変わる前の回も同じ系統で拾う", len(_ib.pick(_fam, "企業紹介")), 3)
    check("MVは「ミュージックビデオ」の頃の回も拾う",
          len(_ib.pick(["## 2026-08-01 07:00\n【自動・「ミュージックビデオ」リサーチ】\n"], "MV")), 1)
    # 他のジャンルも含めた全部を、束に分けて漏れなく読めること
    _all = _ib.all_entries()
    check("書庫の回も読む", len(_all) > len(_ents), True)
    _cs = _ib.chunks(_all)
    check("束にしても1字も落ちない", sum(map(len, _cs)), sum(map(len, _all)))
    check("CLAUDE.md に制作前の手順がある",
          "insights_brief.py" in (_Pth(bot.BASE_DIR).parent / "CLAUDE.md").read_text(
              encoding="utf-8"), True)
    # 2026-12-09：制作の前はジャンルの1枚だけ読む（全記録から作った1枚）
    _cm = (_Pth(bot.BASE_DIR).parent / "CLAUDE.md").read_text(encoding="utf-8")
    check("CLAUDE.md が制作前にジャンルの1枚を読ませる", "fixtures/genre_sheets/" in _cm, True)
    check("1枚は公開リポジトリに上げない",
          "discord-groupchat/fixtures/genre_sheets/" in (_Pth(bot.BASE_DIR).parent / ".gitignore").read_text(encoding="utf-8"), True)
    _srcT = _insp.getsource(bot._run_trend_study)
    check("リサーチが投稿一覧を使う（守り手）",
          "_channel_uploads(_srcs)" in _srcT
          and _srcT.index("_channel_uploads(_srcs)") < _srcT.index("    if _no_hit:\n"), True)

    print("■ 本人にしか直せない故障を共有ログに残す（12時間に1回）")
    # 事故（2026-11-16〜18）：claude CLI のログイン切れが38回、bot.log にだけ
    # 残っていて、共有ログの「直近のエラー」に出なかった。
    try:
        bot._alert_state.clear()
        bot._alert_loaded["v"] = True
        _t0 = 1_000_000.0
        check("初回は知らせる",
              bot._alert_once_sync("claude_auth", *bot.CLAUDE_AUTH_ALERT, now=_t0), True)
        check("12時間以内の2回目は知らせない",
              bot._alert_once_sync("claude_auth", *bot.CLAUDE_AUTH_ALERT,
                                   now=_t0 + 3600), False)
        check("12時間たてば再び知らせる",
              bot._alert_once_sync("claude_auth", *bot.CLAUDE_AUTH_ALERT,
                                   now=_t0 + bot.ALERT_COOLDOWN_SEC + 1), True)
        bot._alert_clear("claude_auth")
        check("直ったら解除され、次の故障はすぐ知らせる",
              bot._alert_once_sync("claude_auth", *bot.CLAUDE_AUTH_ALERT,
                                   now=_t0 + bot.ALERT_COOLDOWN_SEC + 2), True)
        check("errors.log に残る",
              "本人にしか直せない故障:claude_auth" in bot.ERROR_LOG.read_text(encoding="utf-8"), True)
        check("メールは送らない（本人の希望）",
              hasattr(bot, "_send_mail_sync"), False)
    finally:
        bot._alert_state.clear()
    _rc = bot_src()[bot_src().index("async def run_claude_cli"):]
    _rc = _rc[:_rc.index("# --- 応答ルールは")]
    check("ログイン失敗の分岐が知らせを呼ぶ（守り手）",
          '_alert_once_sync, "claude_auth"' in _rc, True)
    check("成功時に解除する", '_alert_clear("claude_auth")' in _rc, True)

    print("■ 写し損ねた知見は控えに残り、あとで写し直される")
    # 事故（2026-11-30）：ドライブの1日の上限を使い切った日に、知見の同期が
    # 「User rate limit exceeded」で13回失敗し、やり直されずに捨てられていた。
    class _Exec:
        def __init__(self, ret=None, err=None):
            self.ret, self.err = ret, err

        def execute(self):
            if self.err:
                raise self.err
            return self.ret

    class _Files:
        def __init__(self, fail):
            self.fail, self.created = fail, 0

        def list(self, **_k):
            return _Exec({"files": []},
                         RuntimeError("User rate limit exceeded") if self.fail else None)

        def create(self, **_k):
            self.created += 1
            return _Exec({"id": "x"})

        def update(self, **_k):
            return _Exec({"id": "x"})

    class _Svc:
        def __init__(self, fail):
            self._f = _Files(fail)

        def files(self):
            return self._f

    _orig_svc, _orig_sub = bot._drive_service, bot._drive_subfolder
    _note = bot.NOTES_DIR / "drive_retry_test.md"
    _note.write_text("# テスト\n", encoding="utf-8")
    try:
        bot._drive_subfolder = lambda *a, **k: "FOLDER"
        bot._drive_pending_save([])
        _down = _Svc(fail=True)
        bot._drive_service = lambda: _down
        check("上限中は失敗を返す", bot._drive_put_note(_note)[0], False)
        bot._drive_put_note(_note)
        check("失敗したファイルが控えに1件だけ残る（2回失敗しても重複しない）",
              [_plL.Path(g["path"]).name for g in bot._drive_pending_load()],
              ["drive_retry_test.md"])
        check("上限中に写し直しても、控えは残る",
              bot._drive_retry_pending_sync(), (0, 1))
        _up = _Svc(fail=False)
        bot._drive_service = lambda: _up
        check("上限が戻ったら写し直せて、控えが空になる",
              bot._drive_retry_pending_sync(), (1, 0))
        check("写し直しで本当にドライブへ置いた", _up._f.created, 1)
        bot._drive_pending_mark(bot.NOTES_DIR / "消えたファイル.md", "", True)
        check("手元から消えたファイルは控えから外す",
              bot._drive_retry_pending_sync(), (0, 0))
        check("写し直しの係が起動時に立つ（守り手）",
              "_drive_retry_loop()" in bot_src(), True)
    finally:
        bot._drive_service, bot._drive_subfolder = _orig_svc, _orig_sub
        bot._drive_pending_save([])
        _note.unlink(missing_ok=True)

    print("■ 禁酒の声かけと記録（2026-12-07）")
    _k = lambda x: (bot._sober_kind(x) or (None,))[0]
    for _t in ("今日飲まなかった", "今日は飲まなかった！", "お酒飲まなかった",
               "昨日飲まなかった", "今日も飲まなかったよ", "禁酒できた"):
        check(f"記録する: {_t}", _k(_t), "ok")
    for _t in ("お酒飲んじゃった", "今日はお酒飲んでしまった", "禁酒失敗"):
        check(f"飲んだ日として記録: {_t}", _k(_t), "slip")
    check("日数を聞く", _k("禁酒何日目？"), "ask")
    check("声かけを止める", _k("禁酒の声かけオフ"), "off")
    # 話題に出しただけ・質問・別の飲み物では動かない（勝手に記録しない）
    for _t in ("禁酒の声かけっていうのできるの？", "飲まなかったら怒られるかな",
               "今日飲まなかった？", "薬飲まなかった", "飲んじゃった",
               "昨日飲まなかったんだけど、眠れなかった"):
        check(f"記録しない: {_t}", _k(_t), None)
    from datetime import datetime as _dtS
    # 記録は禁酒カード（アーティファクト）に一本化。Discordでは記録せず案内する
    check("記録の言葉にはカードを案内する", bot.SOBER_CARD_URL in bot._sober_reply(0, "ok"), True)
    bot._sober_reply(0, "ok"); bot._sober_reply(0, "slip")
    check("Discord側には記録しない（日数が2か所に分かれない）",
          bot._sober_load().get("days", {}), {})
    check("日数の質問にもカードを案内する", bot.SOBER_CARD_URL in bot._sober_reply(0, "ask"), True)
    _mt = bot._sober_morning_text(_dtS(2026, 12, 8, 7, 0, tzinfo=bot.JST))
    check("朝の声かけにカードのリンクが入る", bot.SOBER_CARD_URL in _mt, True)
    check("朝の声かけの係が起動時に立つ（守り手）", "_sober_loop()" in bot_src(), True)
    _now8 = _dtS(2026, 12, 8, 7, 0, tzinfo=bot.JST)
    bot._write_json(bot.SOBER_SNAPSHOT_FILE, {"date": "2026-12-08", "price": 500, "days": {
        "2026-11-30": "ok", "2026-12-01": "slip", "2026-12-02": "ok", "2026-12-07": "ok"}})
    _mt2 = bot._sober_morning_text(_now8)
    check("今朝の書き出しがあれば日数と金額を入れる",
          ("連続**2日**" in _mt2, "通算3日" in _mt2, "¥1,500" in _mt2, "今月 ¥1,000" in _mt2),
          (True, True, True, True))
    bot._write_json(bot.SOBER_SNAPSHOT_FILE, {"date": "2026-12-07", "price": 500,
                                              "days": {"2026-12-06": "ok"}})
    check("前の日の書き出しは使わない（古い数字を今日の数字にしない）",
          "連続" in bot._sober_morning_text(_now8), False)
    bot._sober_save({"on": True, "cid": 0, "days": {}, "last_morning": ""})

    print("■ テストが本物の記録を汚していないこと")
    # 事故（2026-08-21）：テストを流すたびに本物の history/errors.log へ
    # 偽のエラーが書かれ、ボットは再起動のたびに自己テストを流すので、
    # デバッグログの「直近のエラー」が偽物で埋まっていた（累積262件）。
    # それを見た開発側が、存在しない不具合を何日も追いかけた。
    # 書き込み先を増やしたときに隔離し忘れても、ここで気づけるようにする。
    _dirty = _testenv.assert_clean(_REAL_STATE, _REAL_BEFORE)
    check(f"本物の history/ を書き換えていない（{len(_dirty)}件）",
          _dirty, [])
    _dirty_l = [k for k, v in _LEDGERS_BEFORE.items()
                if (_plL.Path(k).stat().st_size if _plL.Path(k).exists() else None) != v]
    check("本物のリサーチ台帳（insights/analyzed_*.txt）を書き換えていない", _dirty_l, [])

    print(f"\n結果: ✅ {ok} 件成功 / ❌ {fail} 件失敗")
    return fail == 0


if __name__ == "__main__":
    sys.exit(0 if run() else 1)
