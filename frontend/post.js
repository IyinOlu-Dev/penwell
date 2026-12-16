// post.html?id=...: read one post
const postId = new URLSearchParams(location.search).get('id');
const me = getUserId();
const ownerBar = $('owner-bar');
const view = $('post');
const message = $('message');
let post = null;
let confirming = false;

function likeText() {
    return post.likes ? `${plural(post.likes, 'person', 'people')} liked this` : 'No likes yet';
}

function render() {
    document.title = `${post.title} - Penwell`;
    const isOwner = post.user_id === me;

    ownerBar.hidden = !isOwner;
    if (isOwner) {
        ownerBar.innerHTML = html`<div>
            ${confirming ? confirmDelete('Delete this post for good? Its likes go with it.') : html`
            <span class="spacer">This is your post. It is <strong>${post.published ? 'published' : 'a draft'}</strong>.</span>
            <a class="btn small" href="create-post.html?id=${post.id}">Edit</a>
            <button type="button" class="btn small" data-action="publish">${post.published ? 'Unpublish' : 'Publish'}</button>
            <button type="button" class="btn small danger" data-action="ask-delete">Delete</button>`}
        </div>`;
    }

    view.innerHTML = html`
        <article>
            ${!post.published && html`<span class="chip draft">Draft · only you can see this</span>`}
            <h1>${post.title}</h1>
            <div class="writer">
                <span class="avatar medium" aria-hidden="true">${initial(post.author)}</span>
                <div>
                    <strong>${post.author}</strong>
                    <time datetime="${post.created_at}">${formatDate(post.created_at, { month: 'long', day: 'numeric', year: 'numeric' })}</time> · ${readTime(post)}
                </div>
            </div>
            <div class="prose">${post.content}</div>
            ${post.published && html`
            <div class="reactions">
                <button type="button" class="like big" data-action="like" aria-pressed="${String(post.liked_by_me)}">${ICONS.heart}${post.liked_by_me ? 'Liked' : 'Like'}</button>
                <span class="spacer">${likeText()}</span>
                <button type="button" class="btn" data-action="copy">${ICONS.link}<span>Copy link</span></button>
            </div>`}
        </article>`;
}

function showMissing(title, text) {
    view.innerHTML = html`<div class="empty"><h1>${title}</h1><p>${text}</p><a class="btn strong" href="index.html">Go to the feed</a></div>`;
}

async function loadMore() {
    try {
        const { data } = await api('/?limit=3');
        const others = data.filter((other) => other.id !== postId).slice(0, 2);
        if (!others.length) return;
        $('more').innerHTML = html`
            <h2 class="eyebrow">Keep reading</h2>
            <div class="more-grid">${others.map((other) => html`
                <a href="post.html?id=${other.id}"><span>${other.author} · ${readTime(other)}</span><span class="title">${other.title}</span></a>`)}
            </div>`;
    } catch { /* optional section */ }
}

async function load() {
    if (!postId) return showMissing('No post chosen', 'Pick something to read from the feed.');
    try {
        post = (await api(postPath(postId))).data;
        render();
        loadMore();
    } catch (error) {
        if (error.status === 404 || error.status === 422) {
            showMissing('Post not found', 'It may have been deleted or unpublished. If it is your draft, sign in to see it.');
        } else {
            view.innerHTML = notice('error', error.message, html`<button type="button" class="btn small" data-action="retry">Try again</button>`);
        }
    }
}

async function copyLink(button) {
    const url = location.href.split('#')[0];
    try {
        await navigator.clipboard.writeText(url);
        button.querySelector('span').textContent = 'Link copied';
    } catch {
        window.prompt('Copy this link:', url);   // clipboard is blocked on some browsers
    }
}

document.querySelector('main').parentElement.addEventListener('click', async (e) => {
    const button = e.target.closest('#owner-bar [data-action], #post [data-action]');
    if (!button) return;
    const action = button.dataset.action;

    if (action === 'retry') return load();
    if (action === 'copy') return copyLink(button);
    if (action === 'ask-delete' || action === 'keep') {
        confirming = action === 'ask-delete';
        render();
        return ownerBar.querySelector(`[data-action="${confirming ? 'keep' : 'ask-delete'}"]`).focus();
    }
    if (action === 'like' && !me) {
        message.innerHTML = notice('', 'Sign in to like posts.', html`<a class="btn small primary" href="${signInUrl()}">Sign in</a>`);
        return message.scrollIntoView({ block: 'center' });
    }

    button.disabled = true;
    message.innerHTML = '';
    try {
        if (action === 'like') {
            Object.assign(post, await toggleLike(post.id));
            render();
        } else if (action === 'publish') {
            post = (await api(postPath(post.id), { method: 'PATCH', body: { published: !post.published } })).data;
            render();
        } else if (action === 'delete') {
            await api(postPath(post.id), { method: 'DELETE' });
            location.href = 'posts.html';
            return;
        }
        document.querySelector(`[data-action="${action}"]`)?.focus();
    } catch (error) {
        button.disabled = false;
        message.innerHTML = notice('error', error.message);
        message.scrollIntoView({ block: 'center' });
    }
});

load();
