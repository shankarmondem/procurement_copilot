"""
Orchestrator: classifies each incoming question, routes it to one or more
specialist tools, and synthesizes a single grounded answer with citations.

Routing is rule-based (keyword/regex) rather than an LLM classification call.
For a level-1 helpdesk, the intent surface is narrow and stable (spend
analysis vs. policy lookup vs. UNSPSC code lookup vs. a blend), so a fast,
free, 100%-reproducible classifier is preferable to spending a model call and
introducing classification variance on every single turn. See DESIGN.md for
the plan to move to an LLM router in iteration 2 once query variety grows
past what keyword rules can reliably cover.
"""
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from retrieval.bm25_index import BM25Index
from structured.data_engine import get_connection_with_unspsc, run_sql, SCHEMA_DOC
from llm.llm_client import LLMClient

DATA_KEYWORDS = [
    "spend", "spent", "total price", "total spend", "department",
    "invoice", "paid", "payment", "settle", "late", "disputed", "top ",
    "how much", "how many", "fiscal year", "trend", "average", "sum of",
    "small business", "dvbe", "diversity", "calcard", "most spend",
]
# Explicit UNSPSC *lookup* phrasing only -- a bare mention of "UNSPSC" inside a
# policy or spend-analysis question (e.g. "UNSPSC categories that need a
# contract", "UNSPSC segments by spend") is NOT a lookup request, and treating
# it as one was the root cause of 3 of 4 routing failures in the v1 eval run
# (see eval/eval_report.json). Lookup intent requires either an explicit code,
# or a "what/which code/commodity is X" question shape.
UNSPSC_LOOKUP_PHRASES = [
    "what code", "which code", "unspsc code", "commodity code",
    "classification code", "category code", "look up", "lookup",
    "code for", "code applies", "what is unspsc",
]
POLICY_KEYWORDS = [
    "policy", "contract", "purchase order", " po ", "engage procurement",
    "sourcing event", "supplier onboarding", "add a supplier", "approval",
    "threshold", "guideline", "process", "procedure", "who approves",
    "do i need", "when do i", "how do i", "lifecycle", "stages of",
    "access control", "network used", "integrate", "configure",
]


def classify(question: str):
    q = " " + question.lower() + " "

    has_explicit_code = bool(re.search(r"\b\d{8}\b", q))
    has_lookup_phrase = any(p in q for p in UNSPSC_LOOKUP_PHRASES)
    is_unspsc_lookup = has_explicit_code or has_lookup_phrase

    data_score = sum(1 for k in DATA_KEYWORDS if k in q)
    policy_score = sum(1 for k in POLICY_KEYWORDS if k in q)

    if is_unspsc_lookup:
        return "unspsc_lookup"
    if data_score > 0 and policy_score > 0:
        return "hybrid"
    if data_score > policy_score:
        return "structured_query"
    if policy_score > 0:
        return "policy_qa"
    return "policy_qa"  # default: treat as document Q&A


