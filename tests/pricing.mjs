/* 料金シミュレーター。
   「お客様にどの組み合わせを選ばせても採算が崩れない」ことの担保がここ。
   金額・工数のどれかを動かしたら必ずこれを通すこと。 */
import { check, report, PW, open, pick, setLens, splitSec, setNar, setNarAll, narOf, matsuToNone, priceModes, hoursModes, leadDays, narFee, reachableNar, reachable, maxPieces, PRICE, HOURS, TIERS, LENGTHS, price, hours, leadWeeks, RATE, MEASURED, REVISION_HOURS, CREDITS_PER_SEC, secFee, listPrice,
    basePrice, payModes, promoPay, longDiscount, LONG, sameModes } from './lib.mjs';
import { readdirSync } from 'node:fs';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
const ROOT = fileURLToPath(new URL('..', import.meta.url)).replace(/\/$/, '');
const HOURS_NARRATION = () => HOURS.narration;
const pwmod = (await import(PW)).default;

const browser = await pwmod.chromium.launch();
// 計算機は 2026-09-23 に pricing.html へ移した。
// 料金で検索して来た人が最初に着くのがこのページで、二重に持つと式が食い違うため。
const page = await open(browser, { page: 'pricing.html' });
await page.locator('#plans').scrollIntoViewIfNeeded();
await page.waitForTimeout(700);

/* ---- 選択肢の構成 ---- */
check('仕上げの段が3つ', (await page.locator('#calc-tier .calc-opt').count()) === 3);
/* 2026-09-25：pricing.js を2回読んでいるページがあり、同じ器が2回組み立てられて
   選択肢が二重に生えた。器に印を付けて二度目は何もしないようにしてある。
   ここでは「2回呼んでも増えない」ことそのものを見る */
check('二度組み立てても選択肢が増えない', await (async () => {
    const before = await page.locator('#calc-tier .calc-opt').count()
        + await page.locator('#calc-cnt .calc-opt').count();
    await page.addScriptTag({ url: '/assets/pricing.js' });
    await page.waitForTimeout(300);
    const after = await page.locator('#calc-tier .calc-opt').count()
        + await page.locator('#calc-cnt .calc-opt').count();
    return before === after;
})());
/* 9/30 から選択肢の2行目に出せる人数が入る（.calc-opt-s）。名前は1行目だけで見る */
check('段の名前が梅竹松',
    (await page.locator('#calc-tier .calc-opt-t').evaluateAll((els) => els.map((e) => e.firstChild.textContent))).join('|') === '梅 標準|竹 上|松 特上');
/* 9/22 から尺は本ごとに選ぶ（select）。1本のときは行が1つだけ出る */
check('本ごとの尺の行が本数ぶん出る', (await page.locator('#calc-len .calc-len-row').count()) === 1);
check('尺が8つ', (await page.locator('#calc-len select[data-kind="len"][data-row="0"] option').count()) === LENGTHS.length);
check('本数が6つ', (await page.locator('#calc-cnt .calc-opt').count()) === 6);
/* 初期は AI。AIは料金に含むので、これが素の状態。
   'none' を初期にすると表示額が差し引き後になり、「AIは込み」と
   言いながら AI を選ぶと上がる見え方になる。
   段を触る前に見る（松を選ぶと human に固定されるため） */
check('初期表示はAIナレーション', (await narOf(page, 0)) === 'ai');
/* 9/22：ナレーションを本ごとの行に入れたので、手順は3つになった */
check('操作の順番を番号で示している',
    (await page.locator('.calc-step').allInnerTexts()).join('') === '123');
/* 段・本数・ナレーションはラジオ（丸が見えることで「選ぶところ」だと分かる）。
   尺だけは select。6本 × 8つの尺を丸で並べると48個になり、画面の大半を占めてしまう */
check('実物のラジオで組んである',
    (await page.locator('.calc input[type="radio"]').count()) === 3 + 6);
check('尺の行に名前がついている（読み上げ用）',
    (await page.locator('#calc-len select[data-kind="len"][data-row="0"]').getAttribute('aria-label')) === '1本目の尺'
    && (await page.locator('#calc-len select[data-kind="nar"][data-row="0"]').getAttribute('aria-label')) === '1本目のナレーション'
    /* 9/24：計算機を何台でも置けるようにしたので、行の id に台ごとの印が入った
       （#calc-len-name-0 → #calc-len-name-c0-0）。id ではなく並びで引く */
    && (await page.locator('#calc-len .calc-len-row[data-row="0"] > span').first().innerText()) === '1本目');

/* ---- 段の説明は客先向けの言葉か ---- */
for (const [t, must, use, rev] of [['ume', '主な登場人物は1人まで', 'SNS', 2], ['take', '主な登場人物は2人まで', '採用', 3], ['matsu', '人物ナレーション込み（1名', '大きな画面', 3]]) {
    await page.locator(`#calc-tier .calc-opt[data-tier="${t}"]`).click();
    const h = await page.locator('#calc-tier-hint').innerText();
    check(`${t} の中身が納品物の言葉で出る`, h.includes(must) && /納品/.test(h), h.slice(0, 34));
    check(`${t} の向いている用途が出る`, h.includes('向いている用途') && h.includes(use));
    check(`${t} の修正回数が出る（${rev}回）`, h.includes(`修正${rev}回まで`), (h.match(/修正\d回まで/) || [''])[0]);
    /* 4K は売り文句にしない（中身は1080pの引き伸ばしなので）。FAQ にだけ正直に書く */
    check(`${t} は 1080p 納品と書いてある`, /1080p（フルHD）で納品/.test(h));
    check(`${t} の説明に 4K を出していない`, !/4K/.test(h));
    /* 9/22：ナレーションは本ごとに選べる。入れない本ぶんだけ引くことと、
       人物は何本に入れても1名ぶんであることが、段の説明から読めること */
    check(`${t} のナレーションの扱いが出る`, t === 'matsu'
        ? /人物ナレーション込み（1名/.test(h) && /本ごとに選べます/.test(h)
        : /本ごとに選べます。入れない本は1本につき −¥25,000/.test(h)
            && /何本に入れても1名ぶん/.test(h));
}
const plansText = await page.locator('#plans').innerText();
check('生成回数など内部の手順を出していない',
    !/カットにつき|回まで生成|回以上生成/.test(plansText));
/* 実証で使えないと分かったものを売り文句に残していないか */
check('落とした仕様が段の説明に残っていない',
    !/ちらつき|正方形|3形式|2形式|720p|4K/.test(plansText), plansText.slice(0, 40));
check('修正回数が5回に戻っていない', !/5回/.test(plansText));

/* ---- ナレーションの選択（なし／AI音声／人が読む の3択） ---- */
check('ナレーションが3択', (await page.locator('#calc-len select[data-kind="nar"][data-row="0"] option').count()) === 3);
/* AI音声を売るなら、合成音声だと分かる書き方にしておく。
   4エンジン×9声を試して不採用にしたものを、期待値を伏せて売らないため */
check('AIナレーションが合成音声だと分かる書き方になっている',
    /合成音声なので機械の声だと分かる/.test(await page.locator('.calc-why').innerText()));
check('AIナレーションが追加料金なしだと分かる',
    /AIナレーション 追加料金なし/.test(await page.locator('.calc-why').innerText()));
check('使わないと差し引かれることが書いてある',
    /ナレーションは1本ごとに選べます。入れない本は1本につき ¥25,000 を差し引きます/
        .test(await page.locator('.calc-why').innerText()));
