# Release candidate `rc/eureka-2026-12-26`

Now part of `codex/pr-sweep-rc`, which is pushed. Nothing here has run on Mahaconnect. Each step marked **approval** needs an explicit yes.

## 1. Contents

| Part | Branch | What it changes |
|---|---|---|
| Base | `main` `60cf084`, PR #35 `cf4ab18`, PR #36 `886d690`, integration lab `d1dd335` | Copilot grounding, scope and scores |
| Security and totals | `lab/eureka-endpoint-hardening` | Login on every route, passkey binding, private secrets, MCC sign-in, media totals, district and number checks |
| Pipelines | `lab/eureka-pipeline-continuity` | Lost work is recovered, outages pause instead of failing rows, evidence index schedule |
| Command center | `lab/eureka-mcc-honest-data` | Live data or "unavailable" in place of invented figures |

The forecast branch `lab/nirdeshak-forecast-artifact` is left out: its skill gate can still accept a model without skill.

## 2. Suggested pull requests (approval to push)

PR #35 needs an approving review first. After it, merge in this order, each on top of the last: PR #36, integration lab, security and totals, pipelines, command center. Smaller pull requests are easier to review and to roll back than one of 197 files.

## 3. Database impact

- `007_media_event_totals` creates one empty table and one trigger function. It does not read or change `media_events`. Its downgrade drops both.
- `008_passkey_trust` adds one column to `webauthn_credentials`. Run it before the new API starts, because the API reads the column. Existing passkeys start untrusted and stop working. No row is deleted.
- `009_event_search_column` adds a stored search column and an index to `canonical_events`. Production had 2,936 rows on 2026-12-26, so it is quick. Run it before the new API starts: without the column, event search returns nothing.
- **Do not run the backfill on the current data.** Production's 7,154,014 `media_events` rows are imported headlines (`LAKE-` ids), not Maharashtra records. Reports now skip them through the `event_type` index (0.4 ms on production, read-only check). If the table ever holds real records in volume:
- `scripts/backfill_media_totals.py --apply` reads all of `media_events` once and blocks writes to it until it commits. This is the one deliberate exception to the no-full-scan rule. **Approval** and a quiet period are required. Without `--apply` it only prints an estimate.
- Until the backfill runs, reports use the old query with a 15 second limit.
- After the backfill, every write to `media_events` also updates the totals. Two writers that touch the same districts in opposite order can deadlock, and PostgreSQL then cancels one. Keep write transactions short and retry.

## 4. Configuration (approval)

Set these before the new images start. Production and staging refuse to start sign-in with the published defaults.

| Setting | Where | Note |
|---|---|---|
| `ENVIRONMENT=production` | API and workers | If unset it means development, which accepts the published key |
| `JWT_SECRET_KEY` | API and workers | Private value, 32 characters or more |
| `FASTAPI_JWT_SECRET` | MCC | Same value as the API key |
| `JWT_SECRET` | MCC | Private value for MCC sessions |
| `MCC_OFFICER_PIN_HASHES` | MCC | JSON built with `node scripts/hash-officer-pin.mjs <username>`. The old shared PINs no longer work |
| `NEXT_PUBLIC_MCC_DEMO_DATA` | MCC build | Leave unset in production |

New settings with safe defaults: `RAW_EVENT_SWEEP_*`, `EVIDENCE_INDEX_*`, `OUTBOX_OUTAGE_MAX_BACKOFF_SECONDS`.

`MAHASAMVAD_POLL_INTERVAL_SECONDS` is 0, so the import of new official releases is off. Set 86400 on `celery_worker` and `celery_beat` for a daily import (**approval**).

Changing the keys signs everyone out.

## 5. Before deployment

0. Set `WEBAUTHN_RP_ID` and `WEBAUTHN_ORIGIN`. Production uses `localhost`, so passkeys cannot work there.
1. Confirm that the exposed SSH key is removed and the exposed password is rotated.
2. Tell officers that districts without records now show "No data" instead of 15/100. No passkeys were registered in production on 2026-12-26. Any added before the release stop working and must be registered again.
3. Back up PostgreSQL and confirm that the dump lists `media_events` and `webauthn_credentials`. Restore it into a scratch database at least once.
4. Copy the protected host files to `~/mahaconnect_env_backups/` with a timestamp.
5. Record the current image of each stateless service for rollback.
6. Click through MCC in a browser with the backend up and down. The build and sign-in were tested by request only.

