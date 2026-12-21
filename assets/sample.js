/* サンプル映像の「AIナレーションあり／なし」切り替え。
   2026-09-23 に index.html から切り出した。カードが works.html へ移ったため、
   置き場を1つにして両方から読む。 */
    /* 会社紹介サンプルの「AIナレーションあり／なし」切り替え。
       この音声は合成音声なので、ボタンにも注釈にも「AI」と書く。
       人が読んだものと誤解されると、人物ナレーションの見積りがずれる。
       同じ映像で音だけ違うので、再生位置と再生状態を保ったまま差し替える。
       段の違い（松は人物ナレーション1名込み、AIナレーションは全段とも料金に含む）を
       納品物そのもので確かめてもらうための仕掛け */
    (() => {
        const video = document.getElementById('sample-video');
        if (!video) return;
        for (const btn of document.querySelectorAll('.sample-sw')) {
            btn.addEventListener('click', () => {
                if (btn.classList.contains('is-on')) return;
                const at = video.currentTime;
                const playing = !video.paused && !video.ended;
                video.src = 'assets/works/' + btn.dataset.file;
                video.load();
                const restore = () => {
                    video.removeEventListener('loadedmetadata', restore);
                    try { video.currentTime = at; } catch (e) { /* 巻き戻せない環境では先頭から */ }
                    if (playing) video.play().catch(() => {});
                };
                video.addEventListener('loadedmetadata', restore);
                for (const b of document.querySelectorAll('.sample-sw')) {
                    const on = b === btn;
                    b.classList.toggle('is-on', on);
                    b.setAttribute('aria-pressed', String(on));
                }
            });
        }
    })();

/* サンプル一覧（works.html）。2026-12-21、本人「動画部分が見にくい。サムネイルを
   並べて選ぶ形にしたい。多少の注釈はあり」「全体的に動画の量が多くて長い」。
   ・動画と注釈の置き場は、これまでどおりジャンル欄の figure.sample の1か所だけ。
     一覧もカードの小さいサムネイルも、そこから組み立てる（二重に持たない）。
   ・押すと、その figure ごとダイアログへ移して再生し、閉じたら元の場所へ戻す。
     <video> を作り直さないので、ナレーション切り替えのボタンもそのまま効く。
   ・JS が無い時は何もしない（ジャンル欄で従来どおり再生できる）。 */