class Orchestrator:
    def __init__(self, corpus_index_path=str(Path(__file__).resolve().parents[1] / "data" / "bm25_index.pkl")):
        self.bm25 = BM25Index().load(corpus_index_path)
        try:
            self.con = get_connection_with_unspsc()
        except Exception as e:
            # Source CSVs/xlsx for spend/invoice/UNSPSC data aren't present in this
            # environment; degrade to document Q&A only rather than crash on startup.
            self.con = None
            self.structured_data_error = str(e)
        self.llm = LLMClient()

    # ---------- Policy / document Q&A ----------
    def answer_policy(self, question: str, top_k=4):
        hits = self.bm25.search(question, top_k=top_k)
        if not hits:
            return {
                "answer": "I couldn't find anything in the procurement knowledge base for that. "
                          "Could you rephrase, or is this something to route to a category manager?",
                "sources": [],
                "route": "policy_qa",
            }
        context = "\n".join(
            f"[Source {i+1}: {h['source_file']}, {h['location']}]\n{h['text']}"
            for i, h in enumerate(hits)
        )
        system = (
            "You are a Level-1 procurement helpdesk assistant. Answer ONLY using the "
            "provided sources. Cite each fact inline like (Source 1). If the sources do "
            "not fully answer the question, say so explicitly and suggest escalating to "
            "the category manager or procurement business partner. Be concise (<150 words)."
        )
        user = f"Question: {question}\n\n{context}"
        answer = self.llm.generate(system, user)
        return {
            "answer": answer,
            "sources": [{"file": h["source_file"], "location": h["location"], "score": round(h["score"], 2)} for h in hits],
            "route": "policy_qa",
        }

    # ---------- Structured spend / invoice data ----------
    def answer_structured(self, question: str):
        if self.con is None:
            return {
                "answer": "Spend/invoice data isn't available in this environment (the source "
                          "purchase order and invoice files aren't present). This route works "
                          "when the structured dataset is loaded.",
                "sql": None, "rows": [], "route": "structured_query",
            }
        system = (
            "You are a SQL generator for a DuckDB database with this schema:\n"
            f"{SCHEMA_DOC}\n"
            "Return ONLY a single SQL query (no markdown fences, no commentary) that answers "
            "the user's question. Use the purchase_orders, invoices, or unspsc tables. "
            "Always LIMIT result sets to 20 rows unless the question asks for a single aggregate."
        )
        sql = self.llm.generate(system, question).strip()
        sql = re.sub(r"^```sql|```$", "", sql, flags=re.IGNORECASE | re.MULTILINE).strip()
        if sql == "OFFLINE_MODE_NO_TEMPLATE_MATCH" or not sql:
            return {
                "answer": "(offline mode) I don't have a canned query pattern for this question. "
                          "With a live LLM key configured this would be answered by generated SQL "
                          "over the purchase_orders / invoices tables.",
                "sql": None, "rows": [], "route": "structured_query",
            }
        try:
            cols, rows = run_sql(sql, self.con)
        except Exception as e:
            return {"answer": f"Query failed validation/execution: {e}", "sql": sql, "rows": [], "route": "structured_query"}
        preview = rows[:10]
        answer = self._describe_result(question, cols, preview)
        return {"answer": answer, "sql": sql, "columns": cols, "rows": preview, "route": "structured_query"}

    def _describe_result(self, question, cols, rows):
        if not rows:
            return "The query ran successfully but returned no matching rows."
        if len(rows) == 1 and len(cols) <= 2:
            return f"{cols[-1]}: {rows[0][-1]:,.2f}" if isinstance(rows[0][-1], (int, float)) else str(rows[0])
        lines = [", ".join(f"{c}={v}" for c, v in zip(cols, r)) for r in rows[:5]]
        return "Top results:\n" + "\n".join(lines)

    # ---------- UNSPSC lookup ----------
    def answer_unspsc(self, question: str):
        if self.con is None:
            return {
                "answer": "UNSPSC lookup data isn't available in this environment (the source "
                          "UNSPSC master file isn't present). This route works when the "
                          "structured dataset is loaded.",
                "rows": [], "route": "unspsc_lookup",
            }
        code_match = re.search(r"\b(\d{8}|\d{6}|\d{4}|\d{2})\b", question)
        terms = re.findall(r"[a-zA-Z]{4,}", question)
        stop = {
            "unspsc", "code", "codes", "what", "which", "commodity", "category",
            "classification", "covers", "cover", "under", "does", "fall", "falls",
            "used", "have", "this", "that", "with", "from", "into",
        }
        terms = [t for t in terms if t.lower() not in stop]
        if code_match:
            code = code_match.group(1)
            cols, rows = run_sql(f"SELECT code, title, parent_key FROM unspsc WHERE code = '{code}'", self.con)
        elif terms:
            and_clause = " AND ".join([f"title ILIKE '%{t}%'" for t in terms[:4]])
            cols, rows = run_sql(f"SELECT code, title FROM unspsc WHERE {and_clause} LIMIT 10", self.con)
            if not rows:
                or_clause = " OR ".join([f"title ILIKE '%{t}%'" for t in terms[:4]])
                cols, rows = run_sql(f"SELECT code, title FROM unspsc WHERE {or_clause} LIMIT 10", self.con)
        else:
            return {"answer": "Please include a UNSPSC code or a commodity keyword to look up.", "rows": [], "route": "unspsc_lookup"}
        if not rows:
            return {"answer": "No matching UNSPSC entry found.", "rows": [], "route": "unspsc_lookup"}
        lines = [f"{r[0]}: {r[1]}" for r in rows]
        return {"answer": "\n".join(lines), "rows": rows, "columns": cols, "route": "unspsc_lookup"}

    # ---------- Hybrid ----------
    def answer_hybrid(self, question: str):
        policy = self.answer_policy(question, top_k=3)
        data = self.answer_structured(question)
        combined = (
            f"Policy guidance: {policy['answer']}\n\n"
            f"Relevant data: {data['answer']}"
        )
        return {"answer": combined, "policy": policy, "data": data, "route": "hybrid"}

    # ---------- Entry point ----------
    def answer(self, question: str):
        t0 = time.time()
        route = classify(question)
        if route == "unspsc_lookup":
            result = self.answer_unspsc(question)
        elif route == "structured_query":
            result = self.answer_structured(question)
        elif route == "hybrid":
            result = self.answer_hybrid(question)
        else:
            result = self.answer_policy(question)
        result["latency_sec"] = round(time.time() - t0, 3)
        result["question"] = question
        return result


if __name__ == "__main__":
    orch = Orchestrator()
    for q in [
        "I want to buy laptops in USA for USD 70k, do I need a contract or a PO or do I need to engage procurement?",
        "I want to add a supplier to the current sourcing event, how can I do it?",
        "What are the top 5 suppliers by total spend?",
        "What UNSPSC code covers laptop computers?",
        "How many invoices were paid late and what's the average days late?",
    ]:
        r = orch.answer(q)
        print("Q:", q)
        print("ROUTE:", r["route"], "| latency:", r["latency_sec"], "s")
        print("A:", r["answer"][:400])
        print("-" * 80)
