// Frontend tests. Run with: node --test tests/frontend/
// app.js is loaded into a sandbox with a fake document, so no browser is needed.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import vm from 'node:vm';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..');
const FRONTEND = path.join(ROOT, 'frontend');
const read = (f) => readFileSync(path.join(FRONTEND, f), 'utf8');

function loadApp({ token = null, hostname = 'penwell.olucodes.com', pathname = '/post.html', search = '?id=abc' } = {}) {
    const store = new Map(token ? [['access_token', token]] : []);
    const ctx = {
        console,
        atob: globalThis.atob,
        localStorage: {
            getItem: (k) => (store.has(k) ? store.get(k) : null),
            setItem: (k, v) => store.set(k, String(v)),
            removeItem: (k) => store.delete(k),
        },
        location: { hostname, pathname, search, href: '', reload() {} },
        document: { querySelector: () => null, getElementById: () => null, addEventListener() {} },
        fetch: async () => { throw new Error('no network in tests'); },
    };
    vm.createContext(ctx);
    // const/let/class at the top level of a script are not globals, so expose them explicitly
    vm.runInContext(read('app.js') + `
        ;globalThis.__t = { escapeHtml, html, SafeHtml, toHtml, errorMessage, getUserId, signInUrl, API_BASE_URL, TOKEN_KEY };`, ctx);
    return { t: ctx.__t, store };
}

const jwtWith = (payload) =>
    `${Buffer.from('{"alg":"HS256"}').toString('base64url')}.${Buffer.from(JSON.stringify(payload)).toString('base64url')}.sig`;

