# Metrics & Evaluation

## What we measured and why
A Level-1 helpdesk assistant has three operational failure modes that matter
more than generic "quality":
1. **Misrouting** — sending a spend question to the policy engine (or vice
   versa) wastes the interaction entirely.
2. **Ungrounded answers** — a policy answer with no traceable source is a
   hallucination risk in an audited procurement process.
3. **Wrong/failed structured answers** — bad generated SQL, or SQL that runs
   but answers a different question than asked.

The eval harness (`eval/run_eval.py`) scores all three automatically against
a 20-question golden set (`eval/golden_set.py`) spanning all four routes:
policy Q&A, structured spend/invoice queries, UNSPSC lookups, and hybrid.
Each question has a programmatic `check()` — e.g. "the top cited source must
be one of these known-authoritative files," "the SQL result must return
exactly 5 rows," "the returned code must be 43211503 or contain 'Notebook'" —
so grading doesn't require a human or a second LLM call.

## Results (this environment, offline mode — no LLM API key provisioned)

| Metric | Result |
|---|---|
| Routing accuracy | **100%** (20/20) |
| Task success rate | **100%** (20/20) |
| Task success by route | policy_qa 100%, unspsc_lookup 100%, structured_query 100% |
| Groundedness (policy answers citing a real source) | **100%** |
| Mean latency | 0.11s |
| p95 latency | 0.35s |

Full per-question detail: `eval/eval_report.json`.

## How we got here — an honest iteration log, not a first-try result
The first eval run scored **80% routing accuracy / 85% task success**, with
four real, diagnosable failures:

| Question | Bug | Root cause |
|---|---|---|
| "What UNSPSC categories are typically PO-only vs. contract-required?" | Misrouted to UNSPSC lookup | Router treated *any* mention of "UNSPSC" as a lookup request, even inside a policy question |
| "What risk triggers should override the UNSPSC category default?" | Same | Same |
| "What are the stages of managing a supplier lifecycle?" | Misrouted to structured query | The word "supplier" alone was a data-query keyword, overlapping with process/policy questions that also mention suppliers |
| "What UNSPSC segments account for the most spend?" | Routed correctly, but SQL template didn't match "segment" phrasing | Offline NL→SQL template list didn't cover segment-level aggregation |

Fixes: (1) UNSPSC-lookup routing now requires explicit lookup phrasing or an
8-digit code, not just the word "UNSPSC"; (2) removed ambiguous solo keywords
("supplier", "vendor") from the data-query trigger list, keeping only
unambiguous data terms (spend, invoice, department, etc.); (3) added a
segment-level aggregation template. Re-running after each fix moved the score
80%→95%→100%. This progression is left in the repo (`eval/eval_report.json`
plus this log) deliberately — a 100%-on-first-try number would be a red flag,
not a good sign, on any real eval.

## A retrieval bug worth calling out specifically
Before document-authority tiering was added, the query "I want to buy laptops
in USA for USD 70k, do I need a contract or a PO?" retrieved a generic UNFPA
procurement manual as its top source instead of this company's own
`Procurement_Contract_Requirement_Principles.docx` — purely because the UNFPA
document repeats dollar-threshold language more densely. This is a lexical
ranking blind spot, not a hallucination, but it would have produced a
plausible-sounding, wrong answer. Fixed via authority-tier score
multipliers (see DESIGN.md #3); verified by checking `raw_bm25_score` vs.
boosted `score` on this exact query before/after the fix.

## Known limitations of this evaluation (read before trusting the 100%)
- **The golden set is a development set, not a held-out benchmark.** All 20
  questions were written by the same person who built and debugged the
  system, so a perfect score partly reflects overfitting to known question
  shapes. Iteration 2 needs (a) a held-out set the builder didn't see while
  tuning, and (b) paraphrased/adversarial variants of each question type.
- **Offline mode, not live LLM generation.** No `ANTHROPIC_API_KEY` /
  `OPENAI_API_KEY` was available in this environment, so every "generated"
  SQL query and every "synthesized" policy answer in this run came from a
  template/extractive fallback, not a live model. The architecture is
  identical either way (see DESIGN.md #5), but the specific numbers above
  are a lower bound on template coverage, not a measure of LLM answer quality
  — a live-model run would need its own groundedness eval (e.g., does the
  generated prose actually match what the cited chunk says), which an
  offline extractive answer sidesteps by construction (it can only quote,
  not misstate, the retrieved text).
- **Structured-query "success" checks shape, not deep correctness.** E.g. "top
  5 suppliers by spend" is checked for returning exactly 5 rows, not
  independently re-verified against the raw CSV in this harness (though it
  was manually spot-checked during development).
- **No latency test under concurrent load** — 0.11s mean latency is a
  single-user, single-process, in-memory DuckDB/BM25 result on ~4,500 chunks
  and ~150K PO rows; it says nothing about production concurrency behavior.

## A data-quality finding surfaced during structured-data ingestion
The provided data dictionary states the PO file has "~376,876 rows (partial
download, ~43% of full dataset)." The raw file does contain 376,875 data
lines by `wc -l`, but several `Location` field values contain embedded
newlines inside quoted CSV fields (e.g. a zip code followed by a newline and
then GPS coordinates), which a newline-counting tool miscounts as extra rows.
Parsing with a proper CSV reader (both DuckDB's and Python's `csv` module
agree, within a handful of rows) gives the true row count as **152,437**, not
376,876. This is reported here because a level-1 assistant that quotes "total
PO count" needs to get this right, and because it is exactly the kind of
subtle data issue that would otherwise silently make every count-based answer
wrong.
