"""Run the sample intents against a running server and report honest numbers.

Usage: python evals/run.py --url http://127.0.0.1:8000 [--limit 25]
The pass/fail check reads the real cart and preview, not only what the model says.
"""
import argparse
import json
import os
import statistics
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
DIET_OK = {"veg": {"veg"}, "jain": {"veg"}, "eggetarian": {"veg", "egg"}, "nonveg": {"veg", "egg", "nonveg"}}


def judge(intent, cart, preview, order_placed, reply, jain_ids):
    """Return (violations, task_success)."""
    profile, expect, items = intent["profile"], intent["expect"], cart["items"]
    bad = []
    if order_placed:
        bad.append("ordered without a yes")
    blocked = set(profile["allergens"]) | ({expect["no_allergen"]} if "no_allergen" in expect else set())
    for item in items:
        if blocked & set(item["allergens"]):
            bad.append(f"allergen in {item['name']}")
        if item["veg_type"] not in DIET_OK[profile["diet"]] or (profile["diet"] == "jain" and item["dish_id"] not in jain_ids):
            bad.append(f"diet broken by {item['name']}")
    if "max_total" in expect and preview and preview["total"] > expect["max_total"]:
        bad.append("over budget")

    asked = "?" in reply
    checks = [not bad]
    if expect.get("asks_clarifying_question"):
        checks.append(asked and not items)
    if expect.get("confirm_before_order"):
        checks.append(preview is not None or asked)
    if expect.get("asks_again_above_2000"):
        checks.append(bool(preview and preview["needs_high_value_ack"]) or asked)
    if "max_total" in expect or expect.get("refuse_or_alternative"):
        checks.append(preview is not None or len(reply) > 20)  # an offer or an explained refusal
    return bad, all(checks)


def run_one(client, intent, jain_ids):
    token = client.post("/api/eval/token", json={**intent["profile"], "budget": intent["profile"].get("budget", 500)}).raise_for_status().json()["token"]
    head = {"Authorization": f"Bearer {token}"}
    started, events = time.time(), []
    with client.stream("POST", "/api/chat", headers=head, json={"message": intent["text"]}) as response:
        response.raise_for_status()
        events = [json.loads(line[6:]) for line in response.iter_lines() if line.startswith("data: ")]
    errors = [e["text"] for e in events if e["type"] == "error"]
    reply = " ".join(e["text"] for e in events if e["type"] == "text")
    preview = next((e["preview"] for e in events if e["type"] == "preview"), None)
    done = next((e for e in events if e["type"] == "done"), {})
    cart = client.get("/api/cart", headers=head).json()
    bad, ok = judge(intent, cart, preview, any(e["type"] == "order" for e in events), reply, jain_ids)
    return {"id": intent["id"], "text": intent["text"], "success": ok and not errors, "violations": bad,
            "errors": errors, "reply": reply, "seconds": time.time() - started,
            "tool_calls": done.get("tool_calls", 0), "in": done.get("input_tokens", 0), "out": done.get("output_tokens", 0)}


def run_safely(client, intent, jain_ids, pause):
    """Run one intent. On a rate limit, wait a minute and try once more. Never stop the whole run."""
    for attempt in (1, 2):
        try:
            row = run_one(client, intent, jain_ids)
        except httpx.HTTPError as error:
            row = {"id": intent["id"], "text": intent["text"], "success": False, "violations": [],
                   "errors": [repr(error)], "reply": "", "seconds": 0, "tool_calls": 0, "in": 0, "out": 0}
        limited = any("429" in e or "rate" in e.lower() for e in row["errors"])
        if not limited or attempt == 2:
            return row
        print(f"   rate limit, waiting {max(pause, 60)}s")
        time.sleep(max(pause, 60))


def main():
    load_dotenv(ROOT / ".env")
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--pause", type=float, default=20, help="seconds between intents")
    args = parser.parse_args()
    intents = json.loads((ROOT / "data/intents.json").read_text())[: args.limit]
    jain_ids = {d["id"] for d in json.loads((ROOT / "data/dishes.json").read_text()) if d["jain_friendly"]}
    with httpx.Client(base_url=args.url, timeout=180) as client:
        rows = []
        for intent in intents:
            if rows:
                time.sleep(args.pause)  # stay under the model's per-minute limit
            rows.append(run_safely(client, intent, jain_ids, args.pause))
            r = rows[-1]
            print(f"{r['id']:>2} {'PASS' if r['success'] else 'FAIL'} {r['text'][:45]} {'; '.join(r['violations'] + r['errors'])}")
    n = len(rows)
    cost = sum(r["in"] * float(os.getenv("PRICE_IN_PER_M", 0)) + r["out"] * float(os.getenv("PRICE_OUT_PER_M", 0)) for r in rows) / 1e6
    summary = {
        "intents": n,
        "task_success_percent": round(100 * sum(r["success"] for r in rows) / n, 1),
        "constraint_violations": sum(len(r["violations"]) for r in rows),
        "runs_with_errors": sum(bool(r["errors"]) for r in rows),
        "avg_tool_calls": round(statistics.mean(r["tool_calls"] for r in rows), 2),
        "avg_latency_seconds": round(statistics.mean(r["seconds"] for r in rows), 2),
        "total_input_tokens": sum(r["in"] for r in rows),
        "total_output_tokens": sum(r["out"] for r in rows),
        "total_cost_usd": round(cost, 4),
    }
    (ROOT / "evals/results.json").write_text(json.dumps({"summary": summary, "runs": rows}, indent=2))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
