/* 相談フォーム（index.html の #contact-form）。2026-12-30。
   Formspree へ画面を移らずに送り、結果をその場に出す。
   ・送れたと Formspree が答えた時だけ「届きました」と言う
   ・失敗した時は、書いた内容を消さずにメールへ案内する
   JS が動かない端末では、ふつうのフォームとして Formspree の画面へ移る。
   入力された内容は計測（funnel.js）には送らない */
(() => {
    const form = document.getElementById('contact-form');
    if (!form) return;
    const btn = form.querySelector('.cform-send');
    const msg = document.getElementById('cform-msg');
    const label = btn.textContent;
    const say = (text, bad) => {
        msg.textContent = text;
        msg.classList.toggle('is-bad', !!bad);
        msg.focus();
    };
    /* 料金ページの計算機から来た時は、選んだ内容を入れておく（assets/pricing.js が預ける）。
       一度読んだら消す。書きかけがあれば上書きしない */
    const from = document.getElementById('cform-from');
    const fill = () => {
        let picked = null;
        try {
            picked = sessionStorage.getItem('so-creative.inquiry');
            sessionStorage.removeItem('so-creative.inquiry');
        } catch { /* 預けられない端末。手で書いてもらう */ }
        const box = form.elements.message;
        if (!picked || box.value.trim()) return;
        box.value = picked;
        box.rows = 16;
        from.hidden = false;
    };
    fill();
    form.addEventListener('submit', async (e) => {
        e.preventDefault();
        if (btn.disabled) return;
        btn.disabled = true;
        btn.textContent = '送っています…';
        msg.textContent = '';
        let ok = false;
        const stop = new AbortController();
        const timer = setTimeout(() => stop.abort(), 20000);
        try {
            const res = await fetch(form.action, {
                method: 'POST', body: new FormData(form),
                headers: { Accept: 'application/json' }, signal: stop.signal,
            });
            ok = res.ok;
        } catch { /* 通信できなかった。下の失敗の案内を出す */ }
        clearTimeout(timer);
        btn.disabled = false;
        btn.textContent = label;
        if (ok) {
            form.reset();
            from.hidden = true;
            say('お送りいただき、ありがとうございます。3営業日以内（土日祝を除く）にお返事します。');
        } else {
            say('送信を確認できませんでした。書いた内容は残っています。お手数ですが、もう一度お試しいただくか、下のメールアドレスへお送りください。', true);
        }
    });
})();