await page.locator('#calc-tier .calc-opt[data-tier="matsu"]').click();
/* 9/19 に、松でもナレーションを選べるようにした。以前は human に固定していて、
   人物ナレーションが要らない案件で松を選べなかった。既定は human のまま */
check('松でもナレーションを選べる',
    !(await page.locator('#calc-len select[data-kind="nar"][data-row="0"]').isDisabled())
    && (await narOf(page, 0)) === 'human');
check('松はナレーションが込み（¥0）',
    /人物（松に人の声1名込み）/.test(await page.locator('#calc-nar-dt').innerText())
    && (await page.locator('#calc-narfee').innerText()) === '¥0',
    await page.locator('#calc-nar-dt').innerText());
await page.locator('#calc-cnt .calc-opt[data-count="2"]').click();
check('松は本数が増えてもナレーション料は¥0のまま',
    (await page.locator('#calc-narfee').innerText()) === '¥0');
await page.locator('#calc-cnt .calc-opt[data-count="1"]').click();
await page.locator('#calc-tier .calc-opt[data-tier="ume"]').click();
check('梅では3択すべて選べる',
    (await page.locator('#calc-len select[data-kind="nar"][data-row="0"] option').allInnerTexts())
        .join('|') === 'ナレーションなし|AIナレーション|人物ナレーション');
/* AIは料金に含む（¥0）。人物だけ加算される。違いを画面で確かめる */
await setNarAll(page, 'ai');
await page.locator('#calc-cnt .calc-opt[data-count="2"]').click();
check('AIナレーションは追加料金なし（内訳が ¥0）',
    (await page.locator('#calc-narfee').innerText()) === '¥0'
    && /料金に含まれます/.test(await page.locator('#calc-nar-dt').innerText())
    && Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, '')) === price(TIERS[0], 60, 2, 'ai')
    && !/〜/.test(await page.locator('#calc-total').innerText()));
/* AIを込みにした以上、使わない案件から同じ額は取らない。
   松は人物ナレーションが込みなので対象外 */
await setNarAll(page, 'none');
/* 9/22：入れない本1本につき引くので、2本なら2本ぶん */
check('ナレーションなしは差し引きが内訳に出る',
    (await page.locator('#calc-narfee').innerText()) === `−¥${(PRICE.noNarration * 2).toLocaleString('ja-JP')}`
    && /差し引き/.test(await page.locator('#calc-nar-dt').innerText())
    && Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, '')) === price(TIERS[0], 60, 2, 'none'));
check('差し引きは AI を選ぶより安い（本数ぶん引く）',
    price(TIERS[0], 60, 2, 'none') === price(TIERS[0], 60, 2, 'ai') - PRICE.noNarration * 2);
/* 松の人物ぶんを返す額。¥70,000 をそのまま返すと 15秒×1本で下限を割るので、
   いちばん短い尺でも持つ額（AI -2.5万／なし -5万）にしてある */
check('松をAIに替えると人物ぶんが引かれる',
    price(TIERS[2], 30, 2, 'ai') === price(TIERS[2], 30, 2, 'human') - PRICE.matsuToAi);
/* 松は「人物の手配ぶん」と「入れない本のぶん」の両方が引かれる。
   1本だけのときは 9/19 までと同じ −¥50,000 になる */
check('松でナレーションを使わないとさらに引かれる',
    price(TIERS[2], 30, 1, 'none') === price(TIERS[2], 30, 1, 'human') - matsuToNone()
    && price(TIERS[2], 30, 2, 'none')
        === price(TIERS[2], 30, 2, 'human') - PRICE.matsuToAi - PRICE.noNarration * 2);
{
    /* 引いたあとでも、どの組み合わせも時間単価の下限を割らないこと。
       ここが割ると「松を選ぶほど損」になる */
    const bad = [];
    for (const { sec, n } of reachable()) {
        for (const nar of ['human', 'ai', 'none']) {
            /* 採算は式（割引前）で見る。長尺割引後の下限は「長尺割引」の節で別に見る */
            const r = basePrice(TIERS[2], sec, n, nar) / hours(TIERS[2], sec, n, nar);
            if (r < RATE * 0.95) bad.push(`${sec}秒×${n}本/${nar}: ¥${Math.round(r)}`);
        }
    }
    check('松はナレーションを外しても下限を割らない', bad.length === 0, bad.slice(0, 3).join(','));
}
await setNarAll(page, 'ai');
await setNarAll(page, 'human');
check('人物ナレーションは本数で増えず「〜」が付く',
    (await page.locator('#calc-narfee').innerText()) === `¥${PRICE.narrationHuman.toLocaleString('ja-JP')}〜`
    && Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, '')) === price(TIERS[0], 60, 2, 'human')
    && /〜/.test(await page.locator('#calc-total').innerText()));
await setNarAll(page, 'none');
await page.locator('#calc-cnt .calc-opt[data-count="1"]').click();


/* ---- 全組み合わせの金額・上限・時間単価 ---- */
const wrong = [], capBad = [], rates = [], leadBad = [];
for (const t of TIERS) {
    await page.locator(`#calc-tier .calc-opt[data-tier="${t.id}"]`).click();
    for (const sec of LENGTHS) {
        /* 本ごとに尺を選ぶ形になったので、合計 sec 秒を n 本に割って入れる。
           1本あたり15秒を下回らない割り方が無い組み合わせは飛ばす */
        for (let n = 1; n <= 6; n += 1) {
            if (await page.locator(`#calc-cnt input[data-count="${n}"]`).isDisabled()) {
                capBad.push(`${t.label}${sec}秒/${n}本 が選べない`);
            }
        }
        const cap = Math.min(6, Math.floor(sec / LENGTHS[0]));
        for (let n = 1; n <= cap; n += 1) {
            await setLens(page, splitSec(sec, n));
            for (const nar of (t.narration ? ['human'] : ['none', 'ai', 'human'])) {
                if (!t.narration) await setNarAll(page, nar);
                const shown = Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
                const want = price(t, sec, n, nar);
                const c = `${t.label}${sec}秒×${n}本/${nar}`;
                if (shown !== want) wrong.push(`${c}: ${shown}≠${want}`);
                /* 時間単価は式（長尺割引前）の額で見る。割引後の下限は「長尺割引」の節で見る */
                rates.push({ c, nar, rate: basePrice(t, sec, n, nar) / hours(t, sec, n, nar) });
            }
            if (!t.narration) await setNarAll(page, 'ai');
        }
        await setLens(page, [sec]);
        const lead = await page.locator('#calc-lead-v').innerText();
        const wantLead = `約${leadWeeks(t, sec)}週間`;
        if (lead !== wantLead) leadBad.push(`${t.label}${sec}秒: ${lead}≠${wantLead}`);
    }
}
check('表示金額が計算式と一致する', wrong.length === 0, JSON.stringify(wrong.slice(0, 3)));
check('本数の上限が尺に応じて効く', capBad.length === 0, JSON.stringify(capBad.slice(0, 3)));
check('納期が工数から出た値と一致する', leadBad.length === 0, JSON.stringify(leadBad.slice(0, 3)));

/* かつては「どの組み合わせでも時間単価が一定」を検証していたが、
   段の特典を「人が出るか／声が入るか」に絞ったことで工数の伸びが価格より
   緩くなり、一定にはならなくなった。守るべきはもともと一定であることではなく
   「目標を割らないこと」なので、不変条件をそちらに変えた。 */
