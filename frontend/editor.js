// create-post.html: write a new post, or edit one with ?id=...
//
// Drafts save to the server by themselves. A published post only changes when the
// writer presses the button, so half-finished edits never go live. Unsaved text is
// also kept on this device, so an expired sign-in or a closed tab loses nothing.
const LIMITS = { titleMin: 3, titleMax: 100, contentMin: 10, contentMax: 50000 };
const AUTOSAVE_DELAY = 2000;

let postId = new URLSearchParams(location.search).get('id');
const me = getUserId();
const titleBox = $('post-title');
const contentBox = $('post-content');
const saveButton = $('save');
const message = $('message');

let saved = { title: '', content: '', published: false };   // what the server has
let savedAt = null;
let saving = null;        // the save in progress, if any
let failed = false;
let expired = false;
let closed = false;       // set once the post is deleted or we are leaving
let timer = null;

const backupKey = () => `penwell_draft:${me}:${postId || 'new'}`;
const length = (text) => [...text].length;   // count emoji as one, like the server does
const chosenPublished = () => $('published').checked;

// Titles are one line, even though the box wraps
const current = () => ({
    title: titleBox.value.replace(/\s+/g, ' ').trim(),
    content: contentBox.value,
    published: chosenPublished(),
});
const textChanged = (a, b) => a.title !== b.title || a.content !== b.content;

function isValid({ title, content }) {
    return length(title) >= LIMITS.titleMin && length(title) <= LIMITS.titleMax
        && length(content.trim()) >= LIMITS.contentMin && length(content) <= LIMITS.contentMax;
}

/* ---------- Copy on this device ---------- */
function writeBackup() {
    const now = current();
    try {
        if (textChanged(now, saved) && (now.title || now.content.trim())) {
            localStorage.setItem(backupKey(), JSON.stringify({ title: titleBox.value, content: now.content }));
        } else {
            localStorage.removeItem(backupKey());
        }
    } catch { /* storage is full or blocked */ }
}

function readBackup() {
    try {
        return JSON.parse(localStorage.getItem(backupKey()));
    } catch {
        return null;
    }
}

/* ---------- Display ---------- */
function statusText(now) {
    const state = saved.published ? 'Published' : 'Draft';
    if (expired) return 'Not saved · signed out';
    if (saving) return 'Saving…';
    if (failed) return 'Not saved';
    if (textChanged(now, saved)) return postId ? `${state} · unsaved changes` : 'Not saved yet';
    if (!postId) return 'New post';
    if (!savedAt) return `${state} · no unsaved changes`;
    const minutes = Math.floor((Date.now() - savedAt) / 60000);
    return `${state} · saved ${minutes < 1 ? 'just now' : `${plural(minutes, 'minute', 'minutes')} ago`}`;
}

function buttonText(now) {
    if (now.published) return saved.published ? 'Save changes' : 'Publish';
    return saved.published ? 'Move to drafts' : 'Save draft';
}

function refresh() {
    const now = current();
    const titleLength = length(now.title);
    const contentLength = length(now.content);
    const words = now.content.trim() ? now.content.trim().split(/\s+/).length : 0;

    $('title-count').textContent = titleLength < LIMITS.titleMin ? `At least ${LIMITS.titleMin} characters` : `${titleLength} / ${LIMITS.titleMax}`;
    $('title-count').classList.toggle('bad', titleLength > LIMITS.titleMax);

    const tooLong = contentLength > LIMITS.contentMax;
    $('content-note').textContent = tooLong
        ? `${contentLength.toLocaleString()} characters. The limit is ${LIMITS.contentMax.toLocaleString()}.`
        : length(now.content.trim()) < LIMITS.contentMin
            ? `Write at least ${LIMITS.contentMin} characters to save`
            : `${plural(words, 'word', 'words')} · about ${Math.max(1, Math.round(words / 220))} min read`;
    $('content-note').classList.toggle('bad', tooLong);

    $('save-status').textContent = statusText(now);
    saveButton.textContent = buttonText(now);
    saveButton.disabled = !isValid(now) || expired || closed;
    $('ask-delete').hidden = !postId;

    titleBox.style.height = 'auto';
    titleBox.style.height = `${titleBox.scrollHeight}px`;
}

function showExpired() {
    expired = true;
    clearTimeout(timer);
    writeBackup();
    message.innerHTML = html`
        <div class="notice warn" role="alert">
            <span class="text"><strong>You were signed out.</strong> Your writing is kept on this device, so nothing is lost. Sign in again to save it.</span>
            <a class="btn dark" href="${signInUrl()}">Sign in to save</a>
        </div>`;
    refresh();
}
onSessionEnd = showExpired;

