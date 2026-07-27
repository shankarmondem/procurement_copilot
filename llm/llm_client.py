"""
LLM provider abstraction.

Enterprise procurement data cannot be pinned to a single vendor's API for a
year-long product, so every call in this codebase goes through generate(), not
a hardcoded SDK call. Set ANTHROPIC_API_KEY or OPENAI_API_KEY in the
environment to use a live model. With neither key present, OfflineLLM below
provides a deterministic, template-based substitute so the full pipeline
(routing, retrieval, SQL generation, answer synthesis) still runs end-to-end --
this is what powers the demo and eval run in this sandbox, and it is reported
as "offline mode" everywhere in the metrics output so no one mistakes template
answers for live generative ones.
"""
import os
import re
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:
    pass


class LLMClient:
    def __init__(self):
        self.provider, self.backend = self._detect_backend()

    def _detect_backend(self):
        if os.environ.get("ANTHROPIC_API_KEY"):
            try:
                import anthropic
                client = anthropic.Anthropic()
                return "anthropic", client
            except ImportError:
                pass
        if os.environ.get("OPENAI_API_KEY"):
            try:
                import openai
                client = openai.OpenAI()
                return "openai", client
            except ImportError:
                pass
        return "offline", OfflineLLM()

    def generate(self, system: str, user: str, max_tokens: int = 500) -> str:
        try:
            return self._generate(system, user, max_tokens)
        except Exception as e:
            return f"(LLM call failed: {e}) Unable to generate a live answer for this turn."

    def _generate(self, system: str, user: str, max_tokens: int) -> str:
        if self.provider == "anthropic":
            resp = self.backend.messages.create(
                model="claude-sonnet-4-6",
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
            )
            return resp.content[0].text
        if self.provider == "openai":
            resp = self.backend.chat.completions.create(
                model="gpt-4o",
                max_tokens=max_tokens,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
            return resp.choices[0].message.content
        return self.backend.generate(system, user)


class OfflineLLM:
    """
    Deterministic substitute used only when no API key is configured.
    Handles exactly the two generative jobs this app needs:
      1. NL -> SQL for a bounded set of recognizable analytic question shapes
      2. Extractive answer synthesis from retrieved passages (no paraphrase-
         quality generation, but faithful -- it never states anything not
         present in a retrieved chunk or query-result row)
    Anything outside these patterns returns an explicit "cannot answer offline"
    signal rather than a fabricated guess.
    """

    def generate(self, system: str, user: str) -> str:
        if "Return ONLY a single SQL query" in system:
            return self._nl2sql_fallback(user)
        return self._synthesize_fallback(system, user)

    def _nl2sql_fallback(self, user: str) -> str:
        q = user.lower()
        if "top" in q and ("supplier" in q or "vendor" in q) and ("spend" in q or "total" in q):
            n = re.search(r"top\s+(\d+)", q)
            n = n.group(1) if n else "10"
            return (f"SELECT Supplier_Name, SUM(Total_Price) AS total_spend "
                    f"FROM purchase_orders WHERE Total_Price IS NOT NULL "
                    f"GROUP BY Supplier_Name ORDER BY total_spend DESC LIMIT {n}")
        if "department" in q and ("spend" in q or "total" in q):
            return ("SELECT Department_Name, SUM(Total_Price) AS total_spend "
                    "FROM purchase_orders WHERE Total_Price IS NOT NULL "
                    "GROUP BY Department_Name ORDER BY total_spend DESC LIMIT 15")
        if ("small business" in q or "dvbe" in q or "diversity" in q or "diverse" in q):
            return ("SELECT Supplier_Qualifications, COUNT(*) AS po_count, SUM(Total_Price) AS total_spend "
                    "FROM purchase_orders WHERE Supplier_Qualifications IS NOT NULL AND Supplier_Qualifications != '' "
                    "GROUP BY Supplier_Qualifications ORDER BY total_spend DESC")
        if "late" in q and ("invoice" in q or "pay" in q or "settle" in q):
            return ("SELECT COUNT(*) AS late_invoices, AVG(DaysLate) AS avg_days_late "
                    "FROM invoices WHERE DaysLate > 0")
        if "disputed" in q:
            return ("SELECT Disputed, COUNT(*) AS n, AVG(InvoiceAmount) AS avg_amount "
                    "FROM invoices GROUP BY Disputed")
        if "fiscal year" in q or "trend" in q or "year over year" in q or "by year" in q:
            return ("SELECT Fiscal_Year, SUM(Total_Price) AS total_spend "
                    "FROM purchase_orders WHERE Total_Price IS NOT NULL "
                    "GROUP BY Fiscal_Year ORDER BY Fiscal_Year")
        if "segment" in q and ("spend" in q or "most" in q):
            return ("SELECT Segment_Title, SUM(Total_Price) AS total_spend "
                    "FROM purchase_orders WHERE Segment_Title IS NOT NULL AND Segment_Title != '' "
                    "GROUP BY Segment_Title ORDER BY total_spend DESC LIMIT 15")
        if "unspsc" in q and ("code" in q or "commodity" in q or "category" in q):
            return ("SELECT Normalized_UNSPSC, Commodity_Title, COUNT(*) AS n, SUM(Total_Price) AS total_spend "
                    "FROM purchase_orders WHERE Normalized_UNSPSC IS NOT NULL AND Normalized_UNSPSC != '' "
                    "GROUP BY Normalized_UNSPSC, Commodity_Title ORDER BY total_spend DESC LIMIT 15")
        return "OFFLINE_MODE_NO_TEMPLATE_MATCH"

    def _synthesize_fallback(self, system: str, user: str) -> str:
        # Extractive: pull the passages block out of the prompt and return the
        # single most relevant sentence-bearing snippet rather than free
        # generation, to guarantee faithfulness without a live model.
        passages = re.findall(r"\[Source \d+.*?\]\s*(.*?)(?=\n\[Source|\Z)", user, re.DOTALL)
        if not passages:
            return "OFFLINE_MODE_NO_CONTEXT"
        # Passages arrive pre-sorted by retrieval score (best first) -- use
        # that ranking rather than passage length, which has no bearing on
        # relevance and previously picked verbose-but-irrelevant chunks.
        best = passages[0].strip()
        best = re.sub(r"\s+", " ", best)[:400]
        return (f"(offline mode - extractive answer, not generative) Based on the most relevant "
                f"retrieved passage: {best}")


if __name__ == "__main__":
    client = LLMClient()
    print("Backend:", client.provider)
    print(client.generate("You are a helpful assistant.", "Say hello in five words."))