// Seeded PRNG (mulberry32) so failures reproduce
function rng(seed) {
    return () => {
        seed |= 0; seed = (seed + 0x6D2B79F5) | 0;
        let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
        t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
        return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
}
const ALPHABET = ['<', '>', '&', '"', "'", '`', '/', '=', ' ', 'a', 'Z', '0', 'é', '😀', '\n', '&amp;', '&lt;', 'script', 'onerror'];
function randomString(r, max = 40) {
    let s = '';
    const n = Math.floor(r() * max);
    for (let i = 0; i < n; i++) s += ALPHABET[Math.floor(r() * ALPHABET.length)];
    return s;
}
const unescapeHtml = (s) => s.replace(/&#039;/g, "'").replace(/&quot;/g, '"').replace(/&gt;/g, '>').replace(/&lt;/g, '<').replace(/&amp;/g, '&');

// ---------- escaping ----------

test('escapeHtml escapes the five HTML-special characters', () => {
    const { t } = loadApp();
    assert.equal(t.escapeHtml(`<a href="x" onclick='y'>&</a>`),
        '&lt;a href=&quot;x&quot; onclick=&#039;y&#039;&gt;&amp;&lt;/a&gt;');
});

test('escapeHtml property: output has no raw specials and round-trips (5000 random strings)', () => {
    const { t } = loadApp();
    const r = rng(42);
    for (let i = 0; i < 5000; i++) {
        const s = randomString(r);
        const e = t.escapeHtml(s);
        assert.ok(!/[<>"']/.test(e), `raw special char left in ${JSON.stringify(e)}`);
        assert.ok(!/&(?!(amp|lt|gt|quot|#039);)/.test(e), `bare ampersand in ${JSON.stringify(e)}`);
        assert.equal(unescapeHtml(e), s);
    }
});

test('html`` escapes every interpolated value', () => {
    const { t } = loadApp();
    const evil = '<img src=x onerror=alert(1)>';
    assert.equal(String(t.html`<p>${evil}</p>`), '<p>&lt;img src=x onerror=alert(1)&gt;</p>');
    assert.equal(String(t.html`<a title="${'" onmouseover="x'}">`), '<a title="&quot; onmouseover=&quot;x">');
});

test('html`` keeps nested html`` and flattens arrays', () => {
    const { t } = loadApp();
    const inner = t.html`<b>${'<i>'}</b>`;
    assert.equal(String(t.html`<p>${inner}</p>`), '<p><b>&lt;i&gt;</b></p>');
    assert.equal(String(t.html`<ul>${['<1>', t.html`<li>2</li>`]}</ul>`), '<ul>&lt;1&gt;<li>2</li></ul>');
});

test('html`` drops null, undefined and false but keeps 0', () => {
    const { t } = loadApp();
    assert.equal(String(t.html`[${null}${undefined}${false}${0}]`), '[0]');
});

test('html`` property: random attacker text never yields a tag (5000 cases)', () => {
    const { t } = loadApp();
    const r = rng(7);
    for (let i = 0; i < 5000; i++) {
        const out = String(t.html`<div class="post">${randomString(r)}</div>`);
        assert.equal((out.match(/</g) || []).length, 2, out);
    }
});

// ---------- API helpers ----------

test('errorMessage: 429, validation list, plain string, unknown', () => {
    const { t } = loadApp();
    assert.match(t.errorMessage(null, 429), /Too many attempts/);
    assert.equal(t.errorMessage({ detail: [{ loc: ['body', 'password'], msg: 'too short' }] }, 422), 'Password: too short');
    assert.equal(t.errorMessage({ detail: [{ loc: [], msg: 'bad' }] }, 422), 'bad');
    assert.equal(t.errorMessage({ detail: 'Post not found' }, 404), 'Post not found');
    assert.match(t.errorMessage(null, 500), /Something went wrong/);
});

test('API base URL is /api in production and :8000 locally', () => {
    assert.equal(loadApp().t.API_BASE_URL, '/api');
    assert.equal(loadApp({ hostname: 'localhost' }).t.API_BASE_URL, 'http://127.0.0.1:8000');
    assert.equal(loadApp({ hostname: '127.0.0.1' }).t.API_BASE_URL, 'http://127.0.0.1:8000');
});

test('getUserId reads sub from the token', () => {
    const { t } = loadApp({ token: jwtWith({ sub: 'user-123', exp: 1 }) });
    assert.equal(t.getUserId(), 'user-123');
});

test('getUserId with no token is null', () => {
    assert.equal(loadApp().t.getUserId(), null);
});

for (const bad of ['garbage', 'a.b.c', 'x.%%%.y', '']) {
    test(`getUserId clears a malformed token (${JSON.stringify(bad)})`, () => {
        const { t, store } = loadApp({ token: bad });
        assert.equal(t.getUserId(), null);
        if (bad) assert.equal(store.has('access_token'), false);
    });
}

test('getUserId handles base64url characters (- and _) in the payload', () => {
    // sub chosen so the base64url payload contains '-' or '_'
    let sub = '';
    for (let i = 0; i < 200 && !/[-_]/.test(Buffer.from(JSON.stringify({ sub })).toString('base64url')); i++) sub += '?>~';
    const { t } = loadApp({ token: jwtWith({ sub }) });
    assert.equal(t.getUserId(), sub);
});

test('signInUrl sends the user back to the current page', () => {
    const { t } = loadApp({ pathname: '/post.html', search: '?id=1f2e-3d' });
    assert.equal(t.signInUrl(), 'auth.html?next=post.html%3Fid%3D1f2e-3d');
    assert.equal(t.signInUrl('register'), 'auth.html?next=post.html%3Fid%3D1f2e-3d&mode=register');
});

// ---------- open-redirect guard in auth.js ----------

const nextCheck = (() => {
    const src = read('auth.js');
    const m = src.match(/const next = (\/.+\/)\.test\(params\.get\('next'\) \|\| ''\) && !params\.get\('next'\)\.startsWith\('auth\.html'\)/);
    assert.ok(m, 'could not find the next= check in auth.js');
    const re = vm.runInNewContext(m[1]);
    return (v) => (re.test(v || '') && !v.startsWith('auth.html') ? v : 'index.html');
})();

for (const [input, expected] of [
    ['post.html?id=0f8c-11aa', 'post.html?id=0f8c-11aa'],
    ['create-post.html', 'create-post.html'],
    ['index.html?page=2', 'index.html?page=2'],
    ['https://evil.example/', 'index.html'],
    ['//evil.example', 'index.html'],
    ['javascript:alert(1)', 'index.html'],
    ['JavaScript:alert(1)//.html', 'index.html'],
    ['post.html#<script>', 'index.html'],
    ['../../etc/passwd.html', 'index.html'],
    ['auth.html', 'index.html'],
    ['auth.html?next=x.html', 'index.html'],
    ['post.html\nLocation: evil', 'index.html'],
    ['', 'index.html'],
    [null, 'index.html'],
]) {
    test(`next=${JSON.stringify(input)} -> ${expected}`, () => assert.equal(nextCheck(input), expected));
}

test('open-redirect guard property: random input never leaves the site (5000 cases)', () => {
    const r = rng(99);
    const parts = ['http', 's', ':', '/', '/', 'evil', '.', 'html', '?', 'a=b', '&', '\\', '@', '#', 'javascript', '%2F', 'post'];
    for (let i = 0; i < 5000; i++) {
        let s = '';
        for (let j = Math.floor(r() * 8); j > 0; j--) s += parts[Math.floor(r() * parts.length)];
        const out = nextCheck(s);
        assert.ok(!/[:\/\\@#%]/.test(out), `would redirect to ${JSON.stringify(out)}`);
    }
});

// ---------- static check: every innerHTML gets escaped markup ----------

test('every innerHTML assignment uses html``, notice(), confirmDelete() or an empty string', () => {
    const problems = [];
    let count = 0;
    for (const f of readdirSync(FRONTEND).filter((n) => n.endsWith('.js'))) {
        const src = read(f);
        const re = /\.innerHTML\s*=\s*/g;
        let m;
        while ((m = re.exec(src))) {
            count++;
            const rhs = src.slice(m.index + m[0].length, m.index + m[0].length + 400);
            const ok = /^(html`|notice\(|confirmDelete\(|''|""|page > 1\s*\?\s*html`[\s\S]*?:\s*html`)/.test(rhs);
            if (!ok) problems.push(`${f}: ${rhs.split('\n')[0]}`);
        }
    }
    assert.ok(count >= 20, `only found ${count} innerHTML assignments`);
    assert.deepEqual(problems, []);
});

test('no eval, new Function, document.write or outerHTML in the frontend', () => {
    for (const f of readdirSync(FRONTEND).filter((n) => n.endsWith('.js'))) {
        const src = read(f);
        assert.ok(!/\beval\(|new Function\(|document\.write\(|\.outerHTML\s*=|insertAdjacentHTML/.test(src), f);
    }
});

test('every HTML page loads app.js before its page script', () => {
    for (const f of readdirSync(FRONTEND).filter((n) => n.endsWith('.html'))) {
        const scripts = [...read(f).matchAll(/<script[^>]*src="([^"]+)"/g)].map((m) => m[1]);
        if (!scripts.length) continue;
        assert.equal(scripts[0], 'app.js', `${f} loads ${scripts.join(', ')}`);
    }
});
