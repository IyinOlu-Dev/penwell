// Shared by every page: API calls, sign-in state, safe HTML and the header.

// Change this if your local backend runs on another port
const API_BASE_URL =
    location.hostname === 'localhost' || location.hostname === '127.0.0.1'
        ? 'http://127.0.0.1:8000'
        : '/api';

const TOKEN_KEY = 'access_token';

/* ---------- Safe HTML ----------
   html`...` escapes every inserted value, unless it was also made with html`...` */
class SafeHtml {
    constructor(text) { this.text = text; }
    toString() { return this.text; }
}

function escapeHtml(value) {
    return String(value)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#039;');
}

function toHtml(value) {
    if (value === null || value === undefined || value === false) return '';
    if (value instanceof SafeHtml) return value.text;
    if (Array.isArray(value)) return value.map(toHtml).join('');
    return escapeHtml(value);
}

function html(strings, ...values) {
    return new SafeHtml(strings.reduce((out, part, i) => out + toHtml(values[i - 1]) + part));
}

const $ = (id) => document.getElementById(id);

/* ---------- Icons ---------- */
const svg = (size, box, body) => new SafeHtml(
    `<svg width="${size}" height="${size}" viewBox="0 0 ${box} ${box}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${body}</svg>`);

const ICONS = {
    logo: (size = 26) => svg(size, 26, '<path d="M13 2 L21 12 L13 24 L5 12 Z" stroke-width="2"/><circle cx="13" cy="13" r="2.4" fill="#2747F5" stroke="none"/><path d="M13 15.5 V24" stroke-width="2"/>'),
    pen: svg(16, 16, '<path d="M2.5 13.5 L3.2 10.4 L10.8 2.8 a1.4 1.4 0 0 1 2 0 l0.4 0.4 a1.4 1.4 0 0 1 0 2 L5.6 12.8 Z"/>'),
    down: svg(12, 12, '<path d="M3 4.5 L6 7.5 L9 4.5"/>'),
    close: svg(14, 14, '<path d="M3 3 L11 11 M11 3 L3 11"/>'),
    back: svg(16, 16, '<path d="M13 8 H3 M7 4 L3 8 L7 12"/>'),
    forward: svg(16, 16, '<path d="M3 8 H13 M9 4 L13 8 L9 12"/>'),
    link: svg(16, 16, '<path d="M6.5 9.5 L9.5 6.5 M7 4.5 L8.5 3 a2.5 2.5 0 0 1 3.5 3.5 L10.5 8 M9 11.5 L7.5 13 a2.5 2.5 0 0 1 -3.5 -3.5 L5.5 8"/>'),
    bin: svg(16, 16, '<path d="M3 4.5 H13 M6.5 4.5 V3 H9.5 V4.5 M4.5 4.5 L5.2 13 H10.8 L11.5 4.5"/>'),
    // Filled by CSS when the button is pressed
    heart: new SafeHtml('<svg width="20" height="20" viewBox="0 0 20 20" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round" aria-hidden="true"><path d="M10 16.5 C5 13 2.5 10.4 2.5 7.4 C2.5 5.2 4.2 3.5 6.3 3.5 C7.8 3.5 9.2 4.4 10 5.7 C10.8 4.4 12.2 3.5 13.7 3.5 C15.8 3.5 17.5 5.2 17.5 7.4 C17.5 10.4 15 13 10 16.5 Z"/></svg>'),
};

/* ---------- Sign-in state ---------- */
// The user's id, read from the token. The server still checks the token on every request.
function getUserId() {
    const token = localStorage.getItem(TOKEN_KEY);
    if (!token) return null;
    try {
        return JSON.parse(atob(token.split('.')[1].replace(/-/g, '+').replace(/_/g, '/'))).sub || null;
    } catch {
        localStorage.removeItem(TOKEN_KEY);
        return null;
    }
}

function signInUrl(mode) {
    const here = (location.pathname.split('/').pop() || 'index.html') + location.search;
    return `auth.html?next=${encodeURIComponent(here)}${mode ? `&mode=${mode}` : ''}`;
}

function signOut() {
    localStorage.removeItem(TOKEN_KEY);
    location.href = 'index.html';
}

// Runs when the server says the sign-in has expired. Pages can replace it.
let onSessionEnd = () => location.reload();

/* ---------- API ---------- */
class ApiError extends Error {
    constructor(message, status) {
        super(message);
        this.status = status;
    }
}

function errorMessage(data, status) {
    if (status === 429) return 'Too many attempts. Wait a minute and try again.';
    const detail = data && data.detail;
    if (Array.isArray(detail) && detail.length) {
        // Validation errors: { loc: ["body", "password"], msg: "..." }
        const field = String(detail[0].loc?.at(-1) ?? '');
        return field ? `${field[0].toUpperCase()}${field.slice(1)}: ${detail[0].msg}` : detail[0].msg;
    }
    if (typeof detail === 'string') return detail;
    return 'Something went wrong on the server. Please try again.';
}

