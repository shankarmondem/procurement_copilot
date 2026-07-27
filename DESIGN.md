# Design Document — Procurement Level-1 Helpdesk Assistant

## Architecture overview

```
                         ┌─────────────────────┐
   User question   ───▶  │   Intent Router      │
                         │ (rule-based keyword  │
                         │  + regex classifier)  │
                         └──────────┬───────────┘
                                    │
        ┌───────────────┬──────────┼──────────────┬───────────────┐
        ▼                ▼                        ▼               ▼
  policy_qa       structured_query           unspsc_lookup      hybrid
        │                │                        │               │
        ▼                ▼                        ▼               │
  BM25 retrieval    NL→SQL via LLM          Direct SQL lookup      │
  over tiered KB    (schema-constrained,    against unspsc         │
  corpus            SELECT-only, executed   master table            │
        │           in DuckDB)                    │                │
        ▼                │                        │                │
  LLM synthesis          │                         │                │
  w/ citations           ▼                         ▼                │
        │           Result formatting        Result formatting      │
        └────────────────┴────────────┬───────────┘                │
                                       ▼                            │
                              Answer + sources ◀────────────────────┘
                              (hybrid = policy + data, concatenated)
```

Everything downstream of the router is independently testable: retrieval
quality, SQL correctness, and answer synthesis are three separate concerns
with three separate places to add unit tests, rather than one monolithic
prompt trying to do everything.

## Key design decisions and tradeoffs

### 1. Rule-based router instead of an LLM classifier
**Decision:** classify intent with keyword/regex rules, not a model call.
**Why:** the four intents in a Level-1 helpdesk are narrow and stable. A
keyword router is free, has zero latency, and — critically for an audited
enterprise process — is 100% reproducible and debuggable ("why did this route
to structured_query?" has a one-line answer). The eval harness caught real
router bugs (see Metrics doc) and they were fixable in minutes because the
logic is transparent, not buried in a prompt.
**Tradeoff:** it doesn't generalize to phrasings the keyword list didn't
anticipate. Iteration 2 adds an LLM-based fallback specifically for
low-confidence cases rather than replacing the rule-based layer wholesale.

### 2. BM25 (lexical) retrieval instead of dense embeddings
**Decision:** rank_bm25 over the chunked corpus; no embedding model, no vector DB.
**Why:** procurement questions are dominated by exact terms that must match
precisely — UNSPSC codes, dollar thresholds, acronyms (DVBE, LPA, PO), supplier
and department names. Lexical match is at least as reliable as semantic
similarity for these, is fully offline (no embedding API cost/latency), and is
trivially explainable ("this doc matched because it contains X, Y").
**Tradeoff:** BM25 will miss pure paraphrase ("what's the deal with buying
software" vs. policy text "SaaS, cloud, data access"). Iteration 2 plan: add a
dense layer as a second signal, not a replacement, and combine via
reciprocal-rank fusion.
**A real bug this surfaced and fixed:** raw BM25 initially ranked a generic
external NGO procurement manual above this company's own authoritative policy
document, purely because the external manual repeats dollar-threshold language
more often. Fixed with a document-authority tier multiplier (see below) —
this is a curation problem, not a ranking-formula problem, and the fix is
documented as such rather than papered over with a fancier retrieval algorithm.

### 3. Document authority tiering
**Decision:** apply a manually-assigned multiplier per source document
(company policy > internal system guides > external reference manuals >
off-topic noise), rather than trusting raw term-frequency ranking.
**Why:** an enterprise KB is not internally homogeneous in authority. A generic
external template document being well-written and keyword-dense is not the
same as it being correct for this company.
**Tradeoff:** the tiers were inferred from a one-time manual content review for
this take-home. In production this must become metadata that a content owner
sets at ingestion time (iteration 2 governance workflow), not something an
engineer eyeballs once and hardcodes.

### 4. Text-to-SQL over DuckDB instead of a pandas/code-execution agent
**Decision:** the LLM generates a single SQL SELECT statement against a fixed
schema; the app validates it's read-only (regex-blocks INSERT/UPDATE/DELETE/
DROP/ATTACH/etc.) and executes it in DuckDB.
**Why:** SQL is a bounded, auditable language — a generated query can be shown
to a user or a DBA and understood at a glance. An LLM-written arbitrary Python/
pandas agent is a code-execution surface with a much larger attack/error
surface for the same job. DuckDB also runs directly over the CSVs with no ETL
step and no separate database server, and it comfortably handles the ~150K-row
PO table (see Metrics doc for a data-quality note on this file).
**Tradeoff:** confined to what's expressible in the fixed schema; new
structured-data question types need schema/prompt updates.

### 5. Pluggable LLM client with a deterministic offline fallback
**Decision:** `llm/llm_client.py` calls a real model (Anthropic or OpenAI) if a
key is present in the environment, and otherwise falls back to a documented,
non-hallucinating offline mode: template-matched SQL for structured queries,
and extractive (not generative) answers for policy Q&A.
**Why:** two reasons. Product reason — an enterprise buyer shouldn't be locked
to one LLM vendor for a system meant to run for years. Practical reason for
this exercise — this sandbox has no API key provisioned, so the offline mode
is what actually produced every number in the Metrics doc; it is labeled
"(offline mode)" in every answer so no one mistakes a template match for a
generative one. With `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` exported, the
exact same code path produces real generated SQL and real synthesized,
citation-grounded prose — nothing else in the pipeline changes.
**Tradeoff:** offline mode only covers question shapes with a matching
template; it visibly declines anything else rather than guessing, which is
the correct behavior for a system that must not hallucinate, but means
"coverage" in this demo is partly a function of the golden set, not general
language understanding — flagged explicitly in the Metrics doc.

### 6. Chunking strategy: structural units first, sliding window second
**Decision:** chunk by page (PDF), heading-delimited section (DOCX), or slide
(PPTX) first; only apply a word-count sliding window if that natural unit is
still too long.
**Why:** preserves citation precision ("page 4", "slide 12") which matters
for an auditable procurement answer, and keeps each chunk topically coherent
rather than an arbitrary word-count cut that could split a rule from its
qualifying condition mid-sentence.
**Tradeoff:** page/slide-based chunks vary in size; some (dense PDF pages,
long DOCX sections) still needed the secondary sliding window.

## What was NOT built and why (explicit scope cuts)
- **No vector DB / semantic search** — not justified yet; see #2 above.
- **No web UI** — CLI is sufficient to prove and evaluate the reasoning
  pipeline; a UI is a separate, largely mechanical effort better spent in
  iteration 2 once the pipeline is validated.
- **No write-back to Ariba** — this is a Level-1 *information* helpdesk, not
  an agent with transactional authority; giving it write access before it has
  a production track record would be the wrong risk order.
- **No conversation memory across turns** — single-turn Q&A covers the sample
  questions and the golden set; multi-turn adds real complexity (context
  carry-over, ambiguity resolution) that's better scoped once single-turn
  quality is proven.
- **No PII/entitlement filtering on structured query results** — the sample
  data here is public California procurement data with no sensitive fields,
  so this wasn't exercised, but it is called out explicitly in the product
  plan as a hard requirement before any real spend/AP data goes live.