const lo = rates.slice().sort((a, b) => a.rate - b.rate)[0];
const hi = rates.slice().sort((a, b) => b.rate - a.rate)[0];
/* 基本料金と本数料金は工数に比例しないので、端の組み合わせで数%ぶれる。
   問題なのは「大きく割ること」なので、下側だけ5%の幅を持たせる */
check(`どの組み合わせでも時間単価が ¥${RATE} の95%を下回らない`, lo.rate >= RATE * 0.95,
    `最低 ${lo.c} ¥${Math.round(lo.rate)}/h（目標比 ${(lo.rate / RATE * 100).toFixed(1)}%） / ${rates.length}通り`);
check('時間単価が現実離れしていない（計算式の壊れ検知）', hi.rate <= RATE * 3,
    `最高 ${hi.c} ¥${Math.round(hi.rate)}/h`);

/* 上位の段ほど儲からない、という並びになっていないか。
   以前これが起きていて（松がいちばん薄い）、特典を組み直す理由になった */
const byTier = TIERS.map((t) => {
    const rs = rates.filter((r) => r.c.startsWith(t.label)).map((r) => r.rate);
    return { label: t.label, avg: rs.reduce((a, b) => a + b, 0) / rs.length };
});
/* 誤差ではなく「実質的に逆転している」ことだけを拾いたいので 2% の幅を持たせる */
check('上の段ほど時間単価が実質的に下がらない',
    byTier.every((x, i) => i === 0 || x.avg >= byTier[i - 1].avg * 0.98),
    byTier.map((x) => `${x.label} ¥${Math.round(x.avg)}`).join(' / '));

/* 同じ注文（尺・本数・ナレーションの付け方）で段だけを上げたとき、時間単価が
   下がる組み合わせが1つも無いこと（2026-09-29）。上の平均の比較では端の逆転を拾えない。
   実際、竹が ¥4,900 のときは松の15秒・ナレーションなしが竹より1時間あたり ¥1,047 低かった
   （松はナレーションを外すと ¥50,000 返すため）。竹を ¥4,050 まで下げる案は、
   竹がどの尺でも梅を下回るので取らなかった。¥4,400 で両方の段差が正になる。
   人に読んでもらうナレーションは除く。足す ¥70,000 が段に関係なく同じなので、
   短い尺では段の差を薄める（15〜30秒で竹が梅を約 ¥500 下回る。旧 record.html に記載していた。2026-11-23 にリポジトリ外へ移した） */
/* 2026-10-14：松の「人物→AI」の返しを ¥25,000 → ¥70,000 にした（本人の判断）。
   「人の声は1名 ¥70,000」で梅・竹の足す額とそろえるため。
   代償として、短い尺で松が竹を下回る組み合わせが【7通り】出る。
   消すのではなく【一覧で固定】する——増えたらここが落ちて気づける。
   ⚠️ この一覧を黙って増やさないこと。増えるなら matsuToAi を下げるか、
      段の中身（登場人物3人・修正3回）で差を作ること。 */
const TIER_INVERSION_OK = new Set([
    '15秒×1本・ai', '15秒×1本・none',
    '30秒×1本・ai', '30秒×1本・none',
    '30秒×2本・ai/ai', '30秒×2本・none/ai', '30秒×2本・none/none',
]);
for (let i = 1; i < TIERS.length; i += 1) {
    const [below, above] = [TIERS[i - 1], TIERS[i]];
    const r = (t, c) => priceModes(t, c.sec, c.modes) / hoursModes(t, c.sec, c.modes);
    let worst = { d: Infinity, c: '' };
    const unexpected = [];
    for (const c of reachableNar()) {
        if (c.modes.includes('human')) continue;
        const key = `${c.sec}秒×${c.n}本・${c.modes.join('/')}`;
        const d = r(above, c) - r(below, c);
        if (d < 0 && !TIER_INVERSION_OK.has(key)) unexpected.push(`${key} ${Math.round(d)}/h`);
        if (d < worst.d) worst = { d, c: key };
    }
    check(`${above.label}が${below.label}を下回るのは一覧にあるものだけ（人のナレーションを除く）`,
        unexpected.length === 0, unexpected.slice(0, 3).join(' / ') || `最小差 ${Math.round(worst.d)}/h @ ${worst.c}`);
}

/* モデルが実測より短く見積もっていないこと。
   短い側に倒れると納期に遅れる。倍率を下げるなら実測を伴わせる */
for (const m of MEASURED) {
    const t = TIERS.find((x) => x.id === m.tier);
    const model = hours(t, m.sec, 1);
    check(`工数モデルが実測より短くない（${m.label} ${m.sec}秒）`, model >= m.workHours,
        `モデル ${model.toFixed(1)}h / 実測 ${m.workHours}h（${(model / m.workHours).toFixed(1)}倍の余裕）`);
}

/* 逆に、実測から離れて重すぎてもいけない。以前は 3.1倍で、納期が長く出すぎ
   （5分の松で7週）、時間単価の目標 ¥14,900 も見かけ上のものになっていた。
   本編1本の安全率は 1.3〜2.0倍に収める（打合せ・素材待ちのぶん） */
{
    const m = MEASURED[0];
    const ratio = hours(TIERS.find((x) => x.id === m.tier), m.sec, 1) / m.workHours;
    check('工数モデルの安全率が実測の 1.3〜2.0倍', ratio >= 1.3 && ratio <= 2.0, `${ratio.toFixed(2)}倍`);
}

/* クレジット原価は秒単価に対して小さいこと（超えるなら秒単価に原価項を足す） */
check('クレジット原価が梅の秒単価の 10% 未満',
    CREDITS_PER_SEC * 7.7 < TIERS[0].perSec * 0.10,
    `¥${Math.round(CREDITS_PER_SEC * 7.7)}/秒 vs ¥${TIERS[0].perSec}`);

/* 実測できた唯一の係数。段の差（修正2/3/3回）はこれを根拠にしている */
check('修正1往復の係数が実測と合っている', Math.abs(REVISION_HOURS - 0.62) < 0.05,
    `実測 ${REVISION_HOURS}h / モデル 0.62h`);

/* ---- 納期の形 ---- */
/* 2026-11-25 に本人と決めた値（ご確認1回3営業日・1日5h・修正は上限まで） */
check('15秒は梅4週・松5週', leadWeeks(TIERS[0], 15) === 4 && leadWeeks(TIERS[2], 15) === 5,
    `梅 ${leadWeeks(TIERS[0], 15)} / 松 ${leadWeeks(TIERS[2], 15)}`);
check('60秒竹は24営業日', leadDays(TIERS[1], 60) === 24, `${leadDays(TIERS[1], 60)}日`);
check('尺が伸びても納期が跳ねない', leadWeeks(TIERS[2], 300) <= 8, `5分松 ${leadWeeks(TIERS[2], 300)}週`);
check('お客様のご確認の日数が入っている（どの組み合わせも3週以上）',
    TIERS.every((t) => LENGTHS.every((sec) => leadWeeks(t, sec) >= 3)));
check('納期は尺について単調に増える',
    TIERS.every((t) => LENGTHS.every((s, i) => i === 0 || leadWeeks(t, s) >= leadWeeks(t, LENGTHS[i - 1]))));