// Returns { data, headers }, or throws an ApiError with a readable message
async function api(path, { method = 'GET', body } = {}) {
    const token = localStorage.getItem(TOKEN_KEY);
    const headers = {};
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    if (token) headers.Authorization = `Bearer ${token}`;

    let response;
    try {
        response = await fetch(API_BASE_URL + path, {
            method, headers, body: body === undefined ? undefined : JSON.stringify(body),
        });
    } catch {
        throw new ApiError("Can't reach the server. Check your connection and try again.", 0);
    }

    const data = await response.json().catch(() => null);   // a 204 or a proxy error has no JSON
    if (!response.ok) {
        if (response.status === 401 && token && path !== '/login') {
            // Don't remove a newer token saved by another tab
            if (localStorage.getItem(TOKEN_KEY) === token) localStorage.removeItem(TOKEN_KEY);
            onSessionEnd();
        }
        throw new ApiError(errorMessage(data, response.status), response.status);
    }
    return { data, headers: response.headers };
}

const postPath = (id) => `/posts/${encodeURIComponent(id)}`;

// The API switches a like on or off, so read the post back to get the true state
async function toggleLike(id) {
    await api(`/post/${encodeURIComponent(id)}/like`, { method: 'POST' });
    const { data } = await api(postPath(id));
    return { likes: data.likes, liked_by_me: data.liked_by_me };
}

/* ---------- Shared pieces ---------- */
const initial = (name) => (name || '?')[0].toUpperCase();
const readTime = (post) => `${post.read_minutes} min read`;
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function formatDate(value, options = { month: 'short', day: 'numeric', year: 'numeric' }) {
    return new Date(value).toLocaleDateString('en-US', options);
}

function notice(kind, text, extra) {
    return html`<div class="notice ${kind}" role="${kind === 'error' ? 'alert' : 'status'}"><span class="text">${text}</span>${extra}</div>`;
}

function confirmDelete(text) {
    return html`
        <div class="notice error" role="alertdialog" aria-label="Confirm delete">
            <span class="text">${text}</span>
            <button type="button" class="btn small" data-action="keep">Keep it</button>
            <button type="button" class="btn small danger-solid" data-action="delete">Delete</button>
        </div>`;
}

/* ---------- Header ---------- */
function renderHeader(user) {
    const header = document.querySelector('.site-header[data-page]');
    if (!header) return;
    const page = header.dataset.page;
    const signedIn = !!getUserId();
    const link = (href, name, text) =>
        html`<a href="${href}" ${page === name ? html`aria-current="page"` : ''}>${text}</a>`;

    header.innerHTML = html`
        <nav class="wrap site-nav" aria-label="Main">
            <a class="brand" href="index.html">${ICONS.logo()}Penwell</a>
            <div class="nav-links">
                ${link('index.html', 'feed', 'Feed')}
                ${signedIn && link('posts.html', 'desk', 'Your posts')}
            </div>
            <div class="nav-actions">
                ${signedIn ? html`
                    <a class="btn primary" href="create-post.html">${ICONS.pen}Write</a>
                    <details class="account">
                        <summary aria-label="Account menu"><span class="avatar">${user ? initial(user.username) : ''}</span>${ICONS.down}</summary>
                        <div class="account-menu">
                            ${user && html`<p>Signed in as <strong>${user.username}</strong></p>`}
                            <a href="posts.html">Your posts</a>
                            <button type="button" data-action="sign-out">Sign out</button>
                        </div>
                    </details>` : html`
                    <a class="btn plain" href="${signInUrl()}">Sign in</a>
                    <a class="btn dark" href="${signInUrl('register')}">Start writing</a>`}
            </div>
        </nav>`;
}

document.addEventListener('click', (e) => {
    if (e.target.closest('[data-action="sign-out"]')) return signOut();
    const menu = document.querySelector('.account[open]');
    if (menu && !menu.contains(e.target)) menu.open = false;
});
document.addEventListener('keydown', (e) => {
    const menu = document.querySelector('.account[open]');
    if (e.key === 'Escape' && menu) {
        menu.open = false;
        menu.querySelector('summary').focus();
    }
});

// The signed-in user, or null. Pages with a header or a welcome message wait for this.
const currentUser = getUserId() && document.querySelector('.site-header[data-page]')
    ? api('/user/me').then(({ data }) => data, () => null)
    : Promise.resolve(null);

renderHeader(null);
currentUser.then((user) => user && renderHeader(user));
