# Project EUREKA: architecture

EUREKA is the DGIPR Maha-Command Center. It collects public news and official releases about Maharashtra's 36 districts,
tags and checks them, and shows them to officers on a dashboard and through the Nirdeshak copilot.

This is the only architecture document. It was checked against the code and the running server on 27 December 2026.
Sheets 02, 07 and 08 were checked again on 30 December 2026.
Row counts and memory figures are from 27 December and will change. Server addresses, account names and secrets are left out on purpose.

The drawings come from `docs/architecture/sheets.py`. To change one, edit that file and run
`python docs/architecture/draw_blueprints.py`.

Each part on a sheet carries a coloured dot:

- **Live**: works on real data.
- **Ready**: built, but nobody uses it yet or it is waiting for data.
- **Sample**: shows made-up data, labelled on screen.
- **Not working**: gives no result.

## Contents

**High level**

| Sheet | Subject | State |
|---|---|---|
| 01 | [The whole system](#01-the-whole-system) | Live |
| 02 | [Servers and services](#02-servers-and-services) | Live |
| 03 | [Journey of one headline](#03-journey-of-one-headline) | Live |

**Low level: one sheet for each feature**

| Sheet | Subject | State |
|---|---|---|
| 04 | [News collection](#04-news-collection) | Live |
| 05 | [Official releases](#05-official-releases) | Live |
| 06 | [District and tone tags](#06-district-and-tone-tags) | Live |
| 07 | [District score](#07-district-score) | Live, partial and statewide only |
| 08 | [Alerts and rumours](#08-alerts-and-rumours) | Live. Kept alerts are ready, not used yet |
| 09 | [Nirdeshak copilot](#09-nirdeshak-copilot) | Live |
| 10 | [Evidence search](#10-evidence-search) | Live |
| 11 | [Verification desk](#11-verification-desk) | Ready, not used yet |
| 12 | [District forecast](#12-district-forecast) | Not working |
| 13 | [Speech and print reading](#13-speech-and-print-reading) | Ready, not used yet |
| 14 | [Reports](#14-reports) | Sample data |
| 15 | [Main dashboard](#15-main-dashboard) | Live |
| 16 | [Sign-in and access](#16-sign-in-and-access) | Live |
| 17 | [Backup and release](#17-backup-and-release) | Live |
| 18 | [Department insight](#18-department-insight) | Ready, not used yet |

**Reference**

[Data model](#data-model) · [Scheduled jobs and queues](#scheduled-jobs-and-queues) · [Models](#models) ·
[API routes](#api-routes) · [Settings](#settings) · [What happens when a part fails](#what-happens-when-a-part-fails) ·
[Tests](#tests) · [Main design choices](#main-design-choices) · [Where the code is](#where-the-code-is) · [Known gaps](#known-gaps)

---

## High level

### 01 The whole system

From public sources to an officer's screen. Everything runs on one server, Mahaconnect.

![The whole system](architecture/blueprints/01-whole-system.svg)

The system has five layers. Each one reads only from the layer before it.

| Layer | What it does | Main parts |
|---|---|---|
| 1. Collect | Reads public feeds and the official release portal, and stores the original text | `ingestion/`, Celery |
| 2. Understand | Cleans the text, finds the district, joins repeated stories and reads the tone | `irf_binding/`, `processor/` |
| 3. Keep | Saves the record, then copies it to the graph and the search index | PostgreSQL, Neo4j, Qdrant |
| 4. Decide | Scores districts, raises alerts, lets officers verify stories | `scoring/`, `alerts/`, `verification/` |
| 5. Show | Dashboard pages and the copilot | FastAPI, Next.js (MCC) |

PostgreSQL is the only main record. If Neo4j or Qdrant is lost, the news and release data in them can be built again from PostgreSQL.

### 02 Servers and services

What runs where, how officers reach it, and what is kept when a container is replaced.

![Servers and services](architecture/blueprints/02-servers-and-services.svg)

**The server.** Linux, 16 processor threads, 32 GB of memory, 1 TB disk (20% used). It has no graphics card in use, so every model runs
on the processor. The disk is a slow spinning disk, so models stay loaded in memory.

**The 10 production containers.** About 14 GB of memory is in use in total.

| Container | Image or build | Job | Memory seen |
|---|---|---|---|
| `eureka_mcc` | Next.js build, limited to 1 GB and 1.5 processors | Web pages, sign-in, passes requests to the API | 0.15 GB |
| `eureka_api` | `backend/Dockerfile`, Python 3.12 | FastAPI routes and the copilot | 0.32 GB |
| `eureka_celery_worker` | same as the API | Collection, matching, scoring, alerts, outbox. 4 processes | 0.57 GB |
| `eureka_celery_beat` | same as the API | Starts jobs on time. Does no work itself | 0.19 GB |
| `eureka_ml_worker` | `backend/Dockerfile.ml` (adds ONNX, Tesseract, Whisper) | All ONNX models, speech and print reading. 2 processes | 5.5 GB |
| `eureka_llm` | llama.cpp server, fixed by digest, limited to 8 GB | The local language model, 10 threads | 2.9 GB |
| `eureka_postgres` | PostgreSQL 16 | Main record | 0.18 GB |
| `eureka_redis` | Redis 7, saved to disk, needs a password | Job queues and results | 0.03 GB |
| `eureka_neo4j` | Neo4j 5.26 with APOC | District map, events and their links | 1.3 GB |
| `eureka_qdrant` | Qdrant 1.13.2 | Meaning-based search index | 0.24 GB |

**Network.**

- No service port is open to the internet. Services listen on the server's own loopback address. The API also listens on the private Tailscale address.
- The website is open to the internet over HTTPS on port 8443, through Tailscale Funnel, since 27 December 2026. The API address on port 443 works only for devices in the private network.
- Qdrant has no port on the server at all. Only the other containers can reach it.
- The web app reaches the API inside the Docker network, so the browser never talks to the API directly.

**What survives when a container is replaced.** Five named volumes hold the data: PostgreSQL, Redis, Neo4j data, Neo4j logs and Qdrant.
Model files sit in one folder on the server and are mounted read-only. `api`, `celery_worker`, `celery_beat`, `ml_worker` and `mcc` hold no
records, so they can be replaced at any time. Never delete the volumes.

**Other machines.** A test copy of the system runs on the same server with its own containers and its own database.
A second server receives encrypted backups (sheet 17).

### 03 Journey of one headline

What happens between a newspaper publishing a story and an officer reading it.

![Journey of one headline](architecture/blueprints/03-journey-of-a-headline.svg)

```mermaid
sequenceDiagram
    autonumber
    participant F as News feed
    participant C as celery_worker
    participant P as PostgreSQL
    participant M as ml_worker
    participant G as Neo4j
    participant O as Officer (MCC)
    C->>F: Read feed (every 10 minutes)
    C->>P: Save raw_events, skip repeats
    C->>C: Clean text, find district, compare with recent stories
    C->>P: normalized_records, canonical_events, event_source_links, binding_decisions, outbox_events (one transaction)
    C->>M: Ask for the tone of the headline
    M->>P: Save sentiment_label and sentiment_score
    C->>P: Read waiting outbox_events (every 5 seconds)
    C->>G: Merge event, district and release
    O->>P: Dashboard reads /api/v1/activity through the API
    Note over O,P: A new story is "Unverified" until a verification officer proves it
```

A story carries two separate states. They are easy to mix up:

| Column | Values | Meaning |
|---|---|---|
| `canonical_events.status` | draft, pending_review, approved, overridden, rejected | Has the record passed review? |
| `canonical_events.verification_status` | UNVERIFIED, VERIFIED, DISPUTED | Has somebody proved the content? |

Copilot evidence search reads only stories that are both `approved` and `VERIFIED`.

| Stories on 27 December 2026 | Count |
|---|---|
| approved and VERIFIED (official releases) | 30,309 |
| pending_review and UNVERIFIED (collected news) | 1,555 |
| pending_review and DISPUTED | 334 |

---

## Low level: one sheet for each feature

### 04 News collection

Public news feeds are read every 10 minutes and stored once.

![News collection](architecture/blueprints/04-news-collection.svg)

**Which feeds.** The job uses the first list it finds: feeds passed to the task, then the `RSS_FEEDS_JSON` setting, then rows in
`source_registry` marked as RSS, then three defaults in code. The live site uses the setting, with four feeds:
one government feed and three news outlets, in Marathi, Hindi and English.
Recent pace is 205 to 376 stories a day.

**If a read fails.** A dropped connection, or a web page sent in place of the feed, is tried again after 2 and then 8 seconds.

**Steps** (`ingestion/rss_connector.py`)

1. Check that the address is a public one. The check is repeated on every redirect, so a feed cannot point the server at its own network.
2. Download the feed, then refuse any file that declares its own XML entities.
3. For each item, make a fingerprint (SHA-256) of link, title and summary, and another of the address. If either is known, skip it.
4. Save the original in `raw_events` and count it in `ingestion_runs`.
5. Queue the story for matching.

| Limit | Value |
|---|---|
| Time for one download | 20 seconds |
| Largest feed | 5 MB |
| Redirects | 6 |
| Tries for the matching step | 3 |

**Joining repeated stories** (`irf_binding/engine.py`). Several papers print the same story. Each new record is compared with the latest
50 events of its district and the latest 50 with no district.

`similarity = 0.8 × shared words ÷ all words + 0.2 if the first 40 characters are equal`

| Similarity | Decision | Result |
|---|---|---|
| 0.90 or more | Same event | Another source is added to the existing event |
| 0.70 to 0.90 | Needs human review | The decision is marked for a person |
| below 0.70 | New event | A new `canonical_events` row |

Every decision is kept in `binding_decisions` with its score and reason.

**If something is missed.** Every 10 minutes a sweep looks for raw stories that never reached an event. It takes up to 100 at a time, aged
between 10 minutes and 7 days, in random order so that a few bad rows cannot block the rest.

### 05 Official releases

DGIPR's own press releases, taken from the Mahasamvad portal and trusted from the start.

![Official releases](architecture/blueprints/05-official-releases.svg)

- **Source.** The public WordPress interface of mahasamvad.in, read once a day, 100 releases a page. Each run also covers the last 7 days again, so a late or missed release is picked up.
- **District.** First from the desk that published it. If that says nothing, from the only district named in the headline. If several are named, the release is statewide.
- **Status.** Saved as `approved` and `VERIFIED` with the date it was published, because DGIPR is the publisher.
- **Repeats.** Found by fingerprint or web address.
- **Not in the score.** Imported releases are left out of the district score. Otherwise a district would score higher just because its office publishes more.
- **Undo.** Each import belongs to one run. `remove_run` can take a whole run out again, after checking that nothing else depends on it.

Code: `ingestion/mahasamvad.py`, `scripts/fetch_mahasamvad.py`, `scripts/import_mahasamvad.py`.

### 06 District and tone tags

Two labels are put on each story: where it happened, and how it reads.

![District and tone tags](architecture/blueprints/06-district-and-tone-tags.svg)

**District** (`ingestion/district_tagger.py`, `locate_story`). The program looks in four places and stops at the first that names a district:

1. the headline
2. the article's own name in the web address (not the section, because a "nashik" section also carries Dhule stories)
3. the place line at the start of the story
4. the first 250 letters

The story gets a district only if exactly one is named. Several districts mean a statewide story. A Mumbai place line alone is not enough,
because state news is filed from Mumbai. District names are matched in English and Marathi, with old names such as Aurangabad and Osmanabad.

**Tone** (`processor/muril_tasks.py`, `processor/onnx_muril.py`)

- The model reads the headline only. Long summaries pushed results towards positive.
- It gives three chances: negative, neutral and positive. The score is `positive − negative`, from −1 to +1.
- The chances are softened with a measured temperature of 1.8878, so that the model is not more certain than it should be.
- Below 0.55 certainty the result is marked for human review.
- On screen, a negative or positive tag with a strength below 0.5 is shown as neutral.
- E-mail addresses, Aadhaar numbers and phone numbers are removed before text goes to the graph.

**How good are the tags?** Measured on 300 real headlines, before and after the December 2026 change:

| Measure | Before | After |
|---|---|---|
| Tone is right | 60% | 72% |
| Tone is the exact opposite | 30 headlines | 8 headlines |
| District is right, when one is given | 61% | 83% |
| District is found, when there is one | 33% | 67% |

> These 300 headlines were labelled by the development team with the help of a language model, not by an officer. The headline check on the
> verification desk (sheet 11) will give the first independent figure.

### 07 District score

Three parts, one number from 0 to 1 for each district. The formula is fixed in code.

![District score](architecture/blueprints/07-scoring.svg)

`Score = 0.35 × P1 + 0.35 × P2 + 0.30 × P3`

| Part | What it measures | Formula |
|---|---|---|
| P1 | Speed of answering rumours | rumours answered within 90 minutes ÷ all rumours |
| P2 | Checked information | verified events ÷ all events, without imported releases |
| P3 | Public mood | (net tone + 1) ÷ 2, where net tone = (positive − negative) ÷ all toned stories |

- The window is 24 hours. The job runs every 15 minutes.
- On a day without rumours P1 stays empty and the score is **partial**: `(0.35 × P2 + 0.30 × P3) ÷ 0.65`. It is stored with `score_status: partial`
  and the name of the missing part. The program never fills in a default, because an invented 50% would look like a real result.
- If P2 or P3 has no data, no score is saved. The job writes the reason in the log and waits for its next run.
- A partial and a complete score must not be compared as equals. One unanswered rumour turns a partial score into a complete one with P1 = 0.
- A ticket counts from the moment it opens, so P1 is low until an officer answers it.
- Sample tickets (`origin = demo`), imported releases, fact-check articles and the reports themselves never count as events.
- The job saved nothing from 9 December 2026, because every rumour ticket was sample data from 8 December. Partial scores start when this version is released.
- The copilot shows the parts as points out of 35, 35 and 30.

**Careful with the column names.** `pillar_score_snapshots` kept old names that no longer match what they hold:

| Column | What it really holds |
|---|---|
| `volume_score` | P1, rumour speed. Empty in a partial score |
| `sentiment_score` | P2, checked information. **Not** the tone |
| `crisis_sla_score` | P3, public mood |
| `tat_score` | always 0 |
| `total_composite_score` | the final score |

Code: `scoring/scoring_engine.py`, `scoring/scoring_tasks.py`. Weights and formula must not change without approval, because rankings are published.

### 08 Alerts and rumours

Finds sudden bad news and rumours that are close to their 90-minute limit.

![Alerts and rumours](architecture/blueprints/08-alerts-and-rumours.svg)

| Rule | High | Critical |
|---|---|---|
| Share of negative stories in 24 hours, with at least 5 stories | 60% | 75% |
| A rumour is still open | after 70 minutes | after 90 minutes |

- Only collected news counts, and a story is negative by the same rule as on the screens: a negative tag with a strength of at least 0.5.
- The rules run every 5 minutes. They never touch the large `media_events` table.
- With `ALERT_STORE_ENABLED`, each problem is kept once in `stored_alerts` until it ends, and shown on the Notifications page to officers of that area.
  A rumour alert closes when the rumour is answered. A negative-news alert closes after it has been absent for 30 minutes. An officer's reads are in `alert_reads`.
- With `ALERT_EMAIL_ENABLED`, critical alerts are also sent by email, one message per recipient and run. Recipients are listed by the administrator and get only their
  own districts. A message whose fate is unknown is never sent twice.
- Rumour tickets go from `OPEN` to `IN_PROGRESS`, then to `REFUTED` or `DISMISSED`. Each step is written to `human_review_actions`.
- Hermes (`hermes/`) can draft a reply for a district collector. It may draft, translate and copy to the graph. It may not sign off: a person must do that.
- The 327 tickets from 8 December are sample data: 14 claims, all created within 20 seconds by a seed script. They are marked `origin = demo`.
  Scores, alerts and copilot answers leave them out. The crisis pages show them only when there is no real rumour, with a Sample label.

**Where real rumours come from** (`api/routers/rumour_router.py`). Officers report them on the page `/rumours`, in English or Marathi.

1. The officer writes the claim, picks a district in their own area and says where it was seen. The 90 minutes start at once.
2. The report is stored as unverified. It is not listed as news and does not change the evidence or tone figures.
3. The District Collector of that district or a state administrator answers it, with the facts in writing. The answer goes into `human_review_actions`.
4. "It is false" closes the ticket as `REFUTED`. "It is true" closes it as `DISMISSED`, and it leaves the score because it was not a rumour.
5. Reports from the demonstration account (`DEMO_ACCOUNTS`) are samples. They never reach scores or alerts, and that account cannot answer real reports.

**Fact-check sites only suggest** (`ingestion/fact_checks.py`). The job reads eight public feeds of Fact Crescendo, Vishvas News, BOOM and Alt News.
It is off until `FACT_CHECK_POLL_INTERVAL_SECONDS` is set. Claims about Maharashtra from the last 48 hours appear beside the form, and an officer decides whether to report one.

A feed never opens a ticket by itself. In the year before 30 December 2026, 14 headlines from three of these sites used fact-check wording and named one district.
Read by hand, only 6 were about a rumour there. Others were a Pune video passed off as West Bengal, or Uttam Nagar in Delhi read as Ahilyanagar.
The news feeds held at most two rumour headlines among 2,523 in two weeks, so officers are the only steady source.

Factly refuses programs and PIB Fact Check has no feed, so neither is read. Newschecker turns away AI crawlers and is left out as well.

Code: `alerts/rules_engine.py`, `api/routers/rumour_router.py`, `ingestion/fact_checks.py`, `hermes/dm_pipeline_manager.py`.

### 09 Nirdeshak copilot

A question becomes one checked tool call. The answer comes from records, not from a model's memory.

![Nirdeshak copilot](architecture/blueprints/09-copilot.svg)

```mermaid
flowchart TD
    Q[Question in English, Hindi or Marathi] --> L{Under the rate limit?}
    L -- no --> R[Asked to wait]
    L -- yes --> I{What kind of question?}
    I -- greeting or help --> H[Short fixed reply]
    I -- not our subject --> B[Politely refused]
    I -- district or state --> A{May this officer see that district?}
    A -- no --> D[Refused, nothing is read]
    A -- yes --> K{Do keyword rules match?}
    K -- yes --> T[Run one tool]
    K -- no --> S{Is the trained sorter at least 60% sure?}
    S -- yes --> T
    S -- no --> E[Search the evidence]
    T --> C{Tool answers from counted records?}
    C -- yes --> G[Policy check]
    C -- no --> M[Local model writes a short brief from the evidence]
    E --> M
    M --> N{Every number and source is in the evidence?}
    N -- no --> X[Plain answer built by code]
    N -- yes --> G
    X --> G
    G --> V[Answer, charts and sources]
```

**Steps in detail** (`copilot/router.py`)

1. **Start.** The answer is a live stream, so the officer sees progress at once. The browser gets `status` messages and then one `done` message.
2. **Preferences.** Saved wishes such as "Marathi" or "show tables" are read. If this takes over 0.3 seconds it is skipped.
3. **Kind of question** (`intent_gate.py`). There are seven kinds: greeting, help, one district, several districts, whole state, policy or reply to a rumour, and not our subject. Attempts to make the copilot ignore its rules are caught here too.
4. **Access** (`tools.py`). Districts named in the question are checked against the officer's area before anything is read.
5. **Choosing the tool** (`intent_router.py`, `question_sorter.py`). See the order below.
6. **Writing.** The local model writes at most 400 tokens from at most 16 pieces of evidence.
7. **Checking.** Numbers, sources and districts in the answer are checked.
8. **Record.** The question, tools, times and result are saved in `agent_runs` and `agent_tool_calls`. If saving fails, the officer still gets the answer.

**Order of the rules.** The first match wins:

| Order | Subject | Tool |
|---|---|---|
| 1 | Published grievance and hoarding figures | `public_records` |
| 2 | Compare districts | `compare_districts` |
| 3 | Deeper analysis: spread to neighbours, unusual change, reply speed, schemes | four analysis tools |
| 4 | Rumours | `active_rumors` |
| 5 | Forecast | `forecast` |
| 6 | Neighbouring districts | `neighbors` |
| 7 | Counts and lists of official releases | `records_overview` |
| 8 | Tone of the news | `sentiment_overview` |
| 9 | Change over time | `trend` |
| 10 | Division totals | `division_rollup` |
| 11 | Trained question sorter, when no rule matched | one of 10 subjects |
| 12 | One district | `district_profile` |
| 13 | Ranking | `league_table` |
| 14 | Nothing matched | evidence search (sheet 10) |

**All 19 tools**

| Group | Tools |
|---|---|
| Scores | `league_table`, `district_profile`, `pillar_breakdown`, `trend`, `compare_districts`, `division_rollup` |
| News and releases | `records_overview`, `sentiment_overview`, `search_media_and_text` |
| Rumours | `active_rumors`, `rebuttal_impact_audit` |
| Analysis | `extreme_compare_districts`, `graph_spillover_analysis`, `temporal_anomaly_drilldown`, `scheme_grievance_matrix` |
| Other | `forecast`, `neighbors`, `dossier_summary`, `public_records` |

**How wrong answers are stopped**

- `records_overview`, `sentiment_overview` and `public_records` answer from counts, so no model is used for them.
- The local model must reply in a fixed JSON shape: `answer`, `cited_ids`, `abstained`. The temperature is 0.
- If it cites a source that was not given, or a number that is not in the cited evidence for the same district, its text is thrown away and code writes the answer.
- The policy check (`policy_guardrail.py`) removes personal data and false sources. It blocks the whole answer if it names a district outside the officer's area, in any of the three languages.
- When there is no evidence, the copilot says so and suggests other questions.

**Charts.** Tools fill typed parts, never free HTML (`viewspec.py`): text, heading, note, number card, table, bar chart, line chart, pie chart,
map, heat map, graph, record list and groups of these. The browser draws them with ECharts. A chart appears only when it helps to answer the question.
The `done` message also carries the sources, certainty, time for each step and whether a model was used.

**Memory** (`memory.py`, `oo_memory.py`). Only wishes about presentation are remembered, such as language or chart type. They are kept for 90 days in a small SQLite
file, separated by role, division and district. The officer's name is stored as a keyed hash. Officers can see and delete their own entries.

| Limit | Value |
|---|---|
| Question length | 1,000 characters |
| Questions for each officer | 10 a minute |
| Questions in total | 60 a minute |
| Wait for the local model | up to 20 seconds |
| Local model speed | reads about 115 and writes about 14 tokens a second |
| Emergency stop | `COPILOT_KILL_SWITCH` |

Remote services (Thesys C1 for layout, Gemma for text) are optional and are not the normal path on the live site.

### 10 Evidence search

Finds the records that can support an answer, and only those the officer may see.

![Evidence search](architecture/blueprints/10-search.svg)

Three searches run, and their results are joined (`copilot/hybrid_retriever.py`):

| Search | Where | Good at | Weight |
|---|---|---|---|
| Meaning | Qdrant, 768 numbers for each text | Different words for the same thing, also across languages | 1.0 |
| Words | PostgreSQL full-text search and part-word match | Names, numbers and schemes | 1.0 |
| Links | Neo4j, one step from the matching items | Related events and neighbouring districts | 0.75 |

1. **Area first.** The list of allowed districts is worked out before any search. State-level officers also see statewide records.
2. **Search.** Word search looks only at approved and verified events and at rumour tickets that are refuted or dismissed.
3. **Check again.** Every Qdrant result is looked up in PostgreSQL, so an old copy in the index cannot show a record that has since been withdrawn.
4. **Join.** `points = weight ÷ (60 + place in the list)`, added over the three searches (reciprocal rank fusion).
5. **Read closely.** A small model scores the best 15 to 30 results against the question. Results under 0.30 are dropped.
6. **Limit.** If the close reading takes over 2.5 seconds, the joined order is used. After 3 timeouts it is skipped for 30 seconds.

**Keeping the index fresh.** Every 15 minutes `ml_worker` adds new approved events (`evidence_index.py`). It takes up to 500 at a time, oldest change first,
and remembers where it stopped. The collection `eureka_verified_evidence` held 11,400 entries early on 27 December 2026 and was still working through the 30,309 approved
events, about 10 hours of work at that pace. Word search already covers all of them.

### 11 Verification desk

Chosen officers change a story's status, and only with proof that has been checked again.

![Verification desk](architecture/blueprints/11-verification-desk.svg)

```mermaid
stateDiagram-v2
    [*] --> open: Officer opens a case with a reason
    open --> open: Add or remove proof (this cancels the last check)
    open --> open: Recheck
    open --> published: Fresh check, no failures, warnings confirmed
    open --> withdrawn: Officer stops
    published --> [*]
    withdrawn --> [*]
```

**Who.** A state administrator adds or removes officers. An officer can handle only stories from their own area. Each change is logged.

**Kinds of proof** (`verification/proofs.py`). Each also needs the exact line that proves the story, at least 10 characters long.

| Kind | Must have |
|---|---|
| Document (PDF) | file, issuer, date |
| Image (JPEG, PNG, WebP) | file, issuer |
| Link | an `https` address |
| Reference (order or letter number) | number, issuer, date |
| Statement | issuer, reference, date |

**What the recheck looks at**

| Check | If it goes wrong |
|---|---|
| The story has not changed since the case was opened | Blocks |
| One official proof, or two independent ones | Blocks |
| The stored file still has the same fingerprint | Blocks |
| The proof is not the story's own source | Blocks |
| The quoted line is really in the PDF or official page | Warning |
| The proof is about the same subject | Warning |
| The same file was not used for other content | Warning |
| The link is a government site (others are never opened) | Warning |

| Limit | Value |
|---|---|
| Proofs in a case | 10 |
| File size | 10 MB |
| PDF pages read | 20 |
| Official page | 2 MB, 20 seconds |
| A recheck is valid for | 24 hours, and only while nothing changes |

Only one case can be open for each story. Removed proofs stay in the table for the record. Publishing changes the story, writes to
`human_review_actions` and adds an outbox event in one transaction. A story marked `VERIFIED` also leaves the review queue, so the copilot can use it.
Sample stories cannot be verified.

**Headline check** (`api/routers/headline_check_router.py`). A page where state-level officers label 200 headlines to measure how often the tags are right.

- The 200 are drawn at random, once, from news collected after the tone model was trained.
- The program's own tags are hidden until all 200 are done, so they cannot influence the officer.
- Officers can answer "unsure". Those headlines are left out of the result.
- It has not been started. No headlines have been drawn yet.

### 12 District forecast

Meant to show risk for the next 6 hours. It gives no forecast until real history exists.

![District forecast](architecture/blueprints/12-forecast.svg)

**The model.** A graph network (A3T-GCN) that looks at each district and its neighbours together.

| Item | Value |
|---|---|
| Input | 36 districts × 3 measures (stories, average tone, open rumours) × 12 periods |
| Output | expected stories and expected rumours |
| Links | borders between districts from `district_adjacency` |

There are two separate paths:

| Path | How it works | Today |
|---|---|---|
| Copilot tool `forecast` | Reads a finished forecast file. The file must cover all 36 districts in order, look 6 hours ahead, come from the live database and be under 6 hours old | No valid file, so it says no forecast is available |
| `GET /api/v1/predictive/stgnn` | Runs the model in `ml_worker`, up to 15 seconds | Not usable, see below |

The model was trained on 40 daily snapshots of prepared data. That is far too little and not real history, so its results must not be shown as a prediction.
The second path says that no forecast is available when the database or its inputs are missing, and names no districts outside the officer's area.

**To make it work:** several weeks of real scores for all districts, training, a test on later weeks, and approval.
The steps are in `docs/evaluation-and-forecast-protocol.md`.

### 13 Speech and print reading

Turns audio and newspaper pictures into text on the server itself.

![Speech and print reading](architecture/blueprints/13-speech-and-print.svg)

| | Speech | Print |
|---|---|---|
| Program | faster-whisper small, INT8 | Tesseract with Marathi, Hindi and English |
| Input | Audio pieces, about 10 MB at most | PNG, JPEG, WebP or TIFF, up to 10 MB and 24 megapixels |
| Saved in | `transcript_segments` | `clippings` and `raw_events`, then the same path as news |
| Runs in | `ml_worker` | `ml_worker`. The API waits 6 to 8 seconds |
| Code | `ingestion/whisper_stt.py` | `ingestion/print_ocr.py` |

The route for live audio pieces (`POST /api/v1/transcription/chunk`) uses Gemini when a key is set and a sample provider otherwise. No permitted
TV or radio stream is connected, so the TV panels show sample data.

### 14 Reports

Monthly reports from district offices, and a performance report for the state.

![Reports](architecture/blueprints/14-reports.svg)

- `report_parameters` says what each office must report (51 items). `report_periods` holds the months. One `report_submissions` row is one office in one month, and each `report_entries` row is one answer, with its original spreadsheet cell.
- Social media figures from an answer go to `entry_social_metrics`.
- The 135 submissions in the database are sample data.
- `GET /api/v1/reports/district-performance` is limited to the officer's own area. It reads ready-made
  totals from `media_event_totals`. That table is still empty on the live site, so the report counts chosen kinds of `media_events` rows directly and gives up after 15 seconds.
  `scripts/backfill_media_totals.py` fills it, and needs approval.
- Hermes can draft four kinds of dossier for a person to review: morning bulletin, crisis alert, weekly rankings and spread warning.

### 15 Main dashboard

Which panels show real data, and what each sample panel still needs.

![Main dashboard](architecture/blueprints/15-dashboard.svg)

**The web app** is Next.js 16 with React 19 in `frontend/MCC`. Shared state is in Zustand (`stores/dashboardStore.ts`), charts use ECharts and texts exist in English and Marathi.

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as MCC server route
    participant A as FastAPI
    B->>N: GET /api/v1/activity (session cookie)
    N->>N: Check the cookie, find the officer
    N->>A: Same request with a short-lived officer token
    A->>A: Work out the officer's districts, read the tables
    A-->>N: Data for that area only
    N-->>B: Data, marked "do not store"
```

| Data | Loaded | Refreshed |
|---|---|---|
| News, releases and tone (`useActivity`) | Once, shared by all panels | every 5 minutes |
| Published records and videos (`usePublicRecords`) | Once | videos hourly |
| News ticker | on its own | every 30 seconds |

**Real panels:** ticker, news queue, newspapers, district map, tone of the news, top and bottom five (by activity until scores exist), district list,
grievances, official videos, offices, and the Mira Bhayandar hoarding list.

**Sample panels and what they need**

| Panel | Needs |
|---|---|
| Hoardings in other cities | Site lists and photos from the municipal bodies |
| Other TV channels and speech | Permitted streams |
| Social media posts | Approved access to X and Meta |
| Officer names and targets | The DGIPR list |

**Published records** (`public_records/`). Figures copied from official pages, each with its source and date:

| File | Content |
|---|---|
| `grievances_by_department.json` | State portal, up to 26 December 2026 |
| `grievances_by_district.json` | June 2025, the newest that programs may read |
| `hoardings.json` | 113 entries, Mira Bhayandar only |
| `offices.json` | Information offices |
| `accounts.json` | 8 official accounts |

Videos come from the public YouTube feeds of DGIPR and DD Sahyadri. These records never change the district score.

**Rule for sample data.** A panel shows real data, "unavailable" or a **Sample** label. The server routes return sample data in place of live data only when
`NEXT_PUBLIC_MCC_DEMO_DATA` is `true`, and then mark it as `demo`.

### 16 Sign-in and access

Who the officer is, and which districts every request may touch.

![Sign-in and access](architecture/blueprints/16-sign-in-and-access.svg)

**Two tokens, two jobs**

| Token | Made by | Lasts | Used for |
|---|---|---|---|
| Session cookie | MCC after sign-in | 12 hours | Opening pages. The browser's scripts cannot read it |
| Officer token | MCC for each request, or the API after a passkey sign-in | 8 hours | Calling the API. Holds name, role, division and district |

**Sign-in with a PIN.** Each officer has their own PIN, and the server keeps only its hash. After 5 wrong tries from one address the account is locked for that
address for 15 minutes, so a stranger elsewhere cannot lock an officer out. The count is kept in memory, so a restart clears it. If no hashes are set, sign-in is refused.

**Sign-in with a passkey** (WebAuthn). Uses the fingerprint or face check of the officer's device. A passkey can be added only while signed in, and
each request to sign is valid for 5 minutes. Older passkeys that were added without sign-in no longer work. No passkey is registered yet.

**Roles**

| Role | Sees |
|---|---|
| DG State Admin | All 36 districts, statewide records, unverified news, administration pages |
| Division Head | The districts of the division |
| District Collector | One district |
| DIO Desk | One district |

**Access is checked in five places,** so a mistake in one does not open another district:

1. The web app sends a visitor who is not signed in to the sign-in page.
2. The API checks the token and role on each route.
3. The API narrows every query to the officer's districts. An address or question can make the area smaller, never larger.
4. Copilot tools and all three searches use the same district list.
5. The finished copilot answer is checked again for districts outside the area.

**Other protections**

- In production the API does not start with a weak token secret or with SQLite, and the test sign-in route is off.
- Files and web addresses from outside are limited in size, type, time and redirects.
- Private files are sent with "do not store".
- Personal data is removed before text reaches the graph or a copilot answer.

Code: `backend/src/eureka/api/auth.py`, `core/division_scope.py`, `api/routers/webauthn_router.py`, `frontend/MCC/src/middleware.ts`,
`frontend/MCC/src/lib/backendAuth.ts`.

### 17 Backup and release

How a change reaches officers, and how to go back if something is wrong.

![Backup and release](architecture/blueprints/17-backup-and-release.svg)

**Backups**

| Copy | When | What | Kept |
|---|---|---|---|
| On the server | every night at 02:30 | Database without the rows of `media_events` | 14 days |
| On the second server | every night at 03:00 | Database without `media_events` rows, graph, search index, settings and scripts | on that server |
| On the second server, full | Sundays | The same, with `media_events` (4.4 GB) | on that server |

Copies for the second server are encrypted (AES-256) before they leave. They are accepted only when the fingerprints on both sides match.

**Health check.** Every 5 minutes a script asks the API if it is healthy and writes memory and disk use to a log. If the API is down it starts that one container again.
If the private address is down it sets it up again. It never touches the databases.

**Release steps**

1. All 8 GitHub checks pass on the exact commit.
2. The same commit is tried on the test copy.
3. The images in use are tagged, so they can be put back.
4. The database is backed up.
5. New images are built, and database changes run once with Alembic.
6. Only `api`, `celery_worker`, `celery_beat`, `ml_worker` and `mcc` are replaced. The databases keep running.
7. Health, access for each role, logs and pages are checked.

**Going back.** Start the tagged images again. The latest changes (010 and 011) only add tables, so the older program still works with the
newer database. If a later change alters existing data, the saved database copy is needed too.

**Never do this in production:** `docker compose down -v`, `docker volume prune`, `--profile ml`, or a query that reads all of `media_events`.

---

### 18 Department insight

Which department the press writes about, a brief for each one, and the tone before and after an announcement. All of it is switched off until it is approved.

**Department tags** (`departments/`). Fixed word lists in English, Marathi and Hindi find the 21 departments and known schemes in each story. General words need
a second signal. A story can have several departments, or none, which is stored as `UNKNOWN` and never replaced by a default.

> **Not accurate enough yet.** On 123 headlines kept aside from tuning, 81% of the given tags were right (target 85%) and 50% of the departments were found (target 60%).
> A language model made the labels and called 35 of them doubtful, so an officer has to check them first. Until then the tags stay off, and the briefs with them.

**Briefs** (`briefs/`). Drafted at 07:00 for the day before, and on Mondays for the week before. Sentences are templates filled with counts, without a language model, and each
number opens its stories. There is no brief when over 20% of the stories are untagged. Only a state administrator reads, approves or rejects one. Only an approved brief can be copied or printed.

**Before and after** (`insights/tracking.py`). Compares the same number of whole days before and after an announcement, without the day itself. "Better" or "worse" needs a change of
10 points, 5 toned stories on each side and a Fisher exact test below 0.05. The page never says that the announcement caused the change. Announcements are listed for 120 days.

Officers below state level see verified news only, so these pages stay almost empty for them until stories are verified.

## Reference

### Data model

PostgreSQL holds 50 tables. 43 are defined in `backend/src/eureka/models/orm.py`, three belong to older parts (`media_events`, `media_event_totals`, `intelligence_master`)
and four are used by Alembic. The main path of a story:

```mermaid
erDiagram
    source_registry ||--o{ ingestion_runs : "is read in"
    source_registry ||--o{ raw_events : "gives"
    ingestion_runs ||--o{ raw_events : "saves"
    raw_events ||--o{ normalized_records : "is cleaned into"
    normalized_records ||--o{ event_source_links : "supports"
    canonical_events ||--o{ event_source_links : "has sources"
    normalized_records ||--o{ binding_decisions : "is matched by"
    canonical_events ||--o{ fact_check_tickets : "may be a rumour"
    canonical_events ||--o{ verification_cases : "is checked in"
    verification_cases ||--o{ verification_proofs : "holds"
    canonical_events ||--o| headline_checks : "may be sampled in"
    agent_runs ||--o{ agent_tool_calls : "used"
    report_periods ||--o{ report_submissions : "collects"
    report_submissions ||--o{ report_entries : "contains"
    report_entries ||--o{ entry_social_metrics : "counts"
```

**Tables by subject, with approximate rows**

| Subject | Tables |
|---|---|
| Collection | `source_registry` 10, `ingestion_runs` 2,896, `raw_events` 32,132, `normalized_records` 32,244 |
| Stories | `canonical_events` 32,168, `event_source_links` 31,962, `binding_decisions` 2,960 |
| Rumours and scores | `fact_check_tickets` 327 (sample), `pillar_score_snapshots` 3,356, `scoring_config_versions` |
| Checking | `verification_officers`, `verification_cases`, `verification_proofs`, `headline_checks` 0, `human_review_actions` 249 |
| Sending on | `outbox_events` 9,830 |
| Places and offices | `divisions`, `districts` 36, `district_aliases`, `district_adjacency` 73, `departments`, `information_offices`, `users` |
| District reports | `report_parameters` 51, `report_periods`, `report_submissions` 135, `report_entries` 6,885, `entry_social_metrics` 675 |
| District pages, sample | `district_positions` 360, `scheme_hoardings` 108, `clippings` 144, `social_posts` 144, `tv_clips` 72, `ticker_items` |
| Copilot record | `agent_runs` 174, `agent_tool_calls` 110, `copilot_feedback` |
| Names found in text | `extracted_entities`, `entity_mentions`, `extracted_relations`, `extraction_checkpoints`, `transcript_segments` |
| Sign-in | `webauthn_credentials` 0 |
| Old headline store | `media_events` 7.15 million, `media_event_totals` |

> `media_events` holds imported headlines that are not Maharashtra data. Do not use it as evidence, and never read all of it at once.

<details>
<summary><b>Every column of every table</b></summary>

`*` is the main key. `->` points to another table. Tables without a `*` have a UUID main key named `id`.

| Table | Columns |
|---|---|
| `source_registry` | `name`, `lane`, `base_url`, `config_json`, `is_active`, `poll_interval_sec`, `last_polled_at` |
| `ingestion_runs` | `source_id -> source_registry.id`, `status`, `items_ingested`, `errors_count`, `error_log`, `started_at`, `completed_at` |
| `raw_events` | `ingestion_run_id -> ingestion_runs.id`, `source_id -> source_registry.id`, `lane`, `payload_hash`, `raw_content`, `raw_metadata`, `ingested_at` |
| `normalized_records` | `raw_event_id -> raw_events.id`, `title`, `cleaned_text`, `detected_language`, `script`, `normalized_timestamp`, `entities`, `claims` |
| `canonical_events` | `title`, `summary`, `primary_language`, `district_code`, `district_name`, `department_code`, `department_name`, `status`, `verification_status`, `sentiment_label`, `sentiment_score`, `first_detected_at`, `last_updated_at` |
| `event_source_links` | `canonical_event_id -> canonical_events.id`, `normalized_record_id -> normalized_records.id`, `similarity_score`, `bound_by`, `bound_at` |
| `binding_decisions` | `normalized_record_id -> normalized_records.id`, `canonical_event_id -> canonical_events.id`, `similarity_score`, `decision_type`, `logic_primitive`, `reasoning`, `decided_at` |
| `fact_check_tickets` | `canonical_event_id -> canonical_events.id`, `claim_text`, `is_rumor`, `event_timestamp`, `refuted_at`, `refuted_within_sla_90m`, `status`, `assigned_to`, `resolution_notes`, `origin` |
| `pillar_score_snapshots` | `window_start`, `window_end`, `district_id`, `district_name`, `volume_score`, `tat_score`, `sentiment_score`, `crisis_sla_score`, `total_composite_score`, `calculation_metadata`, `created_at` |
| `human_review_actions` | `entity_type`, `entity_id`, `reviewer_id`, `role`, `previous_state`, `new_state`, `action_taken`, `comments`, `created_at` |
| `verification_officers` | `username*`, `granted_by`, `granted_at`, `revoked_by`, `revoked_at` |
| `verification_cases` | `event_id -> canonical_events.id`, `decision`, `reason`, `state`, `previous_verification`, `content_hash`, `opened_by`, `opened_at`, `checks`, `checked_fingerprint`, `checked_at`, `closed_by`, `closed_at` |
| `verification_proofs` | `case_id -> verification_cases.id`, `kind`, `title`, `issuer`, `reference`, `issued_on`, `url`, `quote`, `text`, `content`, `mime_type`, `size_bytes`, `sha256`, `added_by`, `added_at`, `removed_at` |
| `headline_checks` | `event_id* -> canonical_events.id`, `position`, `program_district`, `program_tone`, `drawn_by`, `drawn_at`, `district`, `tone`, `checked_by`, `checked_at` |
| `outbox_events` | `aggregate_type`, `aggregate_id`, `event_type`, `payload`, `status`, `retry_count`, `last_error`, `created_at`, `processed_at` |
| `divisions` | `division_code*`, `name_en`, `name_mr`, `hq_district_code`, `display_order`, `is_active` |
| `districts` | `district_code*`, `division_code`, `name_en`, `name_mr`, `former_name_en`, `lgd_code`, `centroid_lat`, `centroid_lon`, `display_order`, `is_active` |
| `district_aliases` | `alias_id*`, `district_code`, `alias_text`, `language`, `alias_type`, `created_at` |
| `district_adjacency` | `adjacency_id*`, `district_a`, `district_b`, `relation_type`, `verified`, `source`, `created_at` |
| `departments` | `department_code*`, `name_en`, `name_mr`, `display_order`, `is_active` |
| `information_offices` | `office_id*`, `office_code`, `office_level`, `division_code`, `district_code`, `name_en`, `name_mr`, `sheet_label_mr`, `in_source_sheet`, `is_active` |
| `users` | `user_id*`, `username`, `email`, `full_name_en`, `full_name_mr`, `role`, `division_code`, `district_code`, `password_hash`, `is_placeholder`, `is_active`, `last_login_at` |
| `report_parameters` | `param_code*`, `sheet_column_index`, `name_mr`, `name_en`, `param_group`, `value_kind`, `applies_to`, `department_code`, `social_platform`, `feeds_volume`, `feeds_sentiment`, `volume_weight`, `display_order`, `is_active` |
| `report_periods` | `period_id*`, `label`, `period_type`, `period_start`, `period_end`, `status`, `created_at` |
| `report_submissions` | `submission_id*`, `period_id -> report_periods.period_id`, `office_id -> information_offices.office_id`, `status`, `submitted_by`, `source_file_name`, `source_sheet_row`, `submitted_at`, `reviewed_at` |
| `report_entries` | `entry_id*`, `submission_id -> report_submissions.submission_id`, `param_code -> report_parameters.param_code`, `raw_value`, `raw_cell_ref`, `parse_status`, `item_count`, `items`, `attachment_mentioned`, `quality_flags` |
| `entry_social_metrics` | `id*`, `entry_id -> report_entries.entry_id`, `platform_key`, `posts`, `likes`, `views`, `comments`, `shares` |
| `scoring_config_versions` | `version*`, `weights`, `parameters`, `is_active`, `notes`, `created_at` |
| `agent_runs` | `principal_id`, `principal_role`, `model_id`, `prompt_version_hash`, `user_query`, `language`, `tools_called`, `validation_result`, `fallback_used`, `latency_ms`, `created_at` |
| `agent_tool_calls` | `run_id -> agent_runs.id`, `tool_name`, `tool_args`, `tool_status`, `duration_ms`, `created_at` |
| `copilot_feedback` | `run_id`, `principal_id`, `rating`, `reason`, `created_at` |
| `district_positions` | `id*`, `district_code`, `category`, `designation_en`, `designation_mr`, `person_name`, `responsibilities_en`, `responsibilities_mr`, `phone`, `email`, `provenance`, `created_at` |
| `scheme_hoardings` | `id*`, `district_code`, `scheme_name_en`, `scheme_name_mr`, `department_code`, `lat`, `lon`, `address`, `size`, `installed_on`, `expires_on`, `status`, `announcement_en`, `announcement_mr`, `image_url`, `provenance`, `created_at` |
| `clippings` | `id*`, `district_code`, `headline`, `outlet`, `language`, `published_at`, `source_url`, `clipping_image_url`, `summary`, `provenance`, `created_at` |
| `social_posts` | `id*`, `district_code`, `platform`, `handle`, `post_url`, `text`, `posted_at`, `engagement`, `provenance`, `created_at` |
| `tv_clips` | `id*`, `district_code`, `channel`, `programme`, `clip_url`, `aired_at`, `start_offset_sec`, `transcript_text`, `provenance`, `created_at` |
| `ticker_items` | `id*`, `kind`, `text_en`, `text_mr`, `link_url`, `created_at`, `expires_at`, `provenance` |
| `webauthn_credentials` | `id*`, `user_id`, `credential_id`, `public_key`, `sign_count`, `transports`, `label`, `registered_signed_in`, `created_at`, `last_used_at` |
| `transcript_segments` | `id*`, `stream_id`, `start_time`, `end_time`, `text`, `language`, `provider`, `model`, `machine_generated`, `created_at` |
| `extracted_entities` | `id*`, `name`, `category`, `canonical_id`, `properties`, `created_at` |
| `entity_mentions` | `id*`, `entity_id -> extracted_entities.id`, `source_table`, `source_id`, `mention_text`, `confidence`, `district_code`, `as_of`, `created_at` |
| `extracted_relations` | `id*`, `source_entity_id -> extracted_entities.id`, `target_entity_id -> extracted_entities.id`, `relation_type`, `source_table`, `source_id`, `confidence`, `as_of`, `created_at` |
| `extraction_checkpoints` | `source_table*`, `last_processed_id`, `last_processed_at`, `records_processed`, `updated_at` |

</details>

**Rules the database keeps itself**

- The same source cannot save the same text twice (`source_id` + `payload_hash`).
- One record can be linked to one event only once.
- One story can have only one open verification case.

**Copies made from PostgreSQL**

| Store | Holds | Filled by |
|---|---|---|
| Neo4j | 3,055 events, 1,576 releases, 36 districts, 22 departments, claims, and 10,000 older media items | Outbox, every 5 seconds |
| Qdrant | 11,400 entries with 768 numbers each, compared by cosine | Index job, every 15 minutes |

Links in the graph: event `AFFECTS` district, event `RELATES_TO` department, release `REPORTS_ON` event, event `CONTAINS_CLAIM` claim, district `BORDERS` district
(146, counted in both directions) and district `HAS_EVENT` media item.

**The outbox** (`tasks/outbox_tasks.py`). An event and its announcement are saved in one transaction. A worker takes up to 100 waiting announcements and locks them, so
two workers never take the same one. It then merges them into Neo4j, so sending twice does no harm. If a batch fails, each item is tried alone. After 5 failures it is marked
`FAILED` and kept.

**Database changes** (`backend/alembic/versions/`)

| Number | Adds |
|---|---|
| 001 | First tables |
| 002 | Copilot record and feedback |
| 003 | District pages: positions, hoardings, clippings, posts, passkeys |
| 004 | Text search and names found in text |
| 005 | Missing tables and unique rules |
| 006 | Record of which change owns which table |
| 007 | District totals for `media_events` |
| 008 | Trusted passkeys only |
| 009 | Stored search column on `canonical_events` |
| 010 | Verification cases, proofs and officers |
| 011 | Headline checks |
| 012 | Sample mark on rumour tickets, scores without a rumour part. The live database is here |
| 013 | Department tags, kept alerts, briefs and tracked announcements. Only adds tables |

### Scheduled jobs and queues

| Job | Every | Queue | Code |
|---|---|---|---|
| Send outbox events to the graph | 5 seconds | `outbox` | `tasks/outbox_tasks.py` |
| Check alert rules | 5 minutes | `processor` | `alerts/rules_engine.py` |
| Read news feeds | 10 minutes | `quad_ingestion` | `ingestion/rss_connector.py` |
| Read fact-check feeds for suggestions, off by default | 15 minutes | `quad_ingestion` | `ingestion/fact_checks.py` |
| Find stories that were missed | 10 minutes | `irf_binding` | `irf_binding/binding_tasks.py` |
| Calculate scores | 15 minutes | `processor` | `scoring/scoring_tasks.py` |
| Refresh the search index | 15 minutes | `ml_inference` | `copilot/evidence_index.py` |
| Import official releases | 24 hours | `quad_ingestion` | `ingestion/mahasamvad.py` |
| Back up, on the server | 02:30 daily | cron | script on the server |
| Back up, second server | 03:00 daily | cron | script on the server |
| Health check | 5 minutes | cron | script on the server |

| Worker | Queues |
|---|---|
| `celery_worker` | `default`, `quad_ingestion`, `irf_binding`, `processor`, `outbox` |
| `ml_worker` | `processor`, `ml_inference` |
| nobody in production | `stgnn` (training) and `hermes` (drafting) |

Jobs are JSON only. A job is marked done only after it finishes, and it goes back to the queue if its worker dies. Each worker process takes 4 jobs at a time. Times are UTC.

### Models

All run on the server's own processor. Files are not in Git.

| Use | Model | Size on disk | Notes |
|---|---|---|---|
| Tone | `cardiffnlp/twitter-xlm-roberta-base-sentiment`, tuned on 1,022 headlines | 289 MB | ONNX INT8. 74% on 61 test headlines. The folder is still called `muril` |
| Meaning search | `intfloat/multilingual-e5-base` | 1.4 GB | ONNX INT8, 768 numbers |
| Close reading | `cross-encoder/mmarco-mMiniLMv2-L12-H384-v1` | 130 MB | ONNX INT8, 512 tokens |
| Question sorter | Small linear model on top of the e5 numbers | 72 KB | 10 subjects, 79 of 88 test questions right |
| Forecast | A3T-GCN | 176 KB | Not used, sheet 12 |
| Speech | `Systran/faster-whisper-small` | 464 MB | INT8 |
| Copilot text | Qwen2.5-3B, tuned with DPO, Q4_K_M | 1.8 GB | GGUF, llama.cpp, 4,096 tokens of context |

`eureka_api` has no ONNX or PyTorch. It asks `ml_worker` through Redis. Each kind of request has its own time limit and pauses for 30 seconds after repeated timeouts, so a slow model cannot block the API.

Training scripts are in `backend/scripts/` (`train_muril_sentiment.py`, `train_question_sorter.py`, `train_nirdeshak_qlora.py`, `train_stgnn_live.py`). Training and replacing a model need approval.

### API routes

"Own area" means that the result is limited to the officer's districts. Unless noted, a route needs a signed-in officer.

<details open>
<summary><b>News, places and records</b></summary>

| Route | Use |
|---|---|
| `GET /api/v1/activity` | Recent news, releases and tone, own area |
| `GET /api/v1/districts/{code}/positions`, `/hoardings`, `/clippings`, `/releases`, `/social`, `/tv` | District page sections |
| `GET /api/v1/hoardings` | Hoardings, own area |
| `GET /api/v1/public-records`, `/public-records/videos` | Published figures and official videos |
| `GET /api/v1/sources/{source_type}/{source_id}` | The record behind a source link |
| `GET /api/v1/ticker` | Ticker text. No sign-in |

</details>

<details>
<summary><b>Scores, alerts, forecast and reports</b></summary>

| Route | Who |
|---|---|
| `GET /api/v1/scoring/leaderboard`, `/scoring/district/{district_id}` | State, collector, DIO |
| `GET /api/v1/scoring/latest`, `POST /api/v1/scoring/calculate` | State |
| `GET /api/v1/alerts/rules`, `/alerts/active` | All roles, own area |
| `POST /api/v1/alerts/evaluate` | State, division |
| `GET /api/v1/predictive/stgnn` | All roles (sheet 12) |
| `GET /api/v1/reports/district-performance` | All roles, own area |

</details>

<details>
<summary><b>Verification</b></summary>

All start with `/api/v1/verification`.

| Route | Who |
|---|---|
| `GET /me` | Anyone signed in: may I verify? |
| `GET`, `POST /officers`, `DELETE /officers/{username}` | State |
| `GET /events`, `GET /events/{event_id}` | Verification officers, own area |
| `POST /events/{event_id}/cases` | Verification officers, own area |
| `POST /cases/{case_id}/proofs`, `DELETE /cases/{case_id}/proofs/{proof_id}` | Verification officers, own area |
| `GET /cases/{case_id}/proofs/{proof_id}/file` | Verification officers, own area |
| `POST /cases/{case_id}/recheck`, `/publish`, `/withdraw` | Verification officers, own area |
| `GET`, `POST /headline-checks`, `POST /headline-checks/{event_id}` | State-level verification officers |
| `GET /api/v1/conclusions/`, `POST /api/v1/conclusions/{event_id}/review` | State, collector, DIO |

</details>

<details>
<summary><b>Copilot and Hermes</b></summary>

| Route | Who |
|---|---|
| `POST /api/v1/copilot/query` | Signed in, own area. Live stream |
| `POST /api/v1/copilot/feedback` | Signed in |
| `GET`, `DELETE /api/v1/copilot/memory`, `DELETE /api/v1/copilot/memory/{memory_id}` | Own entries only |
| `GET /api/v1/hermes/health` | No sign-in |
| `POST /api/v1/hermes/execute`, `/translate` | Signed in |
| `GET /api/v1/hermes/dm-pipelines`, `/dossiers/{dossier_type}`, `/stats`, `/districts` | Signed in |
| `GET /api/v1/hermes/feedback-loop` | All roles |
| `GET /api/v1/hermes/dm-queue/{district_code}`, `POST /api/v1/hermes/dm-pipelines/{ticket_id}/action` | State, collector |
| `GET`, `POST /api/v1/rumours` | Signed in, own area |
| `POST /api/v1/rumours/{ticket_id}/answer` | State, collector, own area |

</details>

<details>
<summary><b>Bringing data in, speech and print</b></summary>

| Route | Who |
|---|---|
| `POST /api/v1/quad/import/csv`, `/quad/ingest/{source_id}`, `/quad/scrape` | State, DIO |
| `GET /api/v1/quad/sources` | State, collector, DIO |
| `POST /api/v1/ingestion/print-clipping` | All roles |
| `POST /api/v1/transcription/chunk`, `GET /transcription/history`, `/transcription/stream` | Signed in |
| `POST /api/v1/jobs/trigger-ingestion` | State |

</details>

<details>
<summary><b>Sign-in and operations</b></summary>

| Route | Who |
|---|---|
| `POST /api/v1/auth/webauthn/register-options`, `/verify-registration` | Signed in |
| `POST /api/v1/auth/webauthn/login-options`, `/verify-login` | No sign-in, because these are the sign-in |
| `GET /api/v1/auth/webauthn/credentials`, `DELETE /api/v1/auth/webauthn/credentials/{credential_id}` | Own passkeys |
| `POST /api/v1/auth/token` | Development only, off in production |
| `GET /health`, `GET /api/v1/health` | No sign-in |
| `GET /api/v1/ops/pipelines` | State: how fresh each step and each news feed is |
| `GET /api/v1/alerts/inbox`, `POST /api/v1/alerts/inbox/{id}/read`, `/read-all` | Own area |
| `GET /api/v1/departments`, `/{code}` | Own area |
| `GET`, `POST /api/v1/tracking`, `DELETE /api/v1/tracking/{id}` | Own area |
| `/api/v1/briefs` and everything below it | State |
| `GET /api/v1/graph/spatio-temporal` | State |
| `GET /api/v1/ipcs/status` | State, DIO |

</details>

### Settings

Settings are read from the server's `.env` file, which is never in Git. Definitions are in `core/config.py` and `copilot/config.py`. The most important ones:

| Setting | Default | Meaning |
|---|---|---|
| `ENVIRONMENT` | development | `production` turns on the strict checks |
| `RSS_POLL_INTERVAL_SECONDS` | 600 | How often feeds are read |
| `MAHASAMVAD_POLL_INTERVAL_SECONDS` | 0, and 86400 on the live site | How often releases are read. 0 turns it off |
| `GOOGLE_STUDIO_API_KEY`, `GOOGLE_STUDIO_FALLBACK_API_KEYS` | none | Main translation key, and comma-separated keys tried when it is refused. Set only on `celery_worker`. Empty means stored stories are not translated |
| `FACT_CHECK_POLL_INTERVAL_SECONDS` | 0, and 900 when switched on | How often fact-check feeds are read. 0 turns it off |
| `DEMO_ACCOUNTS` | the demonstration account | Usernames whose rumour reports are samples |
| `OUTBOX_BATCH_SIZE`, `OUTBOX_MAX_RETRIES` | 100, 5 | Sending to the graph |
| `EVIDENCE_INDEX_INTERVAL_SECONDS` | 900 | Refresh of the search index |
| `ML_CONFIDENCE_THRESHOLD` | 0.55 | Below this, tone goes to human review |
| `ALERT_NEGATIVE_RATIO_THRESHOLD`, `ALERT_MIN_STORIES` | 0.60, 5 | Share of negative news for an alert, and the fewest stories |
| `ALERT_STORE_ENABLED` | false | Keeps alerts for the Notifications page |
| `ALERT_EMAIL_ENABLED`, `ALERT_EMAIL_RECIPIENTS_JSON`, `SMTP_*` | false, empty | Email for critical alerts |
| `DEPARTMENT_TAGS_ENABLED`, `DEPARTMENT_BRIEFS_ENABLED` | false, false | Department tags and briefs |
| `COPILOT_ENABLED`, `COPILOT_KILL_SWITCH` | false, false | Turns the copilot on, or stops it at once |
| `COPILOT_RATE_LIMIT_USER_PER_MIN`, `COPILOT_RATE_LIMIT_GLOBAL_PER_MIN` | 10, 60 | Question limits |
| `COPILOT_RERANKER_MIN_SCORE` | 0.30 | Lowest score for evidence |
| `COPILOT_LOCAL_LLM_URL` | none | Address of the local model. Empty means answers without a model |
| `TONE_MODEL_TRAINED_AT` | 26 December 2026, 16:00 UTC | Only later headlines can enter the headline check |
| `NEXT_PUBLIC_MCC_DEMO_DATA` | not set | Allows labelled sample data in the web app |

Secrets, by name only: `POSTGRES_PASSWORD`, the Redis and Neo4j passwords, `QDRANT_API_KEY`, `JWT_SECRET_KEY`, `COPILOT_SECRET_SALT`, `JWT_SECRET` and `FASTAPI_JWT_SECRET` (web app),
`MCC_OFFICER_PIN_HASHES`, and optional keys for Gemini and Thesys.

### What happens when a part fails

This is how the parts are built to behave. Not every case has been tried on the live site.

| Part | What officers notice | What the system does |
|---|---|---|
| A news feed | Nothing, or fewer new stories | Records the error in `ingestion_runs`, tries again in 10 minutes |
| `ml_worker` | New stories have no tone. Search order is a little worse | Search uses the joined order. Speech, print and forecast routes say "unavailable" |
| `eureka_llm` | Plainer copilot answers | Code writes the answer from the same evidence |
| Qdrant | Fewer results for differently worded questions | Word and link search continue |
| Neo4j | No link results | The outbox waits and sends everything later |
| Redis | No new stories, and slower copilot answers | Jobs start again when it returns. The sweep finds missed stories |
| PostgreSQL | Pages say "unavailable" | Nothing is made up. The site returns when the database does |
| API | Pages say "unavailable" | The health check starts it again within 5 minutes |
| The whole server | The site is down | Restore from the second server. There is no standby server |

### Tests

| Set | What it covers |
|---|---|
| `backend/tests/` | API, access, matching, scoring, verification, copilot and database changes. 1,258 passed and 1 was skipped on the released version |
| `frontend/MCC/tests/` | 193 tests of the web app |
| `backend/evals/nirdeshak_questionnaire_100.json` | 100 copilot questions. 96 pass offline, with no access mistakes. The other 4 need a forecast |
| `backend/evals/nirdeshak_heldout_45.json` | 15 questions in three languages |
| `backend/evals/nirdeshak_boundary_24.json` | Questions that are off our subject, or nearly so |
| `backend/evals/question_sorter_test.json` | Test questions for the sorter |

The 100 questions are a check against new mistakes. They do not measure real quality, because the copilot model was tuned on many of them.

GitHub runs five workflows with 8 checks on every change to `main`: two backend test runs, tests on a real PostgreSQL, a check for secrets and file hygiene,
web app tests and build, a second web app check, the older root app, and a page speed check (Lighthouse).

```bash
uv run pytest backend/tests/ -v                         # backend
cd frontend/MCC && npm test && npx tsc --noEmit         # web app
uv run python backend/evals/run_live_questionnaire_eval.py --testclient --json-out out.json --md-out out.md
```

### Main design choices

| Choice | Reason | Cost |
|---|---|---|
| PostgreSQL is the main record. Neo4j and Qdrant are filled from it | One place to back up. The other two can be built again | They can be a few minutes behind |
| Changes leave through `outbox_events` | An event and its announcement are saved together, so none is lost | One more table and job |
| Models run on the server's own processor | No graphics card is needed, and records stay on the server | The local model writes slowly, about 14 tokens a second |
| Only `ml_worker` loads ONNX models | The API stays small and restarts quickly | Each model call goes through Redis |
| Access is checked in the API, in each search and again on the answer | A mistake in one layer does not show another district's data | Some repeated work |
| Keyword rules run first, then the trained question sorter | Known wording stays predictable. New wording still finds the right tool | Rules need care in three languages |
| The copilot answers from records or says it does not know | Officers can check every answer | Some questions get no answer |
| Without rumours the score is partial and says so. Without evidence or tone there is no score | An invented value would look real | Partial and complete scores cannot be compared directly |
| Everything runs on one server | Simple and cheap to run | If it fails, the site is down until it is restored |

### Where the code is

| Part | Folder |
|---|---|
| API routes | `backend/src/eureka/api/` |
| Collection and tagging | `backend/src/eureka/ingestion/`, `backend/src/eureka/irf_binding/` |
| Models | `backend/src/eureka/processor/` |
| Scoring and alerts | `backend/src/eureka/scoring/`, `backend/src/eureka/alerts/` |
| Proof checks | `backend/src/eureka/verification/` |
| Copilot | `backend/src/eureka/copilot/` |
| Reply drafting | `backend/src/eureka/hermes/` |
| Published records | `backend/src/eureka/public_records/` |
| Jobs and queues | `backend/src/eureka/core/celery_app.py`, `backend/src/eureka/tasks/`, `backend/src/eureka/workers/` |
| Settings, database, district list | `backend/src/eureka/core/` |
| Tables | `backend/src/eureka/models/orm.py`, changes in `backend/alembic/` |
| Import, training and repair scripts | `backend/scripts/` |
| Web app | `frontend/MCC/src/`. The `src/` folder at the top is an older copy, kept only for its tests |
| Tests of answer quality | `backend/evals/` |
| These drawings | `docs/architecture/` |

### Known gaps

**Data**

- Scores are partial until real rumours are reported, and low until stories are verified.
- There are no real rumour tickets yet. The reporting page is built (sheet 08) and needs officers who use it and collectors who answer within 90 minutes.
- The scheduled job scores the whole state only. No job saves a score for each district.
- The crisis pages show the 39 open sample tickets, labelled, until a real rumour is reported.
- Department tags miss their accuracy target (sheet 18).
- The forecast has no valid history to learn from, so it stays off.
- Social media posts, other TV channels, officer names and hoardings outside Mira Bhayandar have no data source. They are labelled Sample.
- District grievance figures are from June 2025. The state portal does not allow programs to read newer district figures.
- `media_events` is not Maharashtra data and still takes 4.4 GB.
- The meaning-based index is still being filled (sheet 10).
- `media_event_totals` is empty on the live site, so the district performance report is slow or gives up.

**People**

- The accuracy of district and tone tags has not been checked by an officer yet.
- No verification officer has been named and no passkey has been registered.

**Technical**

- The website is open to the internet through Tailscale Funnel. The API stays on the private Tailscale network. A permanent public address is not decided.
- There is one server and no standby.
- Some score columns have misleading names (sheet 07).
- Two copies of the web app exist, and only `frontend/MCC` is current.