check('段が上がると納期も延びるか同じ',
    LENGTHS.every((s) => leadWeeks(TIERS[0], s) <= leadWeeks(TIERS[1], s)
                      && leadWeeks(TIERS[1], s) <= leadWeeks(TIERS[2], s)));
check('ナレーションを足しても納期は延びないか1週だけ',
    LENGTHS.every((s) => leadWeeks(TIERS[0], s, 'human') - leadWeeks(TIERS[0], s, 'none') <= 1));
/* ¥70,000 は大半がナレーターへの外注費なので、「÷1.0h」を自分の時間単価としては使わない。
   工数が 1.0h 増えるぶんで単価が落ちないことだけを、ナレーションありの組み合わせで見る */
for (const mode of ['ai', 'human']) {
    const narRates = rates.filter((r) => r.nar === mode);
    const nlo = narRates.slice().sort((a, b) => a.rate - b.rate)[0];
    check(`${mode} でも時間単価の目標を割らない`, nlo.rate >= RATE * 0.95,
        `最低 ${nlo.c} ¥${Math.round(nlo.rate)}/h / ${narRates.length}通り`);
}
check('ナレーションの工数は1本 1.0h（AI・人で同じ）', HOURS_NARRATION() === 1.0);

/* ---- 段のはしごが逆転していないか ----
   松は「竹＋ナレーション」の上位互換（3人目・ナレ込み・修正は同じ3回）なので、
   松のほうが安くなる組み合わせがあると、高い金を払って下位の仕様を買う選択肢ができる。
   ナレーションを本数課金にする前は 5通りで逆転していた（15秒×1本〜90秒×6本） */
{
    const take = TIERS.find((t) => t.id === 'take');
    const matsu = TIERS.find((t) => t.id === 'matsu');
    const inverted = [];
    for (const sec of LENGTHS) {
        for (let n = 1; n <= 6; n++) {
            if (sec / n < 15) continue;
            if (price(take, sec, n, 'human') > price(matsu, sec, n, 'human')) inverted.push(`${sec}秒×${n}本`);
        }
    }
    /* ナレーションを「1名 ¥70,000〜」にした（2026-09-17）ことで逆転が3件に増えた。
       松の秒単価に溶けているナレーション相当（竹との差 1,750×秒）が
       ¥70,000 に届かない 15秒・30秒だけ。しかも今回は
       **竹＋ナレのほうが時間単価が高い**（＝松が安い）ので、
       以前の「松のほうが時間単価が高いから放置」という理由は成り立たない。
       価格は動かさず、計算機がその場で「松のほうが安い」と出して潰す（下の検査） */
    /* 1本あたり15秒未満は選べないので、この一覧に 15秒×2本 は出てこない
       （2本にすると合計が30秒になる。下の検査は maxPieces で回している） */
    /* 2026-09-29 に竹・松の秒単価の差が ¥2,600 に広がり、逆転は 15秒×1本 だけになった
       （2,600×30秒＝¥78,000 が ¥70,000 を超える）。一覧は式から出して突き合わせる */
    const expectInv = [];
    for (const sec of LENGTHS) for (let n = 1; n <= 6; n++) {
        if (sec / n < 15) continue;
        if ((matsu.perSec - take.perSec) * sec < PRICE.narrationHuman) expectInv.push(`${sec}秒×${n}本`);
    }
    check(`竹＋人物が松を上回るのは ${expectInv.join('・') || 'なし'} だけ`,
        inverted.join(',') === expectInv.join(','), inverted.join(',') || 'なし');
    check('竹＋人物が松を上回るのは15秒×1本だけ（2026-09-29 の価格）', inverted.join(',') === '15秒×1本', inverted.join(','));
    /* AIは料金に含むので、どの組み合わせでも松を上回らない */
    check('AIナレーションでは逆転しない',
        reachable().every(({ sec, n }) => price(take, sec, n, 'ai') <= price(matsu, sec, n, 'human')));
    check('松は本数が増えてもナレーション料は増えない',
        price(matsu, 30, 2, 'human') - price(matsu, 30, 1, 'human') === PRICE.perExtra,
        `¥${price(matsu, 30, 2, 'human') - price(matsu, 30, 1, 'human')}`);
    /* 松は料金は増えないが工数は増える。秒単価に入っているのは1本ぶんの 1.0h なので、
       2本目のナレーション（原稿・配置）はちゃんと工数に乗る。1.5h + 1.0h */
    check('松は料金は増えないが工数は2本目ぶん増える',
        Math.abs(hours(matsu, 30, 2) - hours(matsu, 30, 1) - 2.5) < 1e-9,
        `${(hours(matsu, 30, 2) - hours(matsu, 30, 1)).toFixed(2)}h`);

    /* 逆転する組み合わせでは、計算機が「松のほうが安い」と言うこと。
       言わないまま出すと、下位の仕様を高く買う選択肢が残る */
    const warnBad = [];
    for (const t of TIERS.filter((x) => !x.narration)) {
        for (const sec of LENGTHS) {
            const cap = maxPieces(sec);
            for (let n = 1; n <= cap; n += 1) {
                for (const mode of ['ai', 'human']) {
                    const want = price(t, sec, n, mode) > price(matsu, sec, n, 'human');
                    await pick(page, t.id, sec, n);
                    await setNarAll(page, mode);
                    await page.waitForTimeout(40);
                    const hint = await page.locator('#calc-nar-hint').innerText();
                    const shown = /松（人物ナレーション1名込み/.test(hint);
                    if (shown !== want) warnBad.push(`${t.label}${sec}秒×${n}本/${mode}: ${shown}≠${want}`);
                    await setNarAll(page, 'none');
                }
            }
        }
    }
    check('松のほうが安いときだけ、その旨が出る', warnBad.length === 0,
        JSON.stringify(warnBad.slice(0, 3)));
}

/* ---- 料金のしくみを説明している文章 ----
   9/19 に松のナレーションを選べるようにしたとき、計算機だけ直して
   「金額の内訳」と README が「松は込みなので対象外」のまま残っていた。
   金額を文章にも書いている以上、そこも計算機の値と突き合わせる */
{
    const y = (n) => `¥${n.toLocaleString('ja-JP')}`;
    const note = await page.locator('#plans .plan-note').innerText();
    /* 9/22：本ごとに選べるようになったので「使わないなら ¥50,000」は
       1本のときだけの数字になった。文章はルールで書く（手配ぶん＋入れない本ぶん） */
    check('内訳の文章に松の差し引きが書いてある',
        new RegExp(`どの本にも人の声を入れない場合は、ナレーターの手配ぶん ${y(PRICE.matsuToAi)}`).test(note)
        && new RegExp(`入れない本は、そのうえで1本につき ${y(PRICE.noNarration)}`).test(note),
        note.split('\n').find((l) => l.includes('人物ナレーション')) || '');
    check('「使わないなら ¥50,000」という1本だけの数字が残っていない',
        !/使わないなら ¥50,000/.test(note));
    /* 松にも人物が映るので、「人物を使わない」と書くと
       画面に人を出さない意味に読める。ナレーションの話は「人の声」と書く */
    check('ナレーションの話を「人物を使わない」と書いていない',
        !/人物を(1本も)?使わない/.test(note)
        && /画面に出る登場人物の数とは別の話です/.test(note));
    check('「松は対象外」という古い書き方が残っていない',
        !/松は人物ナレーション込みのため対象外/.test(note));
    const readme = readFileSync(`${ROOT}/README.md`, 'utf8');
    check('README の料金の考え方にも松の差し引きがある',
        readme.includes(y(PRICE.matsuToAi)) && readme.includes('入れない本1本につき'));
}

