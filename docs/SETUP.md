# Set up EUREKA on your own computer

For developers. The backend steps, the web app install and sign-in were followed from a clean copy on 29 December 2026.

This runs the databases, the API and the web app on your own computer, with generated sample data.

**You need** Git, Docker with Compose, [uv](https://docs.astral.sh/uv/) and Node.js 22. The commands are for Bash; on Windows, use Git Bash.

## 1. Get the code and choose local settings

```bash
git clone https://github.com/himanshu-anonymous/ProjectEureka.git
cd ProjectEureka/backend
```

Create `backend/.env`. Git ignores this file. Replace every `change-me` value, everywhere it appears, and the signing key. Use only letters and digits in the passwords, because some are part of an address.

```dotenv
ENVIRONMENT=development
POSTGRES_PASSWORD=change-me-postgres
DATABASE_URL=postgresql://eureka_user:change-me-postgres@localhost:5432/eureka_master
NEO4J_PASSWORD=change-me-neo4j
REDIS_PASSWORD=change-me-redis
QDRANT_API_KEY=change-me-qdrant
REDIS_URL=redis://:change-me-redis@localhost:6379/0
CELERY_BROKER_URL=redis://:change-me-redis@localhost:6379/0
CELERY_RESULT_BACKEND=redis://:change-me-redis@localhost:6379/1
JWT_SECRET_KEY=replace-with-at-least-32-random-characters
```

## 2. Start the databases

```bash
docker compose --profile db up -d
```

The profile is required. Without one, Compose starts nothing.

## 3. Prepare and start the API

Still in `backend/`:

```bash
uv venv --python 3.12
uv pip install -r requirements.txt
uv run --no-sync alembic upgrade head
PYTHONPATH=src uv run --no-sync python scripts/init_databases.py
uv run --no-sync uvicorn eureka.api.main:app --app-dir src --port 8000
```

> [!WARNING]
> `init_databases.py` fills the database with generated records. Run it only on a local database, never on staging or production.

Check that it runs: <http://localhost:8000/health> gives the state of each part, and <http://localhost:8000/docs> lists the routes.
The state is `degraded` until the copilot is set up. That is normal here.

## 4. Start the web app

In a second terminal, from the repository root:

```bash
cd frontend/MCC
npm ci
node scripts/hash-officer-pin.mjs admin
```

The last command asks for a PIN of at least 8 characters and prints its hash. Create `frontend/MCC/.env.local`, which Git also ignores:

```dotenv
BACKEND_URL=http://127.0.0.1:8000
JWT_SECRET=another-random-value-of-at-least-32-characters
FASTAPI_JWT_SECRET=the-same-value-as-JWT_SECRET_KEY-in-backend/.env
MCC_OFFICER_PIN_HASHES=the-line-printed-by-the-command-above
```

```bash
npm run dev
```

Open <http://localhost:3000> and sign in as `admin` with your PIN.

This setup runs no background jobs, models or copilot. Panels that need them stay empty or say "unavailable".

## If something goes wrong

| What you see | Likely cause |
|---|---|
| A port or container name is already in use | Another project uses it. Stop that project first |
| `MemoryError` when the API starts | The computer is out of memory. Close other programs |
| `no service selected` from Compose | `--profile db` is missing |
| `DATABASE_URL missing` from the sample data script | The line is missing from `backend/.env`, or you are not in `backend/` |
| `No module named 'eureka'` | `PYTHONPATH=src` is missing, or you are not in `backend/` |
| Sign-in works, but every panel fails with 401 | `FASTAPI_JWT_SECRET` and `JWT_SECRET_KEY` are different |
| "Officer sign-in is not configured" | `MCC_OFFICER_PIN_HASHES` is empty in a production build |
| "Too many wrong attempts" | Five wrong PINs. Wait 15 minutes, or restart the web app |

## Configuration

Settings come from environment variables or an `.env` file that is never committed. They are defined in
[`core/config.py`](../backend/src/eureka/core/config.py) and [`copilot/config.py`](../backend/src/eureka/copilot/config.py).

| Setting | Used by | Purpose |
|---|---|---|
| `ENVIRONMENT` | API | `production` turns on the strict checks |
| `DATABASE_URL`, or `POSTGRES_*` | API, jobs | PostgreSQL connection |
| `NEO4J_URI`, `NEO4J_PASSWORD` | API, jobs | Graph connection |
| `REDIS_URL`, `CELERY_BROKER_URL`, `CELERY_RESULT_BACKEND` | API, jobs | Queues and results |
| `QDRANT_API_KEY` | API, `ml_worker` | Search index |
| `JWT_SECRET_KEY` | API | Signs officer tokens |
| `FASTAPI_JWT_SECRET` | Web app | Must be the same as `JWT_SECRET_KEY` |
| `JWT_SECRET` | Web app | Signs the session cookie |
| `MCC_OFFICER_PIN_HASHES` | Web app | JSON object of username and PIN hash. Required in production |
| `COPILOT_ENABLED`, `COPILOT_KILL_SWITCH` | API | Turn the copilot on, or stop it at once |
| `COPILOT_LOCAL_LLM_URL` | API | Address of the local language model |
| `RSS_FEEDS_JSON` | Jobs | News feeds to read |

[Settings](ARCHITECTURE.md#settings) lists more, with defaults.

## Tests

Run these from the repository root:

```bash
# Backend, using the environment from the quick start
uv run --no-sync --project backend pytest backend/tests/ -v

# Web app
cd frontend/MCC
npm test
npx tsc --noEmit
npm run lint
npm run build
```

GitHub Actions also tests against a real PostgreSQL, scans for secrets and measures page speed.

The copilot has its own set of 100 questions. It catches new mistakes but does not measure real quality, because the local model was tuned
on many of the same questions. See the [evaluation protocol](evaluation-and-forecast-protocol.md).
