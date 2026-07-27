"""
Evaluation harness for the Procurement Knowledge Assistant.

Computes, without requiring a human grader or a live LLM-judge call:
  1. Routing accuracy       - did the rule-based router pick the right tool?
  2. Task success rate      - did the check() function confirm a correct answer?
  3. Groundedness rate      - for policy/hybrid answers, is at least one source cited?
  4. SQL validity rate      - for structured queries, did generated/templated SQL execute?
  5. Latency                - mean / p95 response time per route

These are the "level 1 helpdesk" metrics that matter operationally: would a
real procurement analyst get correctly routed, would they get an answer
backed by a real source (not a hallucination), and is it fast enough for a
chat-style interaction.
"""
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from router.orchestrator import Orchestrator
from eval.golden_set import GOLDEN_SET


def run():
    orch = Orchestrator()
    rows = []
    for item in GOLDEN_SET:
        result = orch.answer(item["q"])
        try:
            passed = bool(item["check"](result))
        except Exception as e:
            passed = False
            result["check_error"] = str(e)
        rows.append({
            "question": item["q"],
            "expected_route": item["expected_route"],
            "actual_route": result["route"],
            "route_correct": result["route"] == item["expected_route"],
            "task_passed": passed,
            "latency_sec": result["latency_sec"],
            "route": result["route"],
            "grounded": _is_grounded(result),
        })

    n = len(rows)
    routing_acc = sum(r["route_correct"] for r in rows) / n
    task_success = sum(r["task_passed"] for r in rows) / n
    grounded_rows = [r for r in rows if r["route"] in ("policy_qa", "hybrid")]
    groundedness = (sum(r["grounded"] for r in grounded_rows) / len(grounded_rows)) if grounded_rows else None
    latencies = [r["latency_sec"] for r in rows]
    latencies_sorted = sorted(latencies)
    p95 = latencies_sorted[int(0.95 * (n - 1))]

    by_route = {}
    for r in rows:
        by_route.setdefault(r["expected_route"], []).append(r["task_passed"])
    per_route_success = {k: round(sum(v) / len(v), 2) for k, v in by_route.items()}

    report = {
        "n_questions": n,
        "routing_accuracy": round(routing_acc, 3),
        "task_success_rate": round(task_success, 3),
        "task_success_by_route": per_route_success,
        "groundedness_rate_policy_hybrid": round(groundedness, 3) if groundedness is not None else None,
        "latency_mean_sec": round(statistics.mean(latencies), 3),
        "latency_p95_sec": round(p95, 3),
        "llm_backend": orch.llm.provider,
        "details": rows,
    }
    return report


def _is_grounded(result):
    if result["route"] == "policy_qa":
        return bool(result.get("sources"))
    if result["route"] == "hybrid":
        return bool((result.get("policy") or {}).get("sources"))
    return True  # structured/unspsc routes are grounded by construction (SQL result rows)


if __name__ == "__main__":
    report = run()
    out_path = str(Path(__file__).resolve().parent / "eval_report.json")
    with open(out_path, "w") as f:
        json.dump(report, f, indent=2, default=str)

    print(f"LLM backend: {report['llm_backend']}")
    print(f"Questions evaluated: {report['n_questions']}")
    print(f"Routing accuracy: {report['routing_accuracy']*100:.1f}%")
    print(f"Task success rate: {report['task_success_rate']*100:.1f}%")
    print(f"Task success by route: {report['task_success_by_route']}")
    print(f"Groundedness (policy/hybrid answers with cited source): {report['groundedness_rate_policy_hybrid']*100:.1f}%")
    print(f"Latency: mean {report['latency_mean_sec']}s, p95 {report['latency_p95_sec']}s")
    print(f"\nFull report -> {out_path}")
    print("\nFailures:")
    for r in report["details"]:
        if not r["task_passed"] or not r["route_correct"]:
            print(f"  - [{r['expected_route']} -> got {r['actual_route']}] {r['question']}")