/* ---- 段の順序と独立性 ---- */
/* 直前の「松のほうが安い」の確認ループが 'none' で終わるので、素の状態（AI）に戻す。
   戻さないと差し引きが乗って、以降の金額の検査が全部ずれる。
   なお段を選び直すとナレーションは段の既定に戻る（松は human／梅・竹は ai） */
await setNarAll(page, 'ai');
await page.waitForTimeout(60);
const ladder = [];
for (const t of TIERS) ladder.push(await pick(page, t.id, 90, 1));
check('段が上がるほど高い', ladder[0] < ladder[1] && ladder[1] < ladder[2], JSON.stringify(ladder));
/* 初期状態（AIナレーション）での額。AIは料金に含むので従来と同じ。
   ここが 380,000 になったら、初期が「なし」に戻って差し引きが効いている */
check('梅の初期状態はAIナレーション込みの額', ladder[0] === price(TIERS[0], 90, 1, 'ai'), `¥${ladder[0]}`);
check('短い尺でも松が選べる',
    (await pick(page, 'matsu', 30, 1)) === price(TIERS[2], 30, 1, 'human'),
    String(await pick(page, 'matsu', 30, 1)));
check('長い尺でも梅が選べる', (await pick(page, 'ume', 300, 1)) === price(TIERS[0], 300, 1));

/* ---- 本ごとに尺を変える（9/22） ----
   2026-12-11 から長尺割引が本ごとに効くので、金額は「本ごとの尺の組み合わせ」で決まる
   （並べ方は関係ない）。合計が同じでも割り方が違えば額は違う（下の「長尺割引」の節） */
{
    await page.locator('#calc-tier .calc-opt[data-tier="ume"]').click();
    await setNarAll(page, 'ai');
    await setLens(page, [30, 90, 15]);
    await page.waitForTimeout(60);
    const shown = Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
    check('尺がばらばらでも本ごとの尺で計算する', shown === payModes(TIERS[0], [30, 90, 15], sameModes(3, 'ai')), String(shown));
    check('内訳に本ごとの尺が出る',
        /合計2分15秒（30秒×1本、90秒×1本、15秒×1本）/.test(await page.locator('#calc-len-dt').innerText()),
        await page.locator('#calc-len-dt').innerText());
    check('同じ尺の組み合わせなら並べ方が違っても同じ額', shown === await pick(page, 'ume', 135, 3));
    await setLens(page, [45, 45, 45]);
    await page.waitForTimeout(60);
    check('同じ尺が続くところはまとめて書く',
        /合計2分15秒（45秒×3本）/.test(await page.locator('#calc-len-dt').innerText()),
        await page.locator('#calc-len-dt').innerText());
    /* 本数を増やしたぶんは直前の本と同じ尺で埋める。
       毎回15秒に戻ると、同じ尺を並べたい人が本数ぶん選び直すことになる */
    await setLens(page, [90]);
    await page.locator('#calc-cnt .calc-opt[data-count="3"]').click();
    await page.waitForTimeout(60);
    check('本数を増やすと直前の尺で埋まる',
        (await page.locator('#calc-len select[data-kind="len"][data-row="2"]').inputValue()) === '90');
    /* 本ごとに15秒以上なので、1本が短くなりすぎることがない。
       以前は合計を本数で割っていたので本数に上限を置いていた（countCap） */
    await page.locator('#calc-cnt .calc-opt[data-count="6"]').click();
    await page.waitForTimeout(60);
    check('本数に使えない選択肢が無い',
        (await page.locator('#calc-cnt input:disabled').count()) === 0);
}

/* ---- ナレーションを本ごとに選ぶ（9/22） ----
   決め方は2つだけ。
     1. 人物（1名の手配）は、1本でも使えば ¥70,000。本数では増えない
     2. ナレーションを入れない本は、1本につき ¥25,000 を引く
   1本だけのときは 9/19 までと同じ額になる（下で確かめる） */
{
    await page.locator('#calc-tier .calc-opt[data-tier="ume"]').click();
    await setLens(page, [30, 30, 30]);
    await setNarAll(page, 'ai');
    await setNar(page, 0, 'human');
    await setNar(page, 1, 'none');
    await page.waitForTimeout(80);
    const want = priceModes(TIERS[0], 90, ['human', 'none', 'ai']);
    const shown = Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
    check('本ごとに違うナレーションでも計算が合う', shown === want, `${shown}≠${want}`);
    check('内訳に本数で出る',
        /人物 1本・AI 1本・なし 1本/.test(await page.locator('#calc-nar-dt').innerText()),
        await page.locator('#calc-nar-dt').innerText());

    /* 人物は手配が1回なので、何本に入れても額は同じ。ここが本数で増えると
       「1人が同じ収録でまとめて読む」という実態と合わなくなる */
    const one = priceModes(TIERS[0], 90, ['human', 'ai', 'ai']);
    const three = priceModes(TIERS[0], 90, ['human', 'human', 'human']);
    check('人物は何本に入れても1名ぶんのまま', one === three, `${one}≠${three}`);

    /* なしは本数ぶん引く。AIは料金に含まれている＝入れない本はそのぶん工数が要らない */
    check('なしは本数ぶん引く',
        priceModes(TIERS[0], 90, ['none', 'none', 'ai'])
            === priceModes(TIERS[0], 90, ['ai', 'ai', 'ai']) - PRICE.noNarration * 2);

    /* 1本だけのときは 9/19 までと同じ額（梅 なし −25,000 / 人物 +70,000、
       松 AI −25,000 / なし −50,000）。ここが動くと既存のお客様への説明が変わる */
    const same = [
        ['ume', 'none', -PRICE.noNarration], ['ume', 'ai', 0], ['ume', 'human', PRICE.narrationHuman],
        ['matsu', 'human', 0], ['matsu', 'ai', -PRICE.matsuToAi], ['matsu', 'none', -matsuToNone()],
    ].every(([id, nar, fee]) => {
        const t = TIERS.find((x) => x.id === id);
        return narFee(t, [nar]) === fee;
    });
    check('1本だけなら 9/19 までと同じ額', same);

    /* 引いたあとでも、選べる全部の組み合わせで時間単価の下限を割らないこと。
       ここが割ると「ナレーションを外すほど損」になる */
    const bad = [];
    for (const t of TIERS) {
        for (const { sec, n, modes } of reachableNar()) {
            const r = priceModes(t, sec, modes) / hoursModes(t, sec, modes);
            if (r < RATE * 0.95) bad.push(`${t.label}${sec}秒×${n}本/${modes.join()}: ¥${Math.round(r)}`);
        }
    }
    check('本ごとに選んでも下限を割らない', bad.length === 0, bad.slice(0, 3).join(','));

    /* 本数を増やしたぶんは直前の本と同じナレーションで埋める */
    await setLens(page, [30]);
    await setNarAll(page, 'none');
    await page.locator('#calc-cnt .calc-opt[data-count="3"]').click();
    await page.waitForTimeout(60);
    check('本数を増やすと直前のナレーションで埋まる', (await narOf(page, 2)) === 'none');
    /* 段を変えたら全部の本を既定に戻す。松は人物込みなので意味が変わる */
    await page.locator('#calc-tier .calc-opt[data-tier="matsu"]').click();
    await page.waitForTimeout(60);
    check('段を変えると全部の本が既定に戻る',
        (await narOf(page, 0)) === 'human' && (await narOf(page, 2)) === 'human');
    // 次の検査が前提にしている状態（梅・1本・AI）へ戻す
    await page.locator('#calc-tier .calc-opt[data-tier="ume"]').click();
    await page.locator('#calc-cnt .calc-opt[data-count="1"]').click();
    await setNarAll(page, 'ai');
}