(() => {
    const grid = document.getElementById('sample-gallery');
    if (!grid) return;
    const figs = [...document.querySelectorAll('.genre figure.sample')];
    if (!figs.length) return;
    document.documentElement.classList.add('has-gallery');

    const dlg = document.createElement('dialog');
    dlg.className = 'sg-player';
    dlg.setAttribute('aria-label', 'サンプル映像');
    dlg.innerHTML = '<button type="button" class="sg-close" aria-label="閉じる">×</button><div class="sg-slot"></div>';
    document.body.appendChild(dlg);
    const slot = dlg.querySelector('.sg-slot');
    let home = null; let current = null;

    const close = () => dlg.open && dlg.close();
    dlg.querySelector('.sg-close').addEventListener('click', close);
    /* 枠の外（背景）を押したら閉じる */
    dlg.addEventListener('click', (e) => { if (e.target === dlg) close(); });
    dlg.addEventListener('close', () => {
        if (!current) return;
        const v = current.querySelector('video');
        if (v) v.pause();
        current.classList.remove('is-playing');
        home.replaceWith(current);
        current = null;
    });

    const open = (fig) => {
        if (current) close();
        home = document.createComment('sample');
        fig.replaceWith(home);
        fig.classList.add('is-playing');
        slot.appendChild(fig);
        current = fig;
        dlg.classList.toggle('is-vertical', !!fig.querySelector('.sample-video.is-vertical'));
        dlg.showModal();
        const v = fig.querySelector('video');
        if (v) v.play().catch(() => {});
    };

    const genres = [];
    figs.forEach((fig, i) => {
        const card = fig.closest('.genre');
        const no = (card.querySelector('.genre-no') || {}).textContent || '';
        const name = (card.querySelector('h3') || {}).textContent || '';
        const v = fig.querySelector('video');
        const title = (fig.querySelector('.sample-title') || {}).textContent || '';
        const note = (fig.querySelector('.sample-note') || {}).textContent || '';
        const dur = (title.match(/（([^）]*?(?:秒|分)[^）・]*)/) || [])[1] || '';
        const label = title.replace(/^サンプル\d*[：:]?/, '').replace(/（[^）]*）/, '').trim();
        const poster = v ? v.getAttribute('poster') : '';
        /* 実測の仕様行（59秒 ／ 1920×1080…）。実績0の今は信用の柱なので一覧にも出す */
        const specEl = fig.nextElementSibling && fig.nextElementSibling.matches('p.genre-note') ? fig.nextElementSibling : null;
        const spec = specEl ? (specEl.querySelector('b') || specEl).textContent.trim() : '';
        /* 名前の付いたサムネイルが並ぶとお客様の実績に見えるので、題材の素性を1枚ずつ付ける */
        const tags = [];
        if (/架空/.test(note)) tags.push('架空の題材');
        else if (/実在の地名|名古屋城/.test(note)) tags.push('実在の地名・歴史が題材');
        else if (/自作のオリジナル曲/.test(note)) tags.push('自作曲・人物は架空');
        if (/3DCG/.test(note)) tags.push('3DCG');
        if (/すべてプログラムで描いています|生成AIの絵は使っていません/.test(note)) tags.push('生成AIを使わず描画');
        const vertical = v && v.classList.contains('is-vertical');
        if (!fig.id) fig.id = 'sample-' + (card.id || 'g').replace(/^genre-/, '') + '-' + i;
        if (!genres.some((g) => g.id === card.id)) genres.push({ id: card.id, no, name });

        const mk = (cls, withNote) => {
            const b = document.createElement('button');
            b.type = 'button';
            b.className = cls;
            b.dataset.genre = card.id;
            b.setAttribute('aria-label', `${name}のサンプル${label ? '「' + label + '」' : ''}を再生（${dur}）`);
            b.innerHTML =
                `<span class="sg-pic${vertical ? ' is-vertical' : ''}"><img src="${poster}" alt="" loading="lazy" decoding="async">` +
                `<span class="sg-play" aria-hidden="true"></span>${dur ? `<span class="sg-dur">${dur}</span>` : ''}</span>` +
                `<span class="sg-meta"><span class="sg-genre">${no} ${name}</span>` +
                (label ? `<span class="sg-title">${label}</span>` : '') +
                (withNote && tags.length ? `<span class="sg-tags">${tags.map((t) => `<span class="sg-tag">${t}</span>`).join('')}</span>` : '') +
                (withNote && spec ? `<span class="sg-spec">${spec}</span>` : '') +
                (withNote ? `<span class="sg-note">${note}</span>` : '') + '</span>';
            b.addEventListener('click', () => open(fig));
            return b;
        };
        const li = document.createElement('li');
        li.dataset.order = String(i);
        li.dataset.genre = card.id;
        li.appendChild(mk('sg-item', true));
        grid.appendChild(li);
        /* カードの中は、プレイヤーの代わりに小さいサムネイルを置く */
        fig.insertBefore(mk('sg-mini', false), fig.firstChild);
    });

    /* 並び順：最初の3本だけ見せたい順（会社紹介60秒・餃子CM15秒・SNS縦型15秒）、
       残りはジャンル順。3分の採用や4分のMVが先頭に来ると「長い」印象に戻るため */
    const FEATURED = ['genre-company', 'genre-ad', 'genre-sns'];
    const lis = [...grid.children];
    const firstOf = (g) => lis.find((li) => li.dataset.genre === g);
    FEATURED.map(firstOf).filter(Boolean).reverse().forEach((li) => grid.insertBefore(li, grid.firstChild));

    /* ジャンルで絞り込み */
    const bar = document.querySelector('.sg-filter');
    if (bar) {
        const btn = (id, text) => {
            const b = document.createElement('button');
            b.type = 'button'; b.className = 'sg-chip'; b.textContent = text;
            b.setAttribute('aria-pressed', String(id === ''));
            b.addEventListener('click', () => {
                for (const c of bar.children) c.setAttribute('aria-pressed', String(c === b));
                for (const li of grid.children) li.hidden = !!id && li.dataset.genre !== id;
            });
            bar.appendChild(b);
        };
        btn('', 'すべて');
        genres.forEach((g) => btn(g.id, g.name));
    }
    /* 料金表と計算機は「料金を見る」で畳む（2026-12-21・本人了承）。ページが長い正体は
       動画ではなく、9枚それぞれに入っていた料金表と計算機だったため。
       印刷の時は開く（閉じたまま刷ると金額が1つも出ない） */
    for (const card of document.querySelectorAll('.genre')) {
        const parts = [...card.querySelectorAll(':scope > .genre-price-table, :scope > .genre-calc')];
        if (!parts.length) continue;
        const d = document.createElement('details');
        d.className = 'genre-fees';
        d.innerHTML = '<summary>料金を見る<span>尺ごとの料金表・見積り計算機</span></summary>';
        parts[0].before(d);
        parts.forEach((el) => d.appendChild(el));
    }
    window.addEventListener('beforeprint', () => {
        for (const d of document.querySelectorAll('details.genre-fees')) d.open = true;
    });
    document.getElementById('samples').hidden = false;
})();
