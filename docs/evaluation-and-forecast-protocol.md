# Evaluation and forecast protocol

## Question sets

| Set | Use | Limit |
|---|---|---|
| `nirdeshak_questionnaire_100.json` | Regression gate | 79 of 96 distinct questions were in the last fine-tuning data, so it does not measure a tuned model |
| `nirdeshak_heldout_45.json` | English, Hindi and Marathi versions of 15 questions | Used to fix the off-topic gate on 2026-12-26. Now a regression set |
| `nirdeshak_boundary_24.json` | Off-topic questions and near misses. 12/24 on 2026-12-26 | Not used for tuning. Do not add its subjects to the gate, or replace it first |

Run `evals/score_answer_integrity.py` on every report. The questionnaire scorer passes an answer whose figures have all been changed.

Evidence counts depend on the date, because answers use 7 to 30 day windows. Compare two versions only on the same day and database.

## Model comparison

Use the same evidence packs, prompts, temperature 0 and three repeats for every arm. Score supported figures, correct refusals, scope, language and latency.

| Arm | Set-up |
|---|---|
| A | Deterministic answer, no model |
| B | Base Qwen2.5-3B |
| C | B with the current DPO weights |
| D | C with typed intent routing |
| E | D with session memory |
| F | E with a relevance floor from the reranker |

An arm replaces the one before it only if unsupported figures stay at zero, scope stays at 100% and the gain holds in all three languages. No arm has been run: the model file is not on the development machine. Training needs separate approval.

## Forecast data needed

- 36 districts by 6-hour period, at least 180 days, from real sources only
- counts by event time, not import time, with a flag for periods when collection was down
- a source for every row, so generated rows can be excluded
- targets: event count and open rumours 6 hours ahead

A model may be published only if it beats every baseline listed (last value, same period last week, moving average, pooled negative binomial), with the lower bound of the 95% interval above zero, over at least 8 full weeks of rolling origins, for each target. The published model must be the one evaluated.
