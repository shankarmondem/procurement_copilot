# Product Plan — Procurement Level-1 Helpdesk Assistant

## Problem
Procurement stakeholders (requesters, category managers, AP/finance, suppliers)
repeatedly ask a small set of question types — "do I need a PO or a contract",
"what UNSPSC code is this", "how do I do X in Ariba", "what did we spend with
supplier Y" — that today require either institutional memory or a ticket to a
human on the procurement team. Most of these questions have a correct answer
sitting in an existing policy document, system guide, or transactional dataset;
the problem is retrieval and synthesis, not missing knowledge.

## Users & jobs-to-be-done
| User | Job to be done |
|---|---|
| Requester / business stakeholder | "Do I need to engage procurement for this purchase, and if so how?" |
| Category manager / buyer | "What's our exposure to this supplier / category? What does policy say?" |
| AP / finance | "Why is this invoice late/disputed? What's our settlement performance?" |
| Supplier-facing procurement ops | "How do I execute this Ariba workflow (sourcing event, contract, onboarding)?" |

## Iteration plan

### Iteration 1 (this take-home — implemented)
**Goal: prove the core retrieval + reasoning loop works and is measurably grounded.**
- Ingest the existing KnowledgeBase (PDF/DOCX/PPTX) into a searchable, chunked, source-tiered index.
- Ingest PO/spend and invoice data into a queryable analytic store (DuckDB).
- Ingest the UNSPSC master hierarchy as a first-class lookup table.
- Rule-based router that classifies a question into: policy Q&A, structured
  spend/invoice query, UNSPSC lookup, or hybrid, and dispatches to the right tool.
- LLM-backed answer synthesis (pluggable to Anthropic/OpenAI) with a documented,
  fully-functional offline fallback so the system is demoable/testable without
  live API spend.
- CLI chat interface.
- An evaluation harness with a 20-question golden set and objective, automatic
  pass/fail scoring (no human grading required) covering all four routes.
- **Explicitly out of scope for iteration 1:** authentication/RBAC, a web UI,
  write-back actions into Ariba, conversation memory across turns, non-English
  support, real-time data refresh, dense/semantic retrieval.

### Iteration 2 (next 4–6 weeks with a small team)
**Goal: make it usable by a pilot group of real requesters.**
- Web chat UI (Slack app or lightweight internal portal) — this is a Level-1
  helpdesk, so it needs to live where people already ask questions.
- Conversation memory (multi-turn context — "what about for Canada?").
- Hybrid retrieval: add a dense/embedding layer alongside BM25 for
  paraphrase-heavy questions ("what's the deal with buying software" vs.
  policy language "SaaS, cloud, data access, hosting"), with BM25 kept as a
  precision anchor for exact terms (codes, thresholds, supplier names).
  Rationale for not doing this in iteration 1: BM25 already gets the two
  sample questions and 100% of the golden set right at effectively zero
  latency/cost/infra; dense retrieval adds real infrastructure (embedding
  model or API, vector DB, re-indexing pipeline) that isn't justified until
  real user queries show paraphrase-driven misses BM25 can't catch.
- LLM-based intent router as a fallback when rule-based classification is
  low-confidence, instead of replacing the rule-based router outright (cheaper,
  faster, more auditable for the 80% of questions that fit known shapes).
- Document governance workflow: a formal way for content owners to tag/retire
  KB documents (the iteration-1 "authority tier" boost was inferred manually;
  this should become metadata set at upload time, not inferred by an engineer).
- Expand structured-query coverage: contract/LPA data, sourcing event status,
  approval workflow state (would require live Ariba API/export access this
  take-home didn't have).
- Guardrails: PII/sensitive-data redaction check on any generated SQL result
  before it's shown to a requester who may not have data-access rights to it.

### Iteration 3 (production rollout, 2–3 months)
- Role-aware answers (a requester and a category manager may need different
  detail/authority for the same question; enforce via SSO-based entitlements).
- Write-back / agentic actions with human-in-the-loop approval (e.g., draft a
  supplier-addition request in Ariba for a human to submit, not auto-submit).
- Proactive nudges (e.g., flag a PO about to be issued where policy indicates
  a contract is required) via integration with Ariba workflow events, not just
  reactive chat.
- Full LLM-judge based evaluation (faithfulness, helpfulness) running
  continuously against production traffic samples, with a held-out adversarial
  eval set (see Metrics doc — the 20-question set here is a development set,
  not a true held-out benchmark).
- Multi-language support if the requester population needs it.
- Feedback loop: thumbs up/down on answers feeding a review queue for content
  owners to fix bad retrievals/answers.

## Success metrics (product-level, not just model-level)
- % of Level-1 tickets deflected from the human procurement team.
- Median time-to-answer vs. today's ticket SLA.
- Requester satisfaction (CSAT) on assistant answers.
- % of answers with a verifiable citation (should be ~100% for policy answers;
  anything else is a hallucination risk).
- Escalation precision: does the assistant correctly recognize when a question
  is genuinely outside its authority (e.g., "approve this $2M contract") and
  hand off rather than guess?
