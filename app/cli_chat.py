"""
Interactive command-line chat interface for the Procurement Knowledge Assistant.
Run: python3 app/cli_chat.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from router.orchestrator import Orchestrator

BANNER = """
================================================================
 Procurement Level-1 Helpdesk Assistant  (case-study prototype)
 Ask about procurement policy, SAP Ariba processes, UNSPSC
 codes, or spend/invoice data. Type 'exit' to quit.
================================================================
"""


def main():
    print(BANNER)
    backend_note = ""
    orch = Orchestrator()
    if orch.llm.provider == "offline":
        backend_note = (
            "[No ANTHROPIC_API_KEY / OPENAI_API_KEY found -> running in OFFLINE mode: "
            "SQL generation uses a small set of recognized query templates, and document "
            "answers are extractive rather than fully generative. Set an API key env var "
            "for live generation.]\n"
        )
    print(backend_note)

    while True:
        try:
            q = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye.")
            break
        if not q:
            continue
        if q.lower() in ("exit", "quit"):
            print("Goodbye.")
            break

        result = orch.answer(q)
        print(f"\n[route: {result['route']} | {result['latency_sec']}s]")
        print("Assistant:", result["answer"])
        if result.get("sources"):
            print("Sources:")
            for s in result["sources"]:
                print(f"  - {s['file']} ({s['location']})")
        if result.get("sql"):
            print("SQL used:", result["sql"])
        print()


if __name__ == "__main__":
    main()