/* ---- プリセット ---- */
check('プリセットは用途名',
    (await page.locator('.calc-preset b').allInnerTexts()).join('|') === 'SNS広告|会社紹介|ブランド映像');
/* 9/24：プリセットは段を変えるのにナレーションを既定へ戻していなかった。
   ラジオで松を選ぶと ¥1,287,000、同じ条件をプリセットで選ぶと ¥1,262,000
   （松＋AIで −25,000）になり、公開している料金表とも食い違っていた。
   いまは段の既定（松は人物、梅・竹はAI）に揃う */
/* 尺はボタンの data-len から読む。ここに書き写すと、プリセットを直したときに
   検査だけ古い尺のまま通ってしまう（9/29 に会社紹介を90秒→60秒へ変えて気づいた） */
const presetLens = Object.fromEntries(await Promise.all(
    ['ume', 'take', 'matsu'].map(async (t) => [t, Number(
        await page.locator(`.calc-preset[data-tier="${t}"]`).getAttribute('data-len'))])));
for (const [t, sec] of Object.entries(presetLens)) {
    await page.locator(`.calc-preset[data-tier="${t}"]`).click();
    await page.waitForTimeout(80);
    const tier = TIERS.find((x) => x.id === t);
    const on = await page.locator('#calc-tier input:checked').getAttribute('data-tier');
    const nar = await narOf(page, 0);
    const shown = Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
    check(`プリセット(${t})が段ごと切り替わる`,
        on === t && nar === (tier.narration ? 'human' : 'ai')
        && shown === price(tier, sec, 1, tier.narration ? 'human' : 'ai'),
        `${on} ${nar} ¥${shown}`);
    /* 公開している表の額（基本料金＋秒単価×尺）と一致すること */
    check(`プリセット(${t})が料金表と同じ額`,
        shown === listPrice(tier, sec), `¥${shown}`);
}

/* 会社紹介のプリセットは、company-video.html に載せているサンプル
   （59秒・登場人物2人＝竹の60秒）と同じ見積りであること。
   9/29 まで 90秒・竹（¥531,000）で、サンプルより ¥147,000 高く出していた。
   同じページの本文は「よく選ばれるのは60秒・竹」と書いていた */
{
    const take = TIERS.find((x) => x.label === '竹');
    const want = `¥${price(take, 60, 1).toLocaleString('en-US')}`;
    const cv = readFileSync(`${ROOT}/company-video.html`, 'utf8');
    check('会社紹介のプリセットが60秒・竹（載せているサンプルと同じ）',
        presetLens.take === 60, `${presetLens.take}秒`);
    check(`会社紹介の見積りが company-video.html の額（${want}）と揃っている`,
        new RegExp(`60秒\\s*${want}`).test(cv) && /<b>会社紹介<\/b>60秒/.test(
            readFileSync(`${ROOT}/pricing.html`, 'utf8')), want);
}

/* ---- メール本文 ----
   9/19 に本文を詰めた。松でもナレーションを選べるようにしたら差し引きの行が増え、
   最長が 1,901 文字になって mailto の上限を超えたため。
   「AI（料金に含まれます）」→「AI」、「ご希望の公開時期」→「公開時期」など */
await pick(page, 'take', 90, 2);
const mailLink = () => page.locator('#calc-mail').getAttribute('href');
const href = await mailLink();
const q = new URLSearchParams(href.split('?')[1]);
const body = q.get('body') || '';
check('相談ボタンがメールを開く', href.startsWith('mailto:bonvoyage.ti@icloud.com?'));
check('件名に段と尺と本数が入る', /竹・合計90秒／2本/.test(q.get('subject') || ''), q.get('subject'));
check('本文に選んだ内容が入る',
    /・仕上げ：竹（上）/.test(body) && /・ナレーション：AI/.test(body)
    && new RegExp(`・概算金額：¥${price(TIERS[1], 90, 2).toLocaleString('ja-JP')}（税込）`).test(body)
    && new RegExp(`・納品目安：約${leadWeeks(TIERS[1], 90)}週間`).test(body));
/* 本ごとの尺は本数の行に「30/60秒」と詰めて書く。
   全角で並べると1文字9バイトになり、mailto の上限に触るため */
check('本文に内訳も入る', body.includes(`・企画・構成費：¥${PRICE.base.toLocaleString('en-US')}`)
    && body.includes(`・追加の本数 1本（`)
    && body.includes(`・尺 合計90秒 × ¥${TIERS[1].perSec.toLocaleString('en-US')}：`)
    && /・追加の本数 1本（30\/60秒）：/.test(body));
/* 内訳の見せ方を「企画・構成費（1案件に1回）＋ 制作費×本数」に変えた（9/29）。
   表示した内訳を足すと合計になること。内訳だけ変えて合計の式を直し忘れると、
   1本ぶん ¥100,000 高く出る（実際に一度そう書きかけた） */
for (const [t, sec, n] of [['ume', 30, 1], ['take', 90, 2], ['matsu', 180, 3]]) {
    await pick(page, t, sec, n);
    await page.waitForTimeout(80);
    const num = async (id) => Number((await page.locator(`#calc-${id}`).innerText()).replace(/[^\d]/g, '')) * ((await page.locator(`#calc-${id}`).innerText()).includes('−') ? -1 : 1);
    const parts = await Promise.all(['base', 'cntfee', 'lenfee', 'narfee', 'longfee'].map(num));
    const total = await num('total');
    check(`内訳を足すと合計になる（${t} ${sec}秒×${n}本）`, parts.reduce((a, b) => a + b, 0) === total, `${parts.join('+')} / ${total}`);
    check(`企画・構成費は本数によらず1回（${t} ${n}本）`, parts[0] === PRICE.base, String(parts[0]));
    /* 1本なら行ごと隠すので innerText が空＝0。2本目以降だけ数える */
    check(`本数の加算は2本目以降（${t} ${n}本）`, parts[1] === PRICE.perExtra * (n - 1), String(parts[1]));
}
/* 尺と本数は件名と内訳にあるので、選んだ内容では繰り返さない（mailto の長さ対策） */
check('選んだ内容で尺と本数を繰り返していない', !/・合計の尺：/.test(body) && !/・本数：2本/.test(body));
check('先方に書いてもらう欄がある',
    /会社名・お名前：/.test(body) && /映像の用途：/.test(body) && /公開時期：/.test(body));
await pick(page, 'ume', 60, 2);
await setNarAll(page, 'human');
await page.waitForTimeout(60);
const narBody = new URLSearchParams((await mailLink()).split('?')[1]).get('body') || '';
/* 9/22：本ごとに選べるので、本文は「人物2」のように本数で書く。
   金額は1名ぶんのまま（何本に入れても増えない） */
check('人物ナレーションを足すと本文に単位と金額が入る',
    /・ナレーション：人物2/.test(narBody)
    && new RegExp(`・ナレーション 人物1名：¥${PRICE.narrationHuman.toLocaleString('ja-JP')}〜`).test(narBody));
