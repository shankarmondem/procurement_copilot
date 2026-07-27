# Procurement Level-1 Helpdesk Assistant — Take-Home Case Study

An interactive assistant that answers procurement questions by routing them to
the right tool: policy/process document Q&A (BM25 retrieval + LLM synthesis
with citations), structured spend/invoice analytics (NL→SQL over DuckDB), or
UNSPSC commodity code lookup — including hybrid questions that need both.

Read in this order:
1. **`PRODUCT_PLAN.md`** — the problem, users, and iteration roadmap (1/2/3).
2. **`DESIGN.md`** — architecture and the reasoning behind every major
   build-vs-alternative decision, including a real bug found and fixed.
3. **`METRICS.md`** — evaluation methodology, results, an honest before/after
   iteration log, and explicit limitations of this evaluation.

## Quick start

```bash
pip install -r requirements.txt

# 1. Parse the KnowledgeBase docs into chunks
python3 ingest/parse_documents.py

# 2. Build the BM25 retrieval index
python3 retrieval/bm25_index.py

# 3. (Optional) use a live LLM instead of the offline fallback:
export ANTHROPIC_API_KEY=sk-...     # or OPENAI_API_KEY=sk-...

# 4. Chat
python3 app/cli_chat.py

# 5. Run the evaluation suite
python3 eval/run_eval.py
```

Without an API key exported, the app runs in a fully-functional **offline
mode** — clearly labeled in every answer — using template-matched SQL and
extractive (non-generative, non-hallucinating) document answers. This is what
produced the numbers in `METRICS.md`, since no key was available in the build
environment. The architecture is identical with a real key; only the
generation step changes.

## Project layout
```
ingest/       document parsing (PDF/DOCX/PPTX -> chunked corpus)
retrieval/    BM25 index with document-authority tiering
structured/   DuckDB engine over PO / invoice / UNSPSC data
llm/          pluggable LLM client (Anthropic / OpenAI / offline fallback)
router/       intent classifier + orchestrator tying every tool together
app/          CLI chat interface
eval/         20-question golden set + automatic scoring harness
data/         generated corpus + BM25 index artifacts (not source data)
```

## Data note
The California PO dataset's row count differs from the provided data
dictionary due to embedded newlines inside quoted CSV fields — details and the
corrected count are in `METRICS.md`.