## 6. Deployment sequence (approval)

1. Fast-forward the host checkout to the approved `main`. Stop if the host-only files show changes.
2. Build the images. Do not start them yet.
3. Run `alembic upgrade head` from the new API image. Expect revision `009_event_search_column`.
4. Recreate `api`, `celery_worker`, `celery_beat` and `ml_worker` with `--no-deps`. Never add `--profile ml`, and never touch volumes.
5. Run the smoke tests in section 8.

## 7. Pipeline activation (approval)

Beat starts two new jobs on deployment: a sweep for unprocessed raw events every 10 minutes (at most 100 events, up to 7 days old) and the evidence index refresh every 15 minutes. The second does nothing until `COPILOT_EVIDENCE_INDEX_ENABLED` is on.

These stay off: new connectors, crawling, and requeueing outbox rows that have already failed. No pipeline yet runs unattended from source to published fact, because no screen lets an officer approve an event.

### Official release archive (approval)

`scripts/fetch_mahasamvad.py` downloads DGIPR's releases and `scripts/import_mahasamvad.py` loads them as approved, verified events. The API image does not contain `scripts/`, so mount that folder.

1. Run `python scripts/import_mahasamvad.py releases.jsonl` to preview counts. A dry run creates no run ID.
2. After approval, repeat with `--apply`. Save the ID logged as `Mahasamvad import run` and confirm completion. An import with no new releases creates no run ID. Refresh the smart search index to embed the releases on `ml_worker`.
3. To check rollback eligibility, run `python scripts/import_mahasamvad.py --remove RUN_ID` with the applied run's ID. Add `--apply` to remove the entire run atomically. Incomplete runs, changed links and downstream dependencies block removal. Investigate a refusal before proceeding.

## 8. Smoke tests

| Check | Expected |
|---|---|
| `/health` | 200 |
| `/api/v1/reports/district-performance` without a token | 401 or 403 |
| The same with a collector token | Only that collector's district |
| `POST /api/v1/jobs/...` in production | 403 |
| `/api/v1/ops/pipelines` as state admin | 200, `scores` fresh after 15 minutes |
| Copilot: own district, another district, "Nagpurat score" | Answer, refusal, refusal for a Palghar collector |
| Copilot: forecast question | Says no forecast is available |
| MCC sign-in with an old shared PIN | Refused, and refused for 15 minutes after five wrong tries |
| MCC page without a session | Goes to sign-in |
| Passkey registered before the release | Refused |
| Neo4j districts and borders | 36 and 146 |

## 9. Roll back when

- `/health` fails for more than 2 minutes, or any container restarts repeatedly
- any answer or report shows a district outside the officer's scope
- API error rate above 2% for 5 minutes, or copilot p95 above 5 seconds for 10 minutes
- resident memory of `ml_worker` and `llm` together above 14 GB

To roll back, recreate the four stateless services from the recorded images. The new table and column can stay, because the old code ignores them. The old images also bring back the sign-in holes, so block the passkey routes while they run. If writes to `media_events` slow down after the backfill, drop the four `media_event_totals_*` triggers. The table must then be emptied, so that reports return to the live query.

## 10. Monitoring for the first 48 hours

Watch `/api/v1/ops/pipelines` every 5 minutes, outbox pending and failed counts, 401 and 403 rates, memory of `ml_worker` and `llm`, and disk use on the rotational volume.

## 11. Known limits

- Scores stay stopped after this release. The scoring job fails while no rumour ticket is younger than its window, and nothing creates tickets. Last snapshot: 2026-12-09.
- Every approved event in production came from seed scripts, until the release archive is loaded. No connector event has been approved.
- Off-topic questions: the gate refuses only questions that ask for a fact the platform does not record. On 15 unseen off-topic questions it caught 3. The rest get a district summary. It was narrowed because a wider list refused real questions about protests and security.
- Forecast questions are refused until a valid forecast exists.
- Many MCC pages still show sample data, marked as such.
- `/api/v1/scoring/leaderboard` reads bundled CSV files and is labelled `demo`.
- Tokens cannot be revoked before they expire. The API's own `/auth/token` has no limit on attempts, and the MCC limit is per process and resets on restart.
- Dossiers are fixed samples, labelled `demo`.
