# Project EUREKA: architecture

EUREKA is the DGIPR Maha-Command Center. It collects public news and official releases about Maharashtra's 36 districts,
tags and checks them, and shows them to officers on a dashboard and through the Nirdeshak copilot.

This is the only architecture document. It was checked against the code and the running server on 26 December 2026.
The drawings come from `docs/architecture/sheets.py`. To change one, edit that file and run
`python docs/architecture/draw_blueprints.py`.

Each part on a sheet carries a coloured dot:

- **Live**: works on real data.
- **Ready**: built, but nobody uses it yet or it is waiting for data.
- **Sample**: shows made-up data, labelled on screen.
- **Not working**: gives no result.

## Contents

| Sheet | Subject | State |
|---|---|---|
| 01 | [The whole system](#01-the-whole-system) | Live |
| 02 | [Servers and services](#02-servers-and-services) | Live |
| 03 | [Journey of one headline](#03-journey-of-one-headline) | Live |
| 04 | [News collection](#04-news-collection) | Live |
| 05 | [Official releases](#05-official-releases) | Live |
| 06 | [District and tone tags](#06-district-and-tone-tags) | Live |
| 07 | [District score](#07-district-score) | Ready, not used yet |
| 08 | [Alerts and rumours](#08-alerts-and-rumours) | Sample data |
| 09 | [Nirdeshak copilot](#09-nirdeshak-copilot) | Live |
| 10 | [Evidence search](#10-evidence-search) | Live |
| 11 | [Verification desk](#11-verification-desk) | Ready, not used yet |
| 12 | [District forecast](#12-district-forecast) | Not working |
| 13 | [Speech and print reading](#13-speech-and-print-reading) | Ready, not used yet |
| 14 | [Reports](#14-reports) | Sample data |
| 15 | [Main dashboard](#15-main-dashboard) | Live |
| 16 | [Sign-in and access](#16-sign-in-and-access) | Live |
| 17 | [Backup and release](#17-backup-and-release) | Live |

## High level

### 01 The whole system

From public sources to an officer's screen. Everything runs on one server, Mahaconnect.

![The whole system](docs/architecture/blueprints/01-whole-system.svg)

### 02 Servers and services

What runs where, how officers reach it, and what is kept when a container is replaced.

![Servers and services](docs/architecture/blueprints/02-servers-and-services.svg)

### 03 Journey of one headline

What happens between a newspaper publishing a story and an officer reading it.

![Journey of one headline](docs/architecture/blueprints/03-journey-of-a-headline.svg)

## Low level: one sheet for each feature

### 04 News collection

Public news feeds are read every 10 minutes and stored once.

![News collection](docs/architecture/blueprints/04-news-collection.svg)

### 05 Official releases

DGIPR's own press releases, taken from the Mahasamvad portal and trusted from the start.

![Official releases](docs/architecture/blueprints/05-official-releases.svg)

### 06 District and tone tags

Two labels are put on each story: where it happened, and how it reads.

![District and tone tags](docs/architecture/blueprints/06-district-and-tone-tags.svg)

### 07 District score

Three parts, one number from 0 to 1 for each district. The formula is fixed in code.

![District score](docs/architecture/blueprints/07-scoring.svg)

### 08 Alerts and rumours

Finds sudden bad news and rumours that are close to their 90-minute limit.

![Alerts and rumours](docs/architecture/blueprints/08-alerts-and-rumours.svg)

### 09 Nirdeshak copilot

A question becomes one checked tool call. The answer comes from records, not from a model's memory.

![Nirdeshak copilot](docs/architecture/blueprints/09-copilot.svg)

### 10 Evidence search

Finds the records that can support an answer, and only those the officer may see.

![Evidence search](docs/architecture/blueprints/10-search.svg)

### 11 Verification desk

Chosen officers change a story's status, and only with proof that has been checked again.

![Verification desk](docs/architecture/blueprints/11-verification-desk.svg)

### 12 District forecast

Meant to show risk for the next 6 hours. It gives no forecast until real history exists.

![District forecast](docs/architecture/blueprints/12-forecast.svg)

### 13 Speech and print reading

Turns audio and newspaper pictures into text on the server itself.

![Speech and print reading](docs/architecture/blueprints/13-speech-and-print.svg)

### 14 Reports

Monthly reports from district offices, and a performance report for the state.

![Reports](docs/architecture/blueprints/14-reports.svg)

### 15 Main dashboard

Which panels show real data, and what each sample panel still needs.

![Main dashboard](docs/architecture/blueprints/15-dashboard.svg)

### 16 Sign-in and access

Who the officer is, and which districts every request may touch.

![Sign-in and access](docs/architecture/blueprints/16-sign-in-and-access.svg)

### 17 Backup and release

How a change reaches officers, and how to go back if something is wrong.

![Backup and release](docs/architecture/blueprints/17-backup-and-release.svg)

## Main design choices

| Choice | Reason |
|---|---|
| PostgreSQL is the main record. Neo4j and Qdrant are filled from it | One place to back up. The other two can be built again |
| Changes leave through `outbox_events` | An event and its announcement are saved together, so none is lost |
| Models run on the server's processor in ONNX INT8 or GGUF | No graphics card is needed and no record leaves the server |
| Only `ml_worker` loads ONNX models | The API stays small and restarts quickly |
| Access is checked in the API, in each search and again on the answer | A mistake in one layer does not show another district's data |
| Keyword rules run first, then the trained question sorter | Known wording stays predictable. New wording still finds the right tool |
| The copilot answers from records or says it does not know | Officers can check every answer |

## Where the code is

| Part | Folder |
|---|---|
| API routes | `backend/src/eureka/api/` |
| Collection and tagging | `backend/src/eureka/ingestion/`, `backend/src/eureka/irf_binding/` |
| Models | `backend/src/eureka/processor/` |
| Scoring and alerts | `backend/src/eureka/scoring/`, `backend/src/eureka/alerts/` |
| Copilot | `backend/src/eureka/copilot/` |
| Tables | `backend/src/eureka/models/orm.py`, changes in `backend/alembic/` |
| Web app | `frontend/MCC/src/` |
| Tests of answer quality | `backend/evals/` |

## Known gaps

- District scores have not been updated since 9 December 2026, because there are too few real tickets and verified events.
- The forecast has no valid history to learn from, so it stays off.
- Social media posts, other TV channels, officer names and hoardings outside Mira Bhayandar have no data source. They are labelled Sample.
- District grievance figures are from June 2025. The state portal does not allow programs to read newer district figures.
- The accuracy of district and tone tags has not been checked by an officer yet.
- No verification officer has been named and no passkey has been registered.
- The website can be reached only on the Tailscale network.
