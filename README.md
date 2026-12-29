# Project EUREKA

**The Maha-Command Center of the Directorate General of Information and Public Relations (DGIPR), Government of Maharashtra**

EUREKA shows government officers what the public is hearing about Maharashtra's 36 districts, on one screen. It collects public news and
official releases, sorts them by district and tone, and answers officers' questions with the sources shown.

> **थोडक्यात:** युरेका महाराष्ट्रातील ३६ जिल्ह्यांच्या बातम्या आणि शासकीय प्रसिद्धीपत्रके एकाच ठिकाणी दाखवते. अधिकारी "निर्देशक" या सहाय्यकाला मराठी, हिंदी किंवा इंग्रजीत प्रश्न विचारू शकतात.

## What an officer can do

- **See the day at a glance.** News, official releases and the tone of coverage, by district, on a map and in lists.
- **Ask in their own words.** Nirdeshak, the built-in assistant, understands English, Hindi and Marathi, common spelling mistakes and Hinglish.
- **Check where an answer came from.** Nirdeshak answers from stored records and shows them. When it has no evidence, it says so.
- **Verify a story.** Named officers can open a case, attach proof and publish the result.
- **See only their own area.** A district officer sees one district. The state office sees all 36.

## What works today

Status on 27 December 2026. The live site and all its services were healthy on 29 December. [Known gaps](docs/ARCHITECTURE.md#known-gaps) has the full list.

| Feature | Status | Notes |
|---|---|---|
| News collection | Live | Four public feeds, read every 10 minutes |
| Official releases | Live | More than 30,000 imported, checked for new ones daily |
| District and tone tags | Live | On 300 headlines: tone right for 72%, district right for 83% of those given one. Not yet checked by an officer |
| Nirdeshak assistant | Live | Three languages, limited to the officer's own districts |
| Main dashboard | Live | Panels without a data source carry a **Sample** label |
| Sign-in and access | Live | Four roles. PIN sign-in is in use; passkeys are built, but none is registered |
| Verification desk | Ready | Waiting for verification officers to be named |
| Speech and print reading | Ready | Built, not in use |
| District score | Waiting for data | No score is saved when any part of it has no data |
| Alerts and reports | Sample data | Need real rumour tickets and events |
| District forecast | Not working | No valid history to learn from |

**Our rule on figures:** a panel shows real data, the word "unavailable" or a **Sample** label. Made-up figures are never presented as real ones.

## How it works

1. **Collect.** EUREKA reads public news feeds and the official release portal, and keeps the original text.
2. **Understand.** Each story is matched to a district, joined with repeats of the same story and given a tone.
3. **Keep.** Everything is stored in one main database, with the source and date.
4. **Decide.** Officers verify stories with proof. Districts are scored only when there is enough data.
5. **Show.** The dashboard and Nirdeshak show each officer the records for their own area.

![The whole system](docs/architecture/blueprints/01-whole-system.svg)

The language model runs on the project's own server. The [architecture](docs/ARCHITECTURE.md) explains every part, with 17 drawings.

### District score

`Score = 0.35 × P1 + 0.35 × P2 + 0.30 × P3`, from 0 to 1, over the last 24 hours.

| Part | Measures |
|---|---|
| P1 | Share of rumours answered within 90 minutes |
| P2 | Share of events that are verified |
| P3 | Public mood, from the tone of the news |

The weights and the formula must not change without approval, because rankings are published.

## Privacy and security

- **Access.** Every request is checked and limited to the officer's districts. Nirdeshak's answers are checked again before they are sent.
- **Sign-in.** Each officer has their own PIN, stored only in scrambled form. Five wrong tries lock the account for that address for 15 minutes.
- **Personal data.** E-mail addresses, phone numbers and Aadhaar numbers are removed before text reaches the map of linked events.
- **Backups.** An encrypted copy of the main database is made every night on a second server.

| Role | Sees |
|---|---|
| DG State Admin | All 36 districts and the administration pages |
| Division Head | The districts of one division |
| District Collector | One district |
| DIO Desk | One district |

**Found a security problem?** Do not put the details in a public issue. Contact the maintainer,
[@himanshu-anonymous](https://github.com/himanshu-anonymous), privately. The rules are in the [security policy](SECURITY.md).

## Read more

| You want to | Read |
|---|---|
| Show EUREKA to someone | [Demonstration guide](docs/DEMO.md) |
| Understand every part | [Architecture](docs/ARCHITECTURE.md) |
| Run it on your computer | [Setup guide](docs/SETUP.md) |
| See how answers are tested | [Evaluation and forecast protocol](docs/evaluation-and-forecast-protocol.md) |
| Find any other document | [All documents](docs/README.md) |

## For developers

[![Repository CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/ci.yml)
[![Backend CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/eureka-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/eureka-ci.yml)
[![PostgreSQL CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/postgres-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/postgres-ci.yml)
[![Frontend CI](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/frontend-ci.yml/badge.svg?branch=main)](https://github.com/himanshu-anonymous/ProjectEureka/actions/workflows/frontend-ci.yml)

| Part | Technology |
|---|---|
| Web app | Next.js 16, React 19, TypeScript, Zustand, ECharts |
| API | Python, FastAPI, SQLAlchemy, Alembic |
| Jobs | Celery, Redis 7 |
| Data | PostgreSQL 16, Neo4j 5, Qdrant |
| Models | ONNX Runtime (INT8) and a 3B language model on llama.cpp. All run on the processor, with no graphics card |

### Repository layout

```text
backend/
  src/eureka/        API, jobs, copilot, scoring, verification
  alembic/           Database changes
  scripts/           Import, training and repair scripts
  evals/             Copilot question sets and scoring
  tests/             Backend tests
frontend/MCC/        The web app. Make web changes here
docs/                All documents. Start with docs/README.md
.github/workflows/   Automatic checks
src/, tests/         Older copy of the web app, kept only for its checks
```

### Deployment and operations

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

### Contributing

1. Branch from `main` and keep the change small.
2. Add a test for each fix.
3. Run the [tests](docs/SETUP.md#tests) and `git diff --check`.
4. Open a pull request and fill in its checklist.

Changes to scoring, access rules, models or production settings need the maintainer's approval first. Do not weaken a test or a security check
to make a change pass.

## Licence

No licence has been granted. The code is public to read, but ask the maintainer before you use, copy or distribute it.
