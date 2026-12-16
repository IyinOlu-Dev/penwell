// index.html: the latest published posts
const PAGE_SIZE = 10;
const page = Math.max(1, parseInt(new URLSearchParams(location.search).get('page'), 10) || 1);
const me = getUserId();

const feed = $('feed');
const prompt = $('prompt');
let posts = [];
let hasMore = false;
let confirming = null;   // id of the post waiting for delete confirmation

function likeButton(post) {
    return html`
        <button type="button" class="like" data-action="like" aria-pressed="${String(post.liked_by_me)}"
                aria-label="Like ${post.title}, ${plural(post.likes, 'like', 'likes')}">${ICONS.heart}${post.likes}</button>`;
}

function postItem(post) {
    const url = `post.html?id=${post.id}`;
    const isMine = post.user_id === me;
    return html`
        <li data-id="${post.id}">
            <article>
                <div class="byline">
                    <span class="avatar small" aria-hidden="true">${initial(post.author)}</span>
                    <span class="name">${post.author}</span>
                    <span aria-hidden="true">·</span>
                    <time datetime="${post.created_at}">${formatDate(post.created_at)}</time>
                    <span aria-hidden="true">·</span>
                    <span>${readTime(post)}</span>
                </div>
                <h2><a href="${url}">${post.title}</a></h2>
                <p class="snippet">${post.snippet}</p>
                ${confirming === post.id ? confirmDelete('Delete this post for good? Its likes go with it.') : html`
                <div class="post-actions">
                    ${likeButton(post)}
                    <a class="read" href="${url}">Read post</a>
                    ${isMine && html`
                        <span class="spacer"></span>
                        <span class="mine">Your post</span>
                        <a class="btn small" href="create-post.html?id=${post.id}">Edit</a>
                        <button type="button" class="btn small danger" data-action="ask-delete">Delete</button>`}
                </div>`}
            </article>
        </li>`;
}

function pageButton(label, target, enabled, style) {
    return enabled
        ? html`<a class="btn ${style}" href="index.html${target > 1 ? `?page=${target}` : ''}">${label}</a>`
        : html`<button type="button" class="btn" disabled>${label}</button>`;
}

function render() {
    if (!posts.length) {
        feed.innerHTML = page > 1
            ? html`<div class="empty"><h2>No more posts</h2><p>You have reached the end.</p><a class="btn strong" href="index.html">Back to the newest</a></div>`
            : html`<div class="empty">${ICONS.logo(44)}<h2>Nothing published yet</h2><p>When someone publishes a post it shows up here. It could be you.</p><a class="btn primary" href="create-post.html">Write the first post</a></div>`;
        return;
    }
    feed.innerHTML = html`
        <ol class="post-list">${posts.map(postItem)}</ol>
        <nav class="pager" aria-label="Pages">
            <span>${page > 1 ? `Page ${page}` : `Showing the ${plural(posts.length, 'newest post', 'newest posts')}`}</span>
            <div>
                ${pageButton('Newer', page - 1, page > 1, 'strong')}
                ${pageButton('Older posts', page + 1, hasMore, 'strong')}
            </div>
        </nav>`;
}

async function loadFeed() {
    try {
        const { data, headers } = await api(`/?limit=${PAGE_SIZE}&offset=${(page - 1) * PAGE_SIZE}`);
        posts = data;
        hasMore = headers.get('X-Has-More') === 'true';
        render();
    } catch (error) {
        feed.innerHTML = notice('error', error.message, html`<button type="button" class="btn small" data-action="retry">Try again</button>`);
    }
}

async function loadDesk() {
    const desk = $('desk');
    if (!me) {
        desk.innerHTML = html`
            <div class="card dark">
                <p class="title">A quiet place to write</p>
                <p>Keep drafts private, publish when you are ready, and like what other people write.</p>
                <a class="btn light" href="${signInUrl('register')}">Create an account</a>
            </div>`;
        return;
    }
    try {
        const { data } = await api(`/user/posts/${me}`);
        const published = data.posts.filter((post) => post.published).length;
        desk.innerHTML = html`
            <div class="card">
                <p class="eyebrow">Your desk</p>
                <p class="title">Welcome back, ${data.username}</p>
                <div class="stats">
                    <div class="stat"><strong>${published}</strong>Published</div>
                    <div class="stat"><strong>${data.posts.length - published}</strong>Drafts</div>
                </div>
                <a class="card-link" href="posts.html">Go to your posts ${ICONS.forward}</a>
            </div>`;
    } catch {
        desk.innerHTML = '';   // the feed still works without this panel
    }
}

function showPrompt() {
    prompt.innerHTML = notice('', 'Sign in to like posts.', html`
        <a class="btn small primary" href="${signInUrl()}">Sign in</a>
        <button type="button" class="btn small icon plain" data-action="close-prompt" aria-label="Dismiss">${ICONS.close}</button>`);
    prompt.scrollIntoView({ block: 'nearest' });
}

prompt.addEventListener('click', (e) => {
    if (e.target.closest('[data-action="close-prompt"]')) prompt.innerHTML = '';
});

feed.addEventListener('click', async (e) => {
    const button = e.target.closest('[data-action]');
    if (!button) return;
    const action = button.dataset.action;
    if (action === 'retry') return loadFeed();

    const id = button.closest('[data-id]').dataset.id;
    const focusIn = (selector) => feed.querySelector(`[data-id="${id}"] ${selector}`)?.focus();

    if (action === 'ask-delete') {
        confirming = id;
        render();
        return focusIn('[data-action="keep"]');
    }
    if (action === 'keep') {
        confirming = null;
        render();
        return focusIn('[data-action="ask-delete"]');
    }
    if (action === 'like' && !me) return showPrompt();

    button.disabled = true;
    try {
        if (action === 'like') {
            Object.assign(posts.find((post) => post.id === id), await toggleLike(id));
            render();
            focusIn('.like');
        } else if (action === 'delete') {
            await api(postPath(id), { method: 'DELETE' });
            confirming = null;
            await Promise.all([loadFeed(), loadDesk()]);
        }
    } catch (error) {
        button.disabled = false;
        prompt.innerHTML = notice('error', error.message);
        prompt.scrollIntoView({ block: 'nearest' });
    }
});

loadFeed();
loadDesk();
