"""
BM25 retrieval over the parsed KnowledgeBase corpus.

Design choice: BM25 (lexical) instead of dense embeddings for the take-home.
Procurement queries are dominated by exact terms that matter a lot -- UNSPSC
codes, dollar thresholds, "PO", "LPA", "DVBE", supplier names -- where lexical
match is at least as reliable as semantic similarity, cheaper (no embedding
model/API/vector DB to run), fully offline, and trivially explainable to an
auditor ("this doc matched because it contains the words X, Y"). See DESIGN.md
for the iteration-2 plan to add a dense/hybrid layer for paraphrase-heavy
questions once user volume justifies the added infra.
"""
import json
import re
import pickle
from pathlib import Path

from rank_bm25 import BM25Okapi

TOKEN_RE = re.compile(r"[a-z0-9$%]+")

# Small, hand-picked stopword list. Deliberately conservative: procurement text
# uses short function-heavy phrasing ("PO", "if", "over") so we only strip the
# highest-frequency, lowest-information English words rather than importing a
# generic NLP stopword corpus that might remove meaningful short tokens.
STOPWORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "to", "of", "in", "on", "at", "by", "for", "with", "about", "as",
    "i", "you", "we", "they", "it", "this", "that", "these", "those",
    "do", "does", "did", "and", "or", "if", "so", "not", "no",
    "will", "would", "can", "could", "should", "shall", "may", "might",
    "get", "got", "need", "want", "like", "just", "also",
    "my", "your", "our", "their", "his", "her", "its",
    "what", "how", "when", "where", "which", "who",
}


def tokenize(text: str):
    return [t for t in TOKEN_RE.findall(text.lower()) if t not in STOPWORDS]


DOC_TIER_BOOST = {
    "Procurement_Contract_Requirement_Principles.docx": 1.6,
    "Procurement_Guidelines.pptx": 1.6,
    "Pharma_UNSPSC_Thresholds.pdf": 1.5,
    "Ariba_Supplier_Information_Portal_Overview.pdf": 1.2,
    "ariba_network_introduction.pdf": 1.2,
    "Integrating_SAP_Ariba_Contracts_with_Icertis_Contract_Intelligence.pdf": 1.2,
    "ManageSupplierLifecycles.pdf": 1.2,
    "ConAuthEnhanced.pdf": 1.2,
    "AcmConCompliance.pdf": 1.2,
    "ProjectMgmt.pdf": 1.2,
    "Keelvar Autonomous Sourcing Guide - part 1.pdf": 1.2,
    "hud_sample_procurement_policy.pdf": 0.8,
    "idea_int_procurement_policy.pdf": 0.8,
    "iucn_procurement_policy.pdf": 0.8,
    "unfpa_procurement_procedures.pdf": 0.8,
    "power-bi-personas-business-user.pdf": 0.15,
}


class BM25Index:
    def __init__(self):
        self.chunks = []
        self.bm25 = None

    def build(self, corpus_path: str):
        self.chunks = []
        with open(corpus_path) as f:
            for line in f:
                self.chunks.append(json.loads(line))
        tokenized = [tokenize(c["text"]) for c in self.chunks]
        self.bm25 = BM25Okapi(tokenized)
        return self

    def save(self, path: str):
        with open(path, "wb") as f:
            pickle.dump({"chunks": self.chunks, "bm25": self.bm25}, f)

    def load(self, path: str):
        with open(path, "rb") as f:
            data = pickle.load(f)
        self.chunks = data["chunks"]
        self.bm25 = data["bm25"]
        return self

    def search(self, query: str, top_k: int = 5):
        raw_scores = self.bm25.get_scores(tokenize(query))
        boosted = [
            raw_scores[i] * DOC_TIER_BOOST.get(self.chunks[i]["source_file"], 1.0)
            for i in range(len(raw_scores))
        ]
        ranked = sorted(range(len(boosted)), key=lambda i: boosted[i], reverse=True)
        results = []
        for i in ranked[:top_k]:
            if boosted[i] <= 0:
                continue
            c = dict(self.chunks[i])
            c["score"] = float(boosted[i])
            c["raw_bm25_score"] = float(raw_scores[i])
            results.append(c)
        return results


if __name__ == "__main__":
    _data_dir = Path(__file__).resolve().parents[1] / "data"
    idx = BM25Index().build(str(_data_dir / "corpus.jsonl"))
    idx.save(str(_data_dir / "bm25_index.pkl"))
    for r in idx.search("do I need a contract or PO to buy laptops", top_k=5):
        print(f"{r['score']:.2f}  {r['source_file']} ({r['location']})  {r['text'][:100]}")