await setNarAll(page, 'ai');
await page.waitForTimeout(60);
const aiBody = new URLSearchParams((await mailLink()).split('?')[1]).get('body') || '';
/* 直前で 60秒×2本 を選んでいる。AI は本数ぶん増えるので 2本ぶんの額が出る */
check('AIを選ぶと本文に「料金に含まれます」と入り、金額行は出ない',
    /・ナレーション：AI/.test(aiBody) && !/・ナレーション 人物/.test(aiBody));
await setNarAll(page, 'none');
/* mailto はクライアント側の長さ制限があるので、最長の組み合わせでも収まること。
   以前は 松300秒×6本 の1通りだけ見ていたが、pick() が段の既定（松は human）に
   戻すため、差し引きの行が出るケースを踏んでいなかった。実測の最長は
   梅300秒×3本/human の1,748文字で、松/AI の差し引き行もここで見る（9/19） */
const mailLens = [];
for (const [t, sec, n, nar] of [
    ['matsu', 300, 6, 'human'], ['matsu', 300, 6, 'ai'], ['matsu', 300, 6, 'none'],
    ['matsu', 180, 3, 'ai'], ['ume', 300, 3, 'human'], ['take', 300, 6, 'human'],
]) {
    await pick(page, t, sec, n);
    await setNarAll(page, nar);
    await page.waitForTimeout(40);
    const href = await page.locator('#calc-mail').getAttribute('href');
    mailLens.push({ k: `${t}${sec}秒×${n}本/${nar}`, len: href.length });
}
/* 9/22 追加。本ごとに尺を選べるようになったので、本当の最長は
   「6本ぜんぶ尺が違う」場合になった。上の pick() では踏めない */
for (const lens of [[15, 30, 45, 60, 90, 300], [15, 45, 90, 120, 180, 300], [30, 45, 60, 90, 120, 180]]) {
    await page.locator('#calc-tier .calc-opt[data-tier="matsu"]').click();
    await setLens(page, lens);
    await setNarAll(page, 'none');
    await page.waitForTimeout(40);
    const href = await page.locator('#calc-mail').getAttribute('href');
    mailLens.push({ k: `松 ${lens.join('/')}秒/none`, len: href.length });
}
const over = mailLens.filter((x) => x.len >= 1800);
check('最長の組み合わせでも mailto が収まる', over.length === 0,
    JSON.stringify(mailLens.sort((a, b) => b.len - a.len).slice(0, 3)));

/* 2026-11-23：初回のご依頼は20%引き（期限は 11-30 に未定へ変更）。定価の表示は変えず、
   合計の下に割引後の額を1行添える。期限を過ぎたら行ごと消える。
   2026-12-11：長尺割引とは重ねない。初回の額 ＝ min(式−長尺割引, round(式×0.8))。
   その額が長尺割引後の合計より安い時だけ行を出す */
/* 2026-11-30：期限は未定（PROMO.until = null）。決めたら下の null を同じ日付にする */
const PROMO_UNTIL = null;
const promoOn = !PROMO_UNTIL || Date.now() <= new Date(`${PROMO_UNTIL}T23:59:59+09:00`).getTime();
for (const [t, sec, n, nar] of [['ume', 15, 1, 'ai'], ['take', 120, 1, 'ai'], ['matsu', 60, 3, 'none'],
    ['take', 90, 1, 'ai'], ['ume', 300, 1, 'none'], ['matsu', 90, 2, 'human']]) {
    const ti = TIERS.find((x) => x.id === t);
    await page.locator(`#calc-tier .calc-opt[data-tier="${t}"]`).click();
    await page.locator(`#calc-cnt .calc-opt[data-count="${n}"]`).click();
    await setLens(page, Array(n).fill(sec));
    await setNarAll(page, nar);
    await page.waitForTimeout(40);
    const total = Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
    const promo = page.locator('#calc-promo');
    const lens = Array(n).fill(sec), modes = sameModes(n, nar);
    check(`合計が長尺割引後の額（${ti.label}${sec}秒×${n}本）`, total === payModes(ti, lens, modes), `${total}`);
    const first = promoPay(ti, lens, modes);
    if (promoOn && first < total) {
        const shown = Number((await promo.locator('strong').innerText()).replace(/[^\d]/g, ''));
        check(`初回割引の行が min(長尺割引後, 割引前の80%)（${ti.label}${sec}秒×${n}本）`,
            shown === first && await promo.isVisible(),
            `合計 ${total} / 表示 ${shown} / 期待 ${first}`);
    } else if (promoOn) {
        check(`長尺割引のほうが安い時は初回割引の行を出さない（${ti.label}${sec}秒×${n}本）`,
            !(await promo.isVisible()), `合計 ${total} / 初回 ${first}`);
    } else {
        check(`期限後は初回割引の行が出ない（${ti.label}${sec}秒×${n}本）`, !(await promo.isVisible()));
    }
}

