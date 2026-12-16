// auth.html: sign in and create account
const params = new URLSearchParams(location.search);
const form = $('auth-form');
const alertBox = $('alert');
const password = $('password');
let registering = params.get('mode') === 'register';

// Only go back to our own pages, never to an address someone put in the link
const next = /^[a-z-]+\.html(\?[\w=&-]*)?$/.test(params.get('next') || '') && !params.get('next').startsWith('auth.html')
    ? params.get('next') : 'index.html';

function setMode(register) {
    registering = register;
    $('to-sign-in').setAttribute('aria-pressed', String(!register));
    $('to-register').setAttribute('aria-pressed', String(register));
    $('heading').textContent = register ? 'Start writing on Penwell' : 'Welcome back';
    $('subheading').textContent = register
        ? 'Pick a username. You can publish your first post right after.'
        : 'Sign in to write, edit your drafts and like posts.';
    $('submit').textContent = register ? 'Create account' : 'Sign in';
    $('switch-text').textContent = register ? 'Already have an account?' : 'New to Penwell?';
    $('switch').textContent = register ? 'Sign in' : 'Create an account';
    document.title = `${register ? 'Create account' : 'Sign in'} - Penwell`;

    // Disabled fields are skipped by the browser's validation
    for (const [id, on] of [['register-fields', register], ['sign-in-fields', !register]]) {
        $(id).hidden = !on;
        $(id).querySelectorAll('input').forEach((input) => { input.disabled = !on; });
    }
    $('password-hint').hidden = !register;
    password.autocomplete = register ? 'new-password' : 'current-password';
    if (register) {
        password.minLength = 8;
        password.maxLength = 100;
    } else {
        password.removeAttribute('minlength');
        password.removeAttribute('maxlength');
    }
    alertBox.innerHTML = '';
}

$('to-sign-in').addEventListener('click', () => setMode(false));
$('to-register').addEventListener('click', () => setMode(true));
$('switch').addEventListener('click', () => setMode(!registering));

$('show-password').addEventListener('click', (e) => {
    const show = password.type === 'password';
    password.type = show ? 'text' : 'password';
    e.target.textContent = show ? 'Hide' : 'Show';
    e.target.setAttribute('aria-label', show ? 'Hide password' : 'Show password');
});

form.addEventListener('submit', async (e) => {
    e.preventDefault();
    const submit = $('submit');
    const wasRegistering = registering;
    submit.disabled = true;
    alertBox.innerHTML = '';
    try {
        if (wasRegistering) {
            const username = $('username').value.trim();
            await api('/new_user', {
                method: 'POST',
                body: { username, email: $('email').value.trim(), password: password.value },
            });
            setMode(false);
            $('identifier').value = username;
            password.value = '';
            password.focus();
            alertBox.innerHTML = notice('ok', 'Account created. Sign in to start writing.');
        } else {
            const { data } = await api('/login', {
                method: 'POST',
                body: { identifier: $('identifier').value.trim(), password: password.value },
            });
            localStorage.setItem(TOKEN_KEY, data.access_token);
            location.replace(next);
            return;   // keep the button disabled while the next page loads
        }
    } catch (error) {
        const wrong = !wasRegistering && error.status === 401;
        alertBox.innerHTML = notice('error', wrong ? 'That username or email and password don’t match.' : error.message);
    }
    submit.disabled = false;
});

if (getUserId()) location.replace(next);
else setMode(registering);
