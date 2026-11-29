/* 全部まとめて走らせる。

     node tests/run.mjs

   配信サーバーは自分で立てて、終わったら落とす（2026-09-24）。
   それまでは手で立てる前提だったので、立てっぱなしのサーバーが毎回残っていた。
   すでに BASE のポートが応答していれば、そちらを使って立てない
   （手で立てて開発している最中に、横から落とさないため）。

   BASE で配信先を変えられる（本番に当てるときは BASE=https://... ）。
   外のホストを指しているときは、当然こちらでは立てない。 */
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = join(HERE, '..');
const SUITES = ['pricing.mjs', 'header.mjs', 'content.mjs', 'funnel.mjs', 'a11y.mjs'];
const BASE = process.env.BASE || 'http://127.0.0.1:8899';

const alive = async () => {
    try {
        const c = AbortSignal.timeout(1500);
        /* 本文は最後まで読み切る。読まずに放っておくと、python の http.server が
           接続を閉じたときに Node 22.23 の fetch（undici）が内部の assert で落ち、
           テストが1本も始まらないまま終わっていた（2026-11-23） */
        const r = await fetch(`${BASE}/index.html`, { signal: c });
        await r.arrayBuffer();
        return true;
    } catch { return false; }
};

/* 立てたときだけ落とす。手で立っていたものには触らない */
let server = null;
async function serve() {
    if (await alive()) return '（すでに動いているものを使う）';
    const u = new URL(BASE);
    if (!['127.0.0.1', 'localhost'].includes(u.hostname)) {
        return '（外のホストなので立てない）';
    }
    server = spawn('python3', ['-m', 'http.server', u.port || '80', '--directory', ROOT],
        { stdio: 'ignore', detached: false });
    for (let i = 0; i < 40; i += 1) {          // 最大4秒待つ
        await new Promise((r) => setTimeout(r, 100));
        if (await alive()) return '（このプロセスで立てた）';
    }
    throw new Error(`${BASE} が立ち上がらない`);
}

function stop() {
    if (!server) return;
    try { server.kill('SIGTERM'); } catch { /* noop */ }
    server = null;
}
/* 途中で落ちても残さない */
for (const sig of ['SIGINT', 'SIGTERM']) process.on(sig, () => { stop(); process.exit(130); });
process.on('exit', stop);

console.log(`配信先 ${BASE} ${await serve()}`);

let failed = 0;
try {
    for (const s of SUITES) {
        const out = await new Promise((res) => {
            const c = spawn('node', [join(HERE, s)], { env: process.env });
            let buf = '';
            c.stdout.on('data', (d) => { buf += d; });
            c.stderr.on('data', (d) => { buf += d; });
            c.on('close', (code) => res({ code, buf }));
        });
        const line = out.buf.split('\n').filter(l => l.startsWith('RESULT')).pop() || '(結果行なし)';
        console.log(`${s.padEnd(14)} ${line}`);
        if (out.code !== 0) {
            failed += 1;
            const fails = out.buf.split('\n').filter(l => l.startsWith('FAIL'));
            /* 結果行が出ないまま落ちた（例外で止まった）ときは、最後の数行を出す。
               2026-11-29、4本が「(結果行なし)」だけで落ち、理由が分からなかった */
            console.log(fails.length ? fails.join('\n') : out.buf.trim().split('\n').slice(-12).join('\n'));
        }
    }
} finally {
    stop();
}
console.log(failed ? `\n${failed} スイートが FAILED` : '\nすべてのスイートが PASS');
process.exit(failed ? 1 : 0);