/* ---- 長尺割引（2026-12-11・本人の決定） ----
   60秒を超える動画は、【1本ごとに】60秒を超えた分の尺代を半額にする。
   支払う額 ＝ 式 − Σ max(0, その本の秒数 − 60) × 秒単価 × 0.5 */
{
    const yen = (n) => `¥${n.toLocaleString('ja-JP')}`;
    /* 本人と決めた例（1本） */
    const EX = [['take', 90, 606000, 525000], ['take', 120, 768000, 606000], ['take', 180, 1092000, 768000],
        ['ume', 180, 840000, 600000], ['matsu', 180, 1560000, 1080000]];
    for (const [id, sec, full, pay] of EX) {
        const t = TIERS.find((x) => x.id === id);
        const nar = t.narration ? 'human' : 'ai';
        check(`長尺割引の例 ${t.label}${sec}秒 ${yen(full)}→${yen(pay)}`,
            basePrice(t, sec, 1, nar) === full && price(t, sec, 1, nar) === pay && listPrice(t, sec) === pay,
            `${basePrice(t, sec, 1, nar)}→${price(t, sec, 1, nar)}`);
    }
    /* すべての尺の組み合わせ（1〜6本・各本 LENGTHS・並べ方は区別しない） */
    const combos = [];
    const rec = (start, arr) => {
        if (arr.length) combos.push(arr.slice());
        if (arr.length === 6) return;
        for (let i = start; i < LENGTHS.length; i += 1) { arr.push(LENGTHS[i]); rec(i, arr); arr.pop(); }
    };
    rec(0, []);
    const NARS = ['none', 'ai', 'human'];
    const sum = (a) => a.reduce((x, y) => x + y, 0);
    /* 60秒以下の本だけなら、式のまま（今までと同じ額） */
    const shortBad = [];
    for (const t of TIERS) for (const lens of combos.filter((c) => c.every((l) => l <= LONG.over))) {
        for (const nar of NARS) {
            const modes = sameModes(lens.length, nar);
            if (payModes(t, lens, modes) !== priceModes(t, sum(lens), modes)) shortBad.push(`${t.label} ${lens}`);
        }
    }
    check('60秒以下の本だけなら長尺割引は付かない（額は今までどおり）', shortBad.length === 0, shortBad.slice(0, 3).join(' / '));
    /* 1本ごとに判定する。合計120秒でも 30秒×4本 には付かない */
    check('30秒×4本（合計120秒）には長尺割引が付かない',
        TIERS.every((t) => longDiscount(t, [30, 30, 30, 30]) === 0
            && payModes(t, [30, 30, 30, 30], sameModes(4, 'ai')) === priceModes(t, 120, sameModes(4, 'ai'))));
    check('120秒×1本には付く（60秒を超えた60秒ぶんの尺代の半額）',
        TIERS.every((t) => longDiscount(t, [120]) === 60 * t.perSec / 2));
    check('90秒×2本は本ごとに30秒ずつ（合計180秒で判定しない）',
        TIERS.every((t) => longDiscount(t, [90, 90]) === 60 * t.perSec / 2));
    /* 尺を伸ばして値段が下がらないこと。1秒刻み（1本）と、選べる尺の1段（どの本でも） */
    const monoBad = [];
    for (const t of TIERS) for (const nar of NARS) {
        for (let s = 15; s < 300; s += 1) {
            const a = [s], b = [s + 1], m = [nar];
            if (payModes(t, b, m) < payModes(t, a, m)) monoBad.push(`${t.label}${s}秒→${s + 1}秒/${nar}`);
            if (promoPay(t, b, m) < promoPay(t, a, m)) monoBad.push(`初回 ${t.label}${s}秒→${s + 1}秒/${nar}`);
        }
        for (const lens of combos) {
            const modes = sameModes(lens.length, nar);
            for (let i = 0; i < lens.length; i += 1) {
                const k = LENGTHS.indexOf(lens[i]);
                if (k === LENGTHS.length - 1) continue;
                const up = lens.slice(); up[i] = LENGTHS[k + 1];
                if (payModes(t, up, modes) < payModes(t, lens, modes)) monoBad.push(`${t.label} ${lens}→${up}/${nar}`);
                if (promoPay(t, up, modes) < promoPay(t, lens, modes)) monoBad.push(`初回 ${t.label} ${lens}→${up}/${nar}`);
            }
        }
    }
    check('尺を伸ばして値段が下がらない（1秒刻み・1段ずつ・初回の額も）', monoBad.length === 0, monoBad.slice(0, 3).join(' / '));
    /* 初回の額は、長尺割引後の額より高くならない（重ねないが、損もさせない） */
    check('初回の額は長尺割引後の額を超えない',
        TIERS.every((t) => combos.every((lens) => promoPay(t, lens, sameModes(lens.length, 'ai')) <= payModes(t, lens, sameModes(lens.length, 'ai')))));
    /* 長尺割引後の時間単価。式（割引前）の下限 ¥20,000/h の95% は長い尺で割る（本人承知の上での値下げ）。
       初回割引で既に受け入れている線（下限の80%）を割らないことを見る。
       実測（2026-12-11）：最低 ¥16,720/h（梅・5分×6本・ナレーションなし） */
    let lo = { r: Infinity, k: '' };
    for (const t of TIERS) for (const lens of combos) for (const nar of NARS) {
        const modes = sameModes(lens.length, nar);
        const h = hoursModes(t, sum(lens), modes);
        for (const [what, v] of [['', payModes(t, lens, modes)], ['初回 ', promoPay(t, lens, modes)]]) {
            if (v / h < lo.r) lo = { r: v / h, k: `${what}${t.label} ${lens.join('/')}秒/${nar}` };
        }
    }
    check('長尺割引後・初回の額でも時間単価が下限の80%を割らない', lo.r >= RATE * 0.8,
        `最低 ${lo.k} ¥${Math.round(lo.r)}/h（目標比 ${(lo.r / RATE * 100).toFixed(1)}%）`);

    /* 計算機の表示 */
    const totalOf = async () => Number((await page.locator('#calc-total').innerText()).replace(/[^\d]/g, ''));
    await page.locator('#calc-tier .calc-opt[data-tier="take"]').click();
    await setLens(page, [30, 30, 30, 30]);
    await setNarAll(page, 'ai');
    await page.waitForTimeout(60);
    check('計算機：30秒×4本には長尺割引の行が出ない',
        (await totalOf()) === priceModes(TIERS[1], 120, sameModes(4, 'ai'))
        && !(await page.locator('#calc-longfee').isVisible()), String(await totalOf()));
    await setLens(page, [120]);
    await page.waitForTimeout(60);
    const disc = longDiscount(TIERS[1], [120]);
    check('計算機：120秒×1本は長尺割引後の額で、内訳に −¥ が1行出る',
        (await totalOf()) === payModes(TIERS[1], [120], ['ai'])
        && (await page.locator('#calc-longfee').isVisible())
        && (await page.locator('#calc-longfee').innerText()) === `−${yen(disc)}`
        && /長尺割引（60秒を超えた分の尺代を半額）/.test(await page.locator('#calc-long-dt').innerText()),
        `${await totalOf()} / ${await page.locator('#calc-longfee').innerText()}`);
    const lbody = new URLSearchParams((await page.locator('#calc-mail').getAttribute('href')).split('?')[1]).get('body') || '';
    check('メール本文にも長尺割引の行が入り、概算金額は割引後',
        lbody.includes(`・長尺割引：−${yen(disc)}`)
        && lbody.includes(`・概算金額：${yen(payModes(TIERS[1], [120], ['ai']))}（税込）`));
    /* 割引前の額を打ち消し線・「通常価格」として並べない（二重価格表示に見えるため） */
    const strikeOnPage = await page.evaluate(() => [...document.querySelectorAll('body *')]
        .filter((e) => getComputedStyle(e).textDecorationLine.includes('line-through') && e.textContent.trim())
        .map((e) => e.textContent.trim().slice(0, 20)));
    check('料金ページに打ち消し線の額が無い', strikeOnPage.length === 0, strikeOnPage.join(' / '));
    check('料金ページに「通常価格」「定価」が出ていない', !/通常価格|定価/.test(await page.locator('body').innerText()));
    const htmls = readdirSync(ROOT).filter((f) => f.endsWith('.html'));
    const css = readdirSync(`${ROOT}/assets`).filter((f) => f.endsWith('.css'));
    const strikeSrc = [
        ...htmls.filter((f) => /<(del|s|strike)[\s>]|line-through|通常価格/.test(
            readFileSync(`${ROOT}/${f}`, 'utf8').replace(/<!--[\s\S]*?-->/g, ''))),
        ...css.filter((f) => /line-through/.test(readFileSync(`${ROOT}/assets/${f}`, 'utf8'))),
    ];
    check('どのページにも打ち消し線・「通常価格」の書き方が無い', strikeSrc.length === 0, strikeSrc.join(','));
    /* サイトの文章に長尺割引の説明がある */
    const ph = readFileSync(`${ROOT}/pricing.html`, 'utf8');
    check('料金ページに長尺割引の説明がある',
        ph.includes('60秒を超える動画は、1本ごとに60秒を超えた分の尺代を半額にしています（長尺割引）')
        && /30秒を4本つくる場合には付きません/.test(ph));
    check('初回割引の告知が長尺割引と重ねない書き方になっている',
        /60秒以下の動画なら表の金額から20%引き/.test(ph) && /安いほうを適用します（重ねられません）/.test(ph)
        && !/何本・何秒でも合計から20%/.test(ph));
    check('「ひとつの式だけで決まります」が残っていない',
        htmls.every((f) => !/ひとつの式だけで決まります/.test(readFileSync(`${ROOT}/${f}`, 'utf8'))));
}

check('JS エラーなし', page.__errors.length === 0, JSON.stringify(page.__errors));
await browser.close();
report();