/* ---------- Saving ---------- */
// Saves one at a time. `published` is only sent when the writer presses the button.
async function save({ manual }) {
    clearTimeout(timer);
    while (saving) await saving;
    const now = current();
    if (closed || expired || !isValid(now)) return false;
    if (!manual && (saved.published || !textChanged(now, saved))) return false;

    const body = { title: now.title, content: now.content };
    if (manual) body.published = now.published;

    saving = (async () => {
        try {
            const { data } = postId
                ? await api(postPath(postId), { method: 'PATCH', body })
                : await api('/posts', { method: 'POST', body });
            if (!postId) {
                localStorage.removeItem(backupKey());   // was stored under "new"
                postId = data.id;
                history.replaceState(null, '', `create-post.html?id=${postId}`);
                document.title = 'Edit post - Penwell';
            }
            saved = { title: data.title, content: data.content, published: data.published };
            savedAt = Date.now();
            failed = false;
            message.innerHTML = '';
            return true;
        } catch (error) {
            failed = true;
            if (error.status !== 401) {
                message.innerHTML = notice('error', `${error.message} Your writing is kept on this device.`);
            }
            return false;
        }
    })();
    refresh();
    const ok = await saving;
    saving = null;
    writeBackup();
    refresh();
    if (ok && textChanged(current(), saved)) scheduleAutosave();   // typed while it was saving
    return ok;
}

function scheduleAutosave() {
    clearTimeout(timer);
    if (!saved.published && !expired && !closed) timer = setTimeout(() => save({ manual: false }), AUTOSAVE_DELAY);
}

function onEdit() {
    failed = false;
    writeBackup();
    refresh();
    scheduleAutosave();
}

titleBox.addEventListener('input', onEdit);
contentBox.addEventListener('input', onEdit);
titleBox.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault();
        contentBox.focus();
    }
});
document.querySelectorAll('[name="visibility"]').forEach((radio) => radio.addEventListener('change', refresh));
window.addEventListener('resize', refresh);
setInterval(() => savedAt && refresh(), 30000);

saveButton.addEventListener('click', async () => {
    saveButton.disabled = true;
    const ok = await save({ manual: true });
    if (ok && saved.published && !textChanged(current(), saved)) {
        closed = true;
        location.href = `post.html?id=${postId}`;
    } else {
        refresh();
    }
});

/* ---------- Deleting ---------- */
$('ask-delete').addEventListener('click', () => {
    $('confirm').innerHTML = confirmDelete('Delete this post for good? This can’t be undone.');
    $('confirm').querySelector('[data-action="keep"]').focus();
});

$('confirm').addEventListener('click', async (e) => {
    const button = e.target.closest('[data-action]');
    if (!button) return;
    if (button.dataset.action === 'keep') {
        $('confirm').innerHTML = '';
        return $('ask-delete').focus();
    }
    button.disabled = true;
    clearTimeout(timer);
    while (saving) await saving;
    try {
        await api(postPath(postId), { method: 'DELETE' });
        closed = true;
        clearTimeout(timer);
        localStorage.removeItem(backupKey());
        location.href = 'posts.html';
    } catch (error) {
        button.disabled = false;
        if (error.status !== 401) message.innerHTML = notice('error', error.message);
    }
});

/* ---------- Start ---------- */
function fill({ title, content }) {
    titleBox.value = title;
    contentBox.value = content;
}

function restoreBackup() {
    const backup = readBackup();
    if (!backup || typeof backup.title !== 'string' || typeof backup.content !== 'string') return;
    fill(backup);
    if (!textChanged(current(), saved)) return localStorage.removeItem(backupKey());
    message.innerHTML = notice('', 'We brought back unsaved writing from this device.',
        html`<button type="button" class="btn small" id="discard">Discard it</button>`);
    $('discard').addEventListener('click', () => {
        clearTimeout(timer);
        localStorage.removeItem(backupKey());
        fill(saved);
        message.innerHTML = '';
        refresh();
    });
}

function showProblem(title, text) {
    $('editor').innerHTML = html`<div class="empty"><h1>${title}</h1><p>${text}</p><a class="btn strong" href="posts.html">Go to your posts</a></div>`;
    $('save-status').textContent = '';
    saveButton.hidden = true;
}

async function start() {
    if (postId) {
        document.title = 'Edit post - Penwell';
        let post;
        try {
            post = (await api(postPath(postId))).data;
        } catch (error) {
            if (error.status === 404 || error.status === 422) {
                // An expired sign-in also hides drafts, so check that first
                try {
                    await api('/user/me');
                } catch (check) {
                    if (check.status === 401) return location.replace(signInUrl());
                }
                return showProblem('Post not found', 'It may have been deleted, or it belongs to someone else.');
            }
            return showProblem('Could not open this post', error.message);
        }
        if (post.user_id !== me) return showProblem('This is not your post', 'You can only edit posts you wrote.');
        saved = { title: post.title, content: post.content, published: post.published };
        $(post.published ? 'published' : 'draft').checked = true;
        fill(saved);
    }
    restoreBackup();
    $('editor').hidden = false;
    $('loading').hidden = true;
    refresh();
    if (!postId && !titleBox.value) titleBox.focus();
}

if (me) start();
else location.replace(signInUrl());
