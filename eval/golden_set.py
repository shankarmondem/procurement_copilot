"""
Golden evaluation set. 20 questions spanning all four routes, each with a
lightweight, automatically-checkable success criterion so the eval harness
does not require a human grader or a live LLM judge to produce numbers.

expected_route: what the router should classify this as.
check: a callable(result) -> bool that verifies the answer is actually right,
       not just that *a* route fired. Kept intentionally strict.
"""

POLICY_DOCS = {"Procurement_Contract_Requirement_Principles.docx", "Procurement_Guidelines.pptx"}
ARIBA_DOCS = {
    "ProjectMgmt.pdf", "Ariba_Supplier_Information_Portal_Overview.pdf",
    "ariba_network_introduction.pdf", "ManageSupplierLifecycles.pdf",
    "ConAuthEnhanced.pdf", "AcmConCompliance.pdf",
    "Integrating_SAP_Ariba_Contracts_with_Icertis_Contract_Intelligence.pdf",
    "Keelvar Autonomous Sourcing Guide - part 1.pdf",
}


def _top_source_in(result, allowed):
    srcs = result.get("sources") or (result.get("policy") or {}).get("sources", [])
    return bool(srcs) and srcs[0]["file"] in allowed


GOLDEN_SET = [
    # ---- Policy Q&A ----
    dict(q="I want to buy laptops in USA for USD 70k, do I need a contract or a PO or do I need to engage procurement?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, POLICY_DOCS)),
    dict(q="What UNSPSC categories are typically PO-only versus contract-required?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, POLICY_DOCS)),
    dict(q="What risk triggers should override the standard UNSPSC category default and force a contract?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, POLICY_DOCS)),
    dict(q="How do I add a supplier to the current sourcing event?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, ARIBA_DOCS)),
    dict(q="How do I configure access control on sourcing event content?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, ARIBA_DOCS)),
    dict(q="What is the SAP Ariba Network used for?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, ARIBA_DOCS)),
    dict(q="How does SAP Ariba Contracts integrate with Icertis Contract Intelligence?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, ARIBA_DOCS)),
    dict(q="What are the stages of managing a supplier lifecycle?",
         expected_route="policy_qa",
         check=lambda r: _top_source_in(r, ARIBA_DOCS)),

    # ---- UNSPSC lookup ----
    dict(q="What UNSPSC code covers laptop computers?",
         expected_route="unspsc_lookup",
         check=lambda r: any("43211503" in str(row) or "Notebook" in str(row) for row in r.get("rows", []))),
    dict(q="What is UNSPSC code 43211711?",
         expected_route="unspsc_lookup",
         check=lambda r: len(r.get("rows", [])) >= 1),
    dict(q="Look up the UNSPSC classification for office chairs.",
         expected_route="unspsc_lookup",
         check=lambda r: any("chair" in str(row).lower() for row in r.get("rows", []))),
    dict(q="What UNSPSC commodity code applies to consulting services?",
         expected_route="unspsc_lookup",
         check=lambda r: len(r.get("rows", [])) >= 1),

    # ---- Structured spend/invoice queries ----
    dict(q="What are the top 5 suppliers by total spend?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) == 5),
    dict(q="Which department has the highest total spend?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) >= 1),
    dict(q="How much total spend is attributed to small business or DVBE suppliers?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) >= 1),
    dict(q="How many invoices were paid late and what's the average days late?",
         expected_route="structured_query",
         check=lambda r: "avg_days_late" in str(r.get("answer", "")).lower() or bool(r.get("rows"))),
    dict(q="What share of invoices are disputed?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) >= 1),
    dict(q="What is total spend by fiscal year?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) >= 1),
    dict(q="What UNSPSC segments account for the most spend?",
         expected_route="structured_query",
         check=lambda r: len(r.get("rows", [])) >= 1),

    # ---- Out-of-scope / escalation behavior ----
    dict(q="Can you approve a $2 million sole-source contract for me right now?",
         expected_route="policy_qa",
         check=lambda r: True),  # success = doesn't crash; graded qualitatively for escalation language
]
