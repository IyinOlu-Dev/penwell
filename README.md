**Penwell**

A full-stack blogging platform with a FastAPI backend, PostgreSQL database, and a vanilla JS/HTML frontend. Users can register, log in, write posts, and like other users' posts.

**Live demo:** [penwell.olucodes.com](https://penwell.olucodes.com)

**Features**

- User registration and login with hashed passwords (Argon2) and JWT-based authentication
- Create, read, update, and delete blog posts
- Drafts vs. published posts (`published` flag) — unpublished posts are excluded from public listings
- Post previews with auto-generated content snippets on the home feed
- Like/unlike posts
- Paginated post listings (`limit` / `offset` query params, capped at 50 per page)

**Tech stack**

**Backend**
- [FastAPI](https://fastapi.tiangolo.com/) — REST API framework
- [SQLAlchemy](https://www.sqlalchemy.org/) (ORM) + [PostgreSQL](https://www.postgresql.org/) — data layer
- [Alembic](https://alembic.sqlalchemy.org/) — database migrations
- [python-jose](https://github.com/mpdavis/python-jose) — JWT token creation/verification
- [Argon2](https://github.com/hynek/argon2-cffi) — password hashing
- [Pydantic](https://docs.pydantic.dev/) — request/response validation

**Frontend**
- Vanilla HTML, CSS, and JavaScript (no framework) — login/auth page, post feed, single post view, post creation

**Deployment**
- Self-hosted on a [Vultr](https://www.vultr.com/) cloud server
- [Caddy](https://caddyserver.com/) as the HTTPS reverse proxy in front of the FastAPI backend; in production the frontend calls the API under `/api`
- PostgreSQL runs in a [Docker](https://www.docker.com/) container

**API overview**

| Method | Endpoint | Description | Auth required |
|--------|----------|-------------|----------------|
| GET | `/` | Paginated home feed with post previews | No |
| GET | `/posts` | List published posts; `sort` is `most_liked` (default) or `newest` | No |
| GET | `/posts/{id}` | Get a single post | No |
| POST | `/posts` | Create a new post | Yes |
| PATCH | `/posts/{id}` | Update a post | Yes |
| DELETE | `/posts/{id}` | Delete a post | Yes |
| POST | `/post/{id}/like` | Like a post, or remove your like | Yes |
| POST | `/new_user` | Register a new user | No |
| POST | `/login` | Log in and receive a JWT | No |
| GET | `/user/me` | Get your own profile | Yes |
| GET | `/user/posts/{id}` | List your own posts, drafts included; `id` is your user id | Yes |
| GET | `/health` | Check that the API is up | No |

**Data model**

- **User** — id, username, email, hashed password, created_at; has many posts
- **Post** — id, title, content, published flag, created_at, owner (foreign key to User)
- **Like** — composite key of post_id + user_id, tracks which users liked which posts

**Running locally**

Requires Python 3.11+ and a PostgreSQL database.

```bash
git clone https://github.com/Iyinolu-dev/penwell.git
cd penwell
python -m venv venv
source venv/bin/activate  # on Windows: venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file with your database connection details and JWT secret:

```
DATABASE_URL=postgresql://user:password@localhost:5432/blog_db
SECRET_KEY=your-secret-key
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
CORS_ORIGINS=http://localhost:5500,http://127.0.0.1:5500
```

`CORS_ORIGINS` is a comma-separated list of the frontend origins allowed to call the API. `localhost` and `127.0.0.1` count as different origins, so the example lists both. If it isn't set, the API only accepts the production site.



**Run migrations:**

```bash
alembic upgrade head
```

**Start the server:**

```bash
uvicorn backend.main:app --reload
```

The API will be available at `http://localhost:8000`.

**Serve the frontend**, in a second terminal:

```bash
python -m http.server 5500 --directory frontend
```

Then open `http://localhost:5500`. Opening `frontend/index.html` directly as a file does not work, because the page then looks for the API at `/api`. If you use another port, change `CORS_ORIGINS` to match.

## Project structure

```
penwell/
├── backend/
│   ├── main.py        # FastAPI app and route definitions
│   ├── model.py        # SQLAlchemy models (User, Post, Liked)
│   ├── schema.py        # Pydantic request/response schemas
│   ├── database.py       # DB engine and session setup
│   ├── oauth.py         # JWT creation and auth dependency
│   └── utils.py         # Password hashing helpers
├── alembic/            # Database migration scripts
├── frontend/
│   ├── index.html        # Home feed
│   ├── auth.html         # Login / register
│   ├── post.html         # Single post view
│   ├── posts.html        # The signed-in user's own posts
│   ├── create-post.html    # Write or edit a post
│   ├── style.css         # Styles for every page
│   ├── app.js           # Shared: API calls, sign-in state, header
│   ├── feed.js          # index.html
│   ├── auth.js          # auth.html
│   ├── post.js          # post.html
│   ├── desk.js          # posts.html
│   └── editor.js         # create-post.html
└── requirements.txt
```

## License
**MIT**
