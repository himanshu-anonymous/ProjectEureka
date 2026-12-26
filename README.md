# Project EUREKA

**The Maha-Command Center of the Directorate General of Information and Public Relations (DGIPR), Government of Maharashtra**

[![Repository CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/ci.yml)
[![Backend CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/eureka-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/eureka-ci.yml)
[![PostgreSQL CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/postgres-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/postgres-ci.yml)
[![Frontend CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/frontend-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/frontend-ci.yml)

EUREKA collects public news and official releases about Maharashtra's 36 districts, tags each story with a district and a tone,
and shows the result to government officers on a dashboard. Officers can also ask Nirdeshak, the built-in copilot, questions in
English, Hindi or Marathi. It answers from stored records and shows its sources, or says that it does not know.

![The whole system](docs/architecture/blueprints/01-whole-system.svg)

## Contents

- [What works today](#what-works-today)
- [How it works](#how-it-works)
- [Quick start](#quick-start)
- [Configuration](#configuration)
- [Tests](#tests)
- [Security](#security)
- [Deployment and operations](#deployment-and-operations)
- [Repository layout](#repository-layout)
- [Documentation](#documentation)
- [Contributing](#contributing)
- [Licence](#licence)

## What works today

Status on 27 December 2026. [Known gaps](docs/ARCHITECTURE.md#known-gaps) has the full list.

| Feature | Status | Notes |
|---|---|---|
| News collection | Live | Four public feeds, read every 10 minutes |
| Official releases | Live | More than 30,000 imported, checked for new ones daily |
| District and tone tags | Live | On 300 headlines: tone right for 72%, district right for 83% of those given one. Not yet checked by an officer |
| Nirdeshak copilot | Live | Three languages, limited to the officer's own districts |
| Main dashboard | Live | Panels without a data source carry a **Sample** label |
| Sign-in and access | Live | Four roles. PIN sign-in is in use; passkeys are built, but none is registered |
| Verification desk | Ready | Waiting for verification officers to be named |
| Speech and print reading | Ready | Built, not in use |
| District score | Waiting for data | No score is saved when any part of it has no data |
| Alerts and reports | Sample data | Need real rumour tickets and events |
| District forecast | Not working | No valid history to learn from |

A panel shows real data, the word "unavailable" or a **Sample** label. Made-up figures are never presented as real ones.

## How it works

1. **Collect.** Celery jobs read public feeds and the official release portal, and keep the original text.
2. **Understand.** The text is cleaned, matched to a district, joined with repeats of the same story and given a tone.
3. **Keep.** PostgreSQL is the main record. Neo4j (links) and Qdrant (search by meaning) are filled from it.
4. **Decide.** Districts are scored, alerts are checked, and officers verify stories with proof.
5. **Show.** The web app and the copilot read through the API, which limits every request to the officer's districts.

| Part | Technology |
|---|---|
| Web app | Next.js 16, React 19, TypeScript, Zustand, ECharts |
| API | Python, FastAPI, SQLAlchemy, Alembic |
| Jobs | Celery, Redis 7 |
| Data | PostgreSQL 16, Neo4j 5, Qdrant |
| Models | ONNX Runtime (INT8) and a 3B language model on llama.cpp. All run on the processor, with no graphics card |

### District score

`Score = 0.35 × P1 + 0.35 × P2 + 0.30 × P3`, from 0 to 1, over the last 24 hours.

| Part | Measures |
|---|---|
| P1 | Share of rumours answered within 90 minutes |
| P2 | Share of events that are verified |
| P3 | Public mood, from the tone of the news |

The weights and the formula must not change without approval, because rankings are published.

## Quick start

This runs the databases, the API and the web app on your own computer, with generated sample data.

**You need** Git, Docker with Compose, [uv](https://docs.astral.sh/uv/) and Node.js 22. The commands are for Bash; on Windows, use Git Bash.

### 1. Get the code and choose local settings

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

### 2. Start the databases

```bash
docker compose --profile db up -d
```

The profile is required. Without one, Compose starts nothing.

### 3. Prepare and start the API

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

### 4. Start the web app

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

### If something goes wrong

| What you see | Likely cause |
|---|---|
| `no service selected` from Compose | `--profile db` is missing |
| `DATABASE_URL missing` from the sample data script | The line is missing from `backend/.env`, or you are not in `backend/` |
| `No module named 'eureka'` | `PYTHONPATH=src` is missing, or you are not in `backend/` |
| Sign-in works, but every panel fails with 401 | `FASTAPI_JWT_SECRET` and `JWT_SECRET_KEY` are different |
| "Officer sign-in is not configured" | `MCC_OFFICER_PIN_HASHES` is empty in a production build |
| "Too many wrong attempts" | Five wrong PINs. Wait 15 minutes, or restart the web app |

## Configuration

Settings come from environment variables or an `.env` file that is never committed. They are defined in
[`core/config.py`](backend/src/eureka/core/config.py) and [`copilot/config.py`](backend/src/eureka/copilot/config.py).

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

[Settings](docs/ARCHITECTURE.md#settings) lists more, with defaults.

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
on many of the same questions. See the [evaluation protocol](docs/evaluation-and-forecast-protocol.md).

## Security

- **Access.** The API checks the token and role, and limits every query to the officer's districts. Copilot answers are checked again before they are sent.
- **Sign-in.** Each officer has their own PIN, stored only as a scrypt hash. Five wrong tries lock the account for that address for 15 minutes.
- **Production checks.** The API does not start with a weak signing key or with SQLite. The web app refuses sign-in when no PIN hashes are set.
- **Personal data.** E-mail addresses, phone numbers and Aadhaar numbers are removed before text reaches the graph.
- **Secrets.** Never commit passwords, tokens, server addresses, model files or real records.

| Role | Sees |
|---|---|
| DG State Admin | All 36 districts and the administration pages |
| Division Head | The districts of one division |
| District Collector | One district |
| DIO Desk | One district |

**Found a security problem?** Do not put the details in a public issue. Contact the maintainer,
[@himanshu-anonymous](https://github.com/himanshu-anonymous), privately. The rules are in the [security policy](SECURITY.md).

## Deployment and operations

Production runs in Docker on one Linux server. [Backup and release](docs/ARCHITECTURE.md#17-backup-and-release) has the full steps. In short:

1. All GitHub checks pass on the exact commit.
2. The same commit is tried on staging.
3. The running images are tagged and the database is backed up.
4. New images are built, and Alembic runs any database changes.
5. Only `api`, `celery_worker`, `celery_beat`, `ml_worker` and `mcc` are replaced. The databases keep running.
6. Health, access, logs and pages are checked. The tagged images are the way back.

> [!CAUTION]
> Never do any of these in production:
> - run `docker compose down -v` or `docker volume prune`, because they can delete the databases
> - pass `--profile ml`; the server's own settings choose the profiles
> - run a query that reads all of `media_events`, which has about 7 million rows

## Repository layout

```text
backend/
  src/eureka/        API, jobs, copilot, scoring, verification
  alembic/           Database changes
  scripts/           Import, training and repair scripts
  evals/             Copilot question sets and scoring
  tests/             Backend tests
frontend/MCC/        Web app. Make web changes here
docs/                All documents. Start with docs/README.md
.github/workflows/   Automatic checks
src/, tests/         Older copy of the web app, kept only for its checks
```

## Documentation

| Document | Read it for |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | How every part works, the data model, API routes, jobs and known gaps |
| [Security policy](SECURITY.md) | Required security controls |
| [Evaluation and forecast protocol](docs/evaluation-and-forecast-protocol.md) | How the copilot and forecast are judged |
| [All documents](docs/README.md) | The full list, current and older |
| [Release candidate, 26 December 2026](docs/deployment/release-candidate-2026-12-26.md) | What changed in the last large release |

Where another document disagrees with the architecture document, trust the architecture document. Several older files describe earlier designs.

## Contributing

1. Branch from `main` and keep the change small.
2. Add a test for each fix.
3. Run the [tests](#tests) and `git diff --check`.
4. Open a pull request and fill in its checklist.

Changes to scoring, access rules, models or production settings need the maintainer's approval first. Do not weaken a test or a security check
to make a change pass.

## Licence

No licence has been granted. The code is public to read, but ask the maintainer before you use, copy or distribute it.
