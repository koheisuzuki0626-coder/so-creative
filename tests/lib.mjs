/* テストの土台。結果の集計と、よく使う操作をまとめてある。
   これらは scratchpad ではなくリポジトリに置くこと。
   一時ディレクトリに置いていたぶんは消えて失われた。 */
export const state = { fail: 0, total: 0 };
export function check(name, ok, note = '') {
    state.total += 1;
    if (!ok) state.fail += 1;
    console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}${note ? '  ' + note : ''}`);
}
export function report() {
    console.log(state.fail ? `\nRESULT: ${state.fail} / ${state.total} 件 FAILED`
                           : `\nRESULT: ALL PASS (${state.total}件)`);
    process.exit(state.fail ? 1 : 0);
}
export const BASE = process.env.BASE || 'http://127.0.0.1:8899';
/* Playwright の場所。入っている場所は環境で違うので、在るものを探して使う。
   どれでも無いときは PW=/path/to/playwright/index.js で差し替える。
   ⚠️ 1か所に決め打ちしていた間（/opt/node22 だけ）、その環境が消えたあと
   「テストが1件も走らない」状態が続いた。落ちていたのではなく、走っていなかった。
   入れ直したときに自力で見つけられるよう、候補で持つ（先頭ほど優先）。
   足りなければ末尾に足す。入れ直しは npm i -g playwright && npx playwright install chromium */
import { existsSync } from 'node:fs';
const PW_CANDIDATES = [
    process.env.PW,
    '/opt/node22/lib/node_modules/playwright/index.js',
    '/opt/homebrew/lib/node_modules/playwright/index.js',   // mac・Homebrew の node
    '/usr/local/lib/node_modules/playwright/index.js',
].filter(Boolean);
export const PW = PW_CANDIDATES.find((p) => existsSync(p)) || PW_CANDIDATES[0];

/* 料金と工数のモデル。index.html のコメントと同じもの。
   ここを書き換えるときは index.html も必ず合わせること */
/* narrationAi は 0。AIナレーションは料金に含める（2026-09-17）。
   工数（1本 1.0h）はかかるので、時間単価はそのぶん下がる。下限は下の検査で見ている */
export const PRICE = { base: 120000, perExtra: 80000, narrationAi: 0, narrationHuman: 70000,
    /* AIナレーションは料金に含まれている。使わない（テロップのみ）なら返す。
       梅・竹だけ。松は人物ナレーションが込みで、これは秒単価に溶けているので対象外。
       3万にすると梅15秒×1本だけが ¥21,429/h（目標の93.2%）で下限を割る。
       2.75万でも95.2%しか残らないので、余白を見て2.5万にした（97.3%）。 */
    noNarration: 25000,
    /* 松の人物ナレーション1名も外せる（9/19）。index.html の PRICE と同じ値にすること。

       2026-10-14：¥25,000 → ¥70,000（本人の判断）。
       「人の声は1名 ¥70,000」で梅・竹の足す額とそろい、
       「松は込みなので、要らなければその ¥70,000 を引きます」で説明が一貫する。

       ⚠️ 代償：15〜30秒の短い尺で【松の時間単価が竹を下回る】（7通り／1,781通り中。
          最大 −6,708円/h ＠15秒×1本・なし）。本人は承知のうえで採った。
          下限 ¥20,000/h のほうは割らない（松の最低 ¥23,927/h）。
          tests/pricing.mjs が逆転する組み合わせを【一覧で固定】しているので、
          ここを動かすとそちらも合わせること。増えたら気づける。 */
    matsuToAi: 70000 };
/* 松で1本だけ、ナレーションも入れない場合の引き。手配ぶん＋その1本ぶんで、
   9/19 までの −¥50,000 と同じ額になる。別の定数にすると片方だけ動くので、出して使う */
export const matsuToNone = () => PRICE.matsuToAi + PRICE.noNarration;
/* 秒単価は段ごとに1つ（2026-10-14）。
   2026-10-13 に「合計の尺が長いほど下がる」3段の逓減を入れたが、
   お客様から見て分かりにくかった（見積書に段が2行出る／「60秒いくら？」に
   暗算が要る）。本人の判断で1つに戻した。

   相場に合わせるのに必要だった「短尺を下げる」は、**基本料金を下げる**ことで
   達成している（¥180,000 → ¥120,000）。秒単価は改定前のまま動かしていない。
   こうすると固定費が全体から引かれるので、短い尺ほど効き（15秒 −25%）、
   長い尺ほど効かない（5分 −4%）。逓減を入れなくても、短尺だけを大きく
   下げられる。

   ⚠️ 秒単価を上げて基本料金を下げる形にしてはいけない。1本では値上がりが
   無くても、複数本×長尺で上がる（実測：秒単価+200・基本¥119,000 にすると
   9,717通りのうち 4,374件が改定前より高くなった）。
   秒単価は据え置き、下げるのは基本料金と本数加算だけ。 */
export const TIERS = [
    { id: 'ume',   label: '梅', perSec: 4000, hours: 1.0,  narration: false },
    { id: 'take',  label: '竹', perSec: 5400, hours: 1.22, narration: false },
    { id: 'matsu', label: '松', perSec: 8000, hours: 1.36, narration: true },
];
/* 尺ぶんの料金（割引前）。**本ごとではなく合計秒数**にかかる。長尺割引は下の longDiscount で本ごとに引く */
export const secFee = (t, sec) => t.perSec * sec;
/* 表に載せる「1本・ナレーションの増減なし」の値段。
   ジャンルページの料金表や index.html の表はこれ。
   2026-12-11 から長尺割引【後】の額（60秒を超えた分の尺代は半額）。
   割引前の額はサイトに出さないので、表の検査は全部これで見る */
export const listPrice = (t, sec) => PRICE.base + secFee(t, sec) - longDiscount(t, [sec]);
export const LENGTHS = [15, 30, 45, 60, 90, 120, 180, 300];
/* 9/22 まで：「合計の尺」を「本数」で割る形だったので、1本が短くなりすぎないよう
   本数に上限を置いていた（countCap）。いまは本ごとに尺を選ぶので、
   1本あたりは必ず15秒以上になり、上限そのものが要らない。
   代わりに「合計 sec 秒を最大で何本に割れるか」を使う */
export const maxPieces = (sec) => Math.min(6, Math.floor(sec / LENGTHS[0]));
/* 到達できる (合計秒数, 本数) の全部。1〜6本、各本 LENGTHS のどれか。
   下限の検査はこの集合で回す（LENGTHS だけを見ると 45=15+30 のような合計を見落とす） */
/* ナレーションも本ごとに選べるので、金額を決めるのは
   (合計秒数, 本数, なしの本数, 人物を使うか) の4つ。その全部を返す */
export function reachableNar() {
    const out = [];
    for (const { sec, n } of reachable()) {
        for (let nNone = 0; nNone <= n; nNone += 1) {
            for (const hasHuman of [true, false]) {
                if (nNone === n && hasHuman) continue;   // 全部なしなら人物はいない
                const modes = [...Array(nNone).fill('none'),
                    ...Array(n - nNone).fill(hasHuman ? 'human' : 'ai')];
                out.push({ sec, n, nNone, hasHuman, modes });
            }
        }
    }
    return out;
}
export function reachable() {
    const out = [];
    for (let n = 1; n <= 6; n += 1) {
        const seen = new Set();
        const rec = (i, sum) => {
            if (i === n) { seen.add(sum); return; }
            for (const l of LENGTHS) rec(i + 1, sum + l);
        };
        rec(0, 0);
        for (const sec of seen) out.push({ sec, n });
    }
    return out;
}
/* nar … 'none' | 'ai' | 'human'。松は human が込み。
   2026-09-17 に2段階の変更をした。

   1. 「1本 ¥30,000」（合成音声の前提）→「1名 ¥70,000〜」（人のナレーター）。
      合成音声の日本語が使えなかったため（4エンジン×9声を試して不採用。
      `成果物/サンプル映像/工数記録_サンプル映像03_05_07.md`）
   2. AIナレーションと人物ナレーションを**選べる**ようにし、
      AIナレーションは料金に含めた（追加料金なし）

   **AIナレーションは料金に含める**（追加料金なし）。合成音声なので原価がほぼゼロで、
   かかるのは原稿・声の選定・配置の 1.0h だけ。ここを有料にすると
   「声を入れたいだけ」の相談を落とす。
   **人物ナレーションは 1名 ¥70,000〜。**本数では増えない（1人が同じ収録で
   複数本を読んでも手配は1回で、費用もほぼ変わらない）。声を2人使うなら別途見積り。

   **工数はどちらも 1本 1.0h。**原稿と配置は本数ぶん要るので、AI でも人でも同じ。
   人物の ¥70,000 のうち大半はナレーターへの外注費で、これは工数ではなく原価。 */
/* 9/22：ナレーションを本ごとに選べるようにしたので、モードの配列で受ける。
   決め方は2つだけ。

   1. **人物ナレーション（1名の手配）は、1本でも使えば ¥70,000。**本数では増えない。
      1人が同じ収録で複数本を読んでも手配は1回で、費用もほぼ変わらないため。
      松は秒単価に1名ぶんが溶けているので ¥0。どの本にも人の声を入れないなら、
      その手配ぶん（¥25,000）を返す。
   2. **ナレーションを入れない本は、1本につき ¥25,000 を引く。**
      AIナレーションは料金に含まれている（＝入れない本はそのぶん 工数 が要らない）。

   1本だけのときは、9/19 までと同じ額になる（梅 なし −25,000 / 人物 +70,000、
   松 AI −25,000 / なし −50,000）。 */
export const narFee = (t, modes) => {
    const hasHuman = modes.includes('human');
    const nNone = modes.filter((m) => m === 'none').length;
    return (t.narration ? (hasHuman ? 0 : -PRICE.matsuToAi)
        : (hasHuman ? PRICE.narrationHuman : 0))
        - PRICE.noNarration * nNone;
};
/* 原稿・声の選定・配置は1本 1.0h。ナレーションを入れない本は 0。
   松の秒単価にはナレーション1本ぶんの 1.0h が入っているので、
   人物を使う松は1本ぶん差し引く（ここを引かないと 60秒松の 15.2h が動く） */
export const narTracks = (t, modes) =>
    modes.filter((m) => m !== 'none').length - (t.narration && modes.includes('human') ? 1 : 0);
/* 同じモードを本数ぶん並べた配列。4引数の呼び出しはこれを通す */
export const sameModes = (n, nar) => Array.from({ length: n }, () => nar);

/* 既定は 'ai'。計算機の初期状態（AIナレーション）と揃える。
   ここを 'none' にすると差し引きが既定になり、
   4引数を省いた検査が計算機の表示と食い違う */
export const priceModes = (t, sec, modes) =>
    PRICE.base + secFee(t, sec) + PRICE.perExtra * (modes.length - 1) + narFee(t, modes);
/* ---- 長尺割引（2026-12-11・本人の決定） ----
   60秒を超える動画は、【1本ごとに】60秒を超えた分の尺代を半額にする。
     長尺割引 ＝ Σ max(0, その本の秒数 − 60) × 秒単価 × 0.5
     支払う額 ＝ 式（上の priceModes）− 長尺割引
   合計秒数では判定しない（30秒×4本＝合計120秒には付かない）。
   60秒以下の本だけなら、支払う額は式のまま。
   式（定価）そのものは変えていない。priceModes / hoursModes は式のまま。
   ⚠️ サイトには【割引後の額】だけを出す。割引前を打ち消し線や「通常価格」として
      並べない（二重価格表示に見えるため）。 */
export const LONG = { over: 60, rate: 0.5 };
export const longDiscount = (t, lens) =>
    lens.reduce((a, l) => a + Math.max(0, l - LONG.over), 0) * t.perSec * LONG.rate;
/* (合計秒数, 本数) から、計算機の pick() と同じ割り方の尺の配列を出す */
export const lensOf = (sec, n = 1) => (n === 1 ? [sec] : splitSec(sec, n));
const sumLens = (lens) => lens.reduce((a, b) => a + b, 0);
/* 本ごとの尺 lens と、本ごとのナレーション modes から、支払う額 */
export const payModes = (t, lens, modes) =>
    priceModes(t, sumLens(lens), modes) - longDiscount(t, lens);
/* 初回割引（assets/pricing.js の PROMO）。長尺割引とは重ねない。
   20% は割引前の式にかけ、長尺割引後の額と比べて安いほう */
export const PROMO_RATE = 0.2;
export const promoPay = (t, lens, modes) =>
    Math.min(payModes(t, lens, modes), Math.round(priceModes(t, sumLens(lens), modes) * (1 - PROMO_RATE)));
/* 式の額（割引前）。採算（時間単価の下限）の検査はこちらで見る */
export const basePrice = (t, sec, n, nar = 'ai') => priceModes(t, sec, sameModes(n, nar));
/* 支払う額。sec 秒を n 本に、計算機の pick() と同じ割り方で割ったもの。
   長尺割引は本ごとに効くので、割り方が違えば額も違う（30秒×4本 と 120秒×1本） */
export const price = (t, sec, n, nar = 'ai') => payModes(t, lensOf(sec, n), sameModes(n, nar));
/* 工数モデル（2026-09-16 に実測へ合わせた）。
     工数 = 3.0h + 0.15h × 倍率 × 秒数 + 1.5h × (本数−1) + 1.0h × ナレーション本数
   実測（下の MEASURED）に、実案件の打合せ・素材待ち・要件の揺れぶんとして
   約1.5倍の安全率をかけてある。60秒の松で 15.2h（実測 10.5h）。
   段の倍率 1.0 / 1.22 / 1.36 は工程別の実測から:
     竹 ＝ 梅 ＋ キャラクターシート 1.0h ＋ 修正1回 0.6h
     松 ＝ 竹 ＋ ナレーション 1.0h（修正は竹と同じ3回）
   ナレーションの工数は実測 1.0h（原稿・声の選定・配置）で、AI でも人でも同じ。
   人の ¥70,000 は大半がナレーターへの外注費なので、
   **この 1.0h で割った値は自分の時間単価ではない。**
   価格の倍率（1.0 / 1.4 / 1.9）は据え置きなので、上の段ほど時間単価が高い。
   index.html の HOURS / TIERS[].hours と同じ値にすること */
export const HOURS = { base: 3.0, perSec: 0.15, perExtra: 1.5, narration: 1.0 };
export const hoursModes = (t, sec, modes) =>
    HOURS.base + HOURS.perSec * t.hours * sec + HOURS.perExtra * (modes.length - 1)
    + HOURS.narration * narTracks(t, modes);
export const hours = (t, sec, n, nar = 'ai') => hoursModes(t, sec, sameModes(n, nar));
/* 納期（2026-11-25・本人と決めた式）。工程ごとに営業日を足して、5で割って週にする。
     構成案     こちら1日 ＋ お客様のご確認3日
     絵コンテ   こちら1日 ＋ お客様のご確認3日
     制作       （工数 − 構成案ぶん1h）÷ 1日5h を切り上げ（最低1日）
     編集チェック × 上限の回数（梅2・竹3・松3）
                1回 ＝ お客様のご確認3日 ＋ 修正（合計90秒までは1日、それより長いと2日）
     納品       1日
   以前は「工数 ÷ 週25h ＋ 確認1週（最低2週）」で、お客様のご確認を待つ日数が
   1週ぶんしか入っておらず、ほぼすべてが「約2週間」になっていた。
   rounds を渡すと修正の回数を変えられる（「最短」は梅・15秒・修正なしで出す） */
export const LEAD = { plan: 1, conte: 1, review: 3, dayHours: 5, deliver: 1, fixShort: 1, fixLong: 2, longOver: 90 };
export const revisions = (t) => (t.id === 'ume' ? 2 : 3);
export const leadDays = (t, sec, nar = 'ai', n = 1, rounds = revisions(t)) => {
    const make = Math.max(1, Math.ceil((hoursModes(t, sec, sameModes(n, nar)) - 1) / LEAD.dayHours - 1e-9));
    const fix = sec > LEAD.longOver ? LEAD.fixLong : LEAD.fixShort;
    return LEAD.plan + LEAD.conte + make + rounds * fix + LEAD.deliver + LEAD.review * (2 + rounds);
};
export const leadWeeks = (t, sec, nar = 'ai', n = 1, rounds) =>
    Math.round(leadDays(t, sec, nar, n, rounds) / 5);
/* 「最短」：梅・15秒で、編集チェックの修正なしで済んだ場合（11営業日）。2026-11-25 に本人が決定 */
export const FASTEST_WEEKS = Math.round(leadDays(TIERS[0], 15, 'ai', 1, 0) / 5);
/* 目標の時間単価。以前の ¥14,900 は「60秒の松が32h かかる」という重いモデルからの
   逆算だった。モデルを実測に合わせた結果 ¥23,000/h まで上がったが、
   2026-10-13 の料金改定（短尺と長尺の値下げ）に合わせて本人の判断で ¥20,000 にした。
   9,717通り（尺 × 段3 × 本数1〜6 × ナレーション）の最低は ¥20,478/h
   （梅・1800秒・6本・ナレーションなし）。 */
export const RATE = 20000;

/* 実測値（2026-09-13〜15・営業ロープレ1件）。
   架空クライアントのため、素材待ち・返信待ち・要件の揺れが入っていない。
   実案件で測り直すまでは下限の目安として扱う。

   ここに入れていない実測がある（2026-09-17・サンプル映像 02/04 の15秒×2本、
   成果物/サンプル映像/工数記録_サンプル映像02_04.md）。
   経過2.6h・修正の往復12回で、モデルの 6.8h（15秒2本・梅）より軽く出ているが、
   **物差しが違うのでこの配列には入れない**：
     - 指示を出す側と手を動かす側が分かれた数字で、上の 11.5h（人が手を動かした時間）
       とは比較できない
     - テロップのPNG生成・BGMとSEの合成・ffmpeg の組み立てまで含んでおり、
       人が手作業でやる前提のモデルとは前提が違う
     - 自社サンプルなので判断基準が自分の好みになり、往復が12回（上は4回）に膨らんだ
   モデルを下げる根拠として使うなら、実案件で人が手を動かして測り直すこと。 */
export const MEASURED = [
    /* 2026-09-15 に工程別で実測。合計11.5h の内訳は
       構成1.0 / キャラシート1.0 / 生成・選別3.0 / つなぎ2.0 /
       ナレーション1.0 / 15秒版1.0 / 修正4往復2.5。
       本編ぶんは 15秒版の1.0h を除いた 10.5h として扱う。
       （修正4往復は現行の松の上限3回より1回多い。上限どおりなら 9.9h） */
    { label: '本編',   sec: 59, tier: 'matsu', workHours: 10.5 },
    { label: '追加尺', sec: 15, tier: 'matsu', workHours: 1 },
];
/* 修正1往復あたりの実測。モデルの係数 0.62h とほぼ一致した唯一の項目 */
export const REVISION_HOURS = 0.625;
/* クレジット原価の実測（Seedance 2.5 1080p 5秒＝45cr、採用率35%）。
   納品物 2,462cr ÷ 74秒（本編59秒＋展示会用15秒）＝ 33cr/秒。本編の尺だけで割ると 41cr/秒 で、
   ここは安全側の 41 を使う。追加購入単価 $0.0475〜0.05/cr × ¥154 ≒ ¥310/秒 */
export const CREDITS_PER_SEC = 41;

export async function open(pw, { width = 1280, height = 900, mobile = false, page: file = 'index.html' } = {}) {
    const { mockFonts, mockYtimg } = await import('./route.mjs');
    const ctx = { viewport: { width, height }, deviceScaleFactor: mobile ? 3 : 1 };
    if (mobile) { ctx.isMobile = true; ctx.hasTouch = true; }
    const p = await pw.newPage(ctx);
    const errors = [];
    p.on('pageerror', (e) => errors.push(String(e)));
    await mockFonts(p); await mockYtimg(p);
    /* ⚠️ networkidle では待たない（2026-12-01）。ヒーロー映像を高画質（約11MB）にしたら、
       ブラウザが映像を少しずつ読み続けるので通信が終わらず、全スイートが入口で止まった。
       11/29 に「重くしたら止まった」ので画質を落とした件の正体もこれ（サイトは壊れていない）。
       映像・音声【以外】の通信が 500ms 途切れたら読み込み完了とみなす。 */
    const inflight = new Set();
    const isMedia = (r) => r.resourceType() === 'media' || /\.(mp4|webm)(\?|$)/.test(r.url());
    p.on('request', (r) => { if (!isMedia(r)) inflight.add(r); });
    const done = (r) => inflight.delete(r);
    p.on('requestfinished', done); p.on('requestfailed', done);
    await p.goto(`${BASE}/${file}`, { waitUntil: 'load' });
    for (let quiet = 0, t = 0; quiet < 500 && t < 15000; t += 50) {
        await p.waitForTimeout(50);
        quiet = inflight.size ? 0 : quiet + 50;
    }
    await p.evaluate(() => document.fonts.ready);
    await p.waitForTimeout(500);
    p.__errors = errors;
    return p;
}
/* 9/22 から、尺は本ごとに選ぶ形になった（合計の尺を本数で割る形ではない）。
   pick(sec, n) の意味は前と同じ「合計 sec 秒を n 本」なので、
   選択肢の尺だけで合計 sec になる組み合わせをここで探して入れる。
   2026-12-11 から長尺割引が本ごとに効くので、割り方で金額が変わる。
   期待値の price(t, sec, n) は lensOf() で同じ割り方を使っている */
export function splitSec(sec, n) {
    const memo = new Map();
    const go = (left, k) => {
        if (k === 0) return left === 0 ? [] : null;
        const key = `${left},${k}`;
        if (memo.has(key)) return memo.get(key);
        let out = null;
        for (const l of LENGTHS) {
            if (l > left) break;
            const rest = go(left - l, k - 1);
            if (rest) { out = [l, ...rest]; break; }
        }
        memo.set(key, out);
        return out;
    };
    const got = go(sec, n);
    if (!got) throw new Error(`${sec}秒 を ${n}本 に割れない（選べる尺: ${LENGTHS.join()}）`);
    return got;
}
export const setLens = async (p, parts) => {
    await p.locator(`#calc-cnt .calc-opt[data-count="${parts.length}"]`).click();
    for (const [i, sec] of parts.entries()) {
        await p.locator(`#calc-len select[data-kind="len"][data-row="${i}"]`).selectOption(String(sec));
    }
};
/* ナレーションも本ごとに選ぶ（9/22）。i 本目だけ、または全部まとめて */
export const setNar = async (p, i, mode) =>
    p.locator(`#calc-len select[data-kind="nar"][data-row="${i}"]`).selectOption(mode);
export const setNarAll = async (p, mode) => {
    const n = await p.locator('#calc-len select[data-kind="nar"]').count();
    for (let i = 0; i < n; i += 1) await setNar(p, i, mode);
};
export const narOf = async (p, i) =>
    p.locator(`#calc-len select[data-kind="nar"][data-row="${i}"]`).inputValue();
export const pick = async (p, tier, sec, n = 1) => {
    await p.locator(`#calc-tier .calc-opt[data-tier="${tier}"]`).click();
    await setLens(p, splitSec(sec, n));
    await p.waitForTimeout(60);
    return Number((await p.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
};
