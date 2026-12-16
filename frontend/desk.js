// posts.html: everything the signed-in user has written
const me = getUserId();
const desk = $('desk');
const FILTERS = {
    all: { label: 'All', test: () => true, empty: 'You have not written anything yet.' },
    published: { label: 'Published', test: (post) => post.published, empty: 'You have not published anything yet.' },
    drafts: { label: 'Drafts', test: (post) => !post.published, empty: 'No drafts right now.' },
};
let account = null;
let filter = 'all';
let confirming = null;
let error = '';

onSessionEnd = () => location.replace(signInUrl());

function row(post) {
    return html`
        <tr data-id="${post.id}">
            <th scope="row"><a href="post.html?id=${post.id}">${post.title}</a>${readTime(post)}</th>
            <td><span class="chip ${post.published ? 'published' : 'draft'}">${post.published ? 'Published' : 'Draft'}</span></td>
            <td data-label="Created">${formatDate(post.created_at)}</td>
            <td class="num" data-label="Likes">${post.published ? post.likes : '—'}</td>
            <td>
                <div class="row-actions">
                    <a class="btn small" href="create-post.html?id=${post.id}" aria-label="Edit ${post.title}">Edit</a>
                    <button type="button" class="btn small" data-action="publish" aria-label="${post.published ? 'Unpublish' : 'Publish'} ${post.title}">${post.published ? 'Unpublish' : 'Publish'}</button>
                    <button type="button" class="btn small icon danger" data-action="ask-delete" aria-label="Delete ${post.title}">${ICONS.bin}</button>
                </div>
            </td>
        </tr>`;
}

function render() {
    const { posts } = account;
    const published = posts.filter(FILTERS.published.test);
    const shown = posts.filter(FILTERS[filter].test);
    const target = posts.find((post) => post.id === confirming);

    desk.innerHTML = html`
        <div class="desk-head">
            <span class="avatar large" aria-hidden="true">${initial(account.username)}</span>
            <div>
                <h1>Your posts</h1>
                <p>${account.username} · ${account.email} · writing here since ${formatDate(account.created_at, { month: 'long', year: 'numeric' })}</p>
            </div>
        </div>
        <div class="stats">
            <div class="stat"><strong>${published.length}</strong>Published</div>
            <div class="stat"><strong>${posts.length - published.length}</strong>Drafts</div>
            <div class="stat"><strong>${published.reduce((sum, post) => sum + post.likes, 0)}</strong>Likes on published posts</div>
        </div>
        <div class="tabs" role="group" aria-label="Filter posts">
            ${Object.entries(FILTERS).map(([key, { label, test }]) => html`
                <button type="button" class="btn" data-filter="${key}" aria-pressed="${String(key === filter)}">${label} <span>${posts.filter(test).length}</span></button>`)}
        </div>
        ${error && notice('error', error)}
        ${target && confirmDelete(`Delete “${target.title}” for good? This can’t be undone.`)}
        ${shown.length ? html`
        <div class="table-box">
            <table class="posts-table">
                <thead><tr><th scope="col">Post</th><th scope="col">Status</th><th scope="col">Created</th><th scope="col" class="num">Likes</th><th scope="col" class="num">Actions</th></tr></thead>
                <tbody>${shown.map(row)}</tbody>
            </table>
        </div>` : html`
        <div class="empty"><p>${FILTERS[filter].empty}</p><a class="btn primary" href="create-post.html">Write a post</a></div>`}`;
}

async function load() {
    try {
        account = (await api(`/user/posts/${me}`)).data;
        render();
    } catch (err) {
        if (err.status === 401) return;   // already going to the sign-in page
        desk.innerHTML = notice('error', err.message, html`<button type="button" class="btn small" data-action="retry">Try again</button>`);
    }
}

desk.addEventListener('click', async (e) => {
    const tab = e.target.closest('[data-filter]');
    if (tab) {
        filter = tab.dataset.filter;
        confirming = null;
        render();
        return desk.querySelector(`[data-filter="${filter}"]`).focus();
    }

    const button = e.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'retry') return load();

    const id = button.closest('[data-id]')?.dataset.id ?? confirming;
    error = '';
    if (action === 'ask-delete') {
        confirming = id;
        render();
        const keep = desk.querySelector('[data-action="keep"]');
        keep.scrollIntoView({ block: 'center' });
        return keep.focus({ preventScroll: true });
    }
    if (action === 'keep') {
        confirming = null;
        render();
        return desk.querySelector(`[data-id="${id}"] [data-action="ask-delete"]`)?.focus();
    }

    button.disabled = true;
    try {
        if (action === 'publish') {
            const post = account.posts.find((item) => item.id === id);
            const { data } = await api(postPath(id), { method: 'PATCH', body: { published: !post.published } });
            Object.assign(post, data);
        } else if (action === 'delete') {
            await api(postPath(id), { method: 'DELETE' });
            account.posts = account.posts.filter((item) => item.id !== id);
            confirming = null;
        }
    } catch (err) {
        error = err.message;
    }
    render();
    desk.querySelector(`[data-id="${id}"] [data-action="publish"]`)?.focus();
});

if (me) load();
else location.replace(signInUrl());
