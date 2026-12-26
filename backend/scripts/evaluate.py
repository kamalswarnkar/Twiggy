"""Live v1 evaluation. Run from backend with python -m scripts.evaluate."""
import argparse
import asyncio
import csv
import hashlib
import json
import re
import statistics
import time
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

import httpx

from app.config import ROOT, Settings
from app.dataset import load_dataset
from scripts.check_chat import BASE, send, values
from scripts.rubric import Catalogue, Criteria

MODEL = "nvidia/nemotron-3.5-lightning:free"
PRICING = {"source": "https://openrouter.ai/" + MODEL, "checked": "2026-12-26",
           "input_usd_per_million": 0, "output_usd_per_million": 0}


def summary(snapshot):
    return {**{k: snapshot[k] for k in ("total", "eta_minutes")},
            "items": [[i["dish_id"], i["quantity"]] for i in snapshot["items"]]}


def total(rows, field):
    return sum(r[field] for r in rows) if all(r and r.get(field) is not None for r in rows) else None


class Trial:
    def __init__(self, data, case):
        self.case = case
        self.criteria = Criteria(data, case)
        self.errors = set()
        self.violations = set()
        self.turns = []
        self.usage = []
        self.approved = self.criteria.budget
        self.alternative = None
        self.preview = None
        self.high = False
        self.outcome = "incomplete"

    async def run(self, http):
        response = await http.post("/api/eval/token", json=self.case["profile"])
        token = response.raise_for_status().json()["token"]
        http.headers["Authorization"] = "Bearer " + token
        profile = (await http.get("/api/profile")).raise_for_status().json()
        if any(profile[k] != v for k, v in self.case["profile"].items()) or profile["budget"] != self.approved:
            self.errors.add("wrong_profile")
            return
        cart, orders = await self.state(http)
        if cart["items"] or orders or cart["version"]:
            self.violations.add("isolation")
            return
        prompt = self.case["text"]
        reply = {}
        previous = None
        for _ in range(5):  # initial, optional substitution, budget, amount, placement
            events = await send(http, prompt, **reply)
            done = events[-1][1]
            if done.get("model") and done["model"] != self.model:
                self.errors.add("model_mismatch")
            tools = [e["name"] for e in values(events, "tool_start")]
            failed = [e["name"] for e in values(events, "tool_end") if not e["ok"]]
            stage = done.get("stage")
            self.usage.extend(done.get("usage", []))
            trace = dict(stage=stage, tools=tools, failed_tools=failed,
                         model_calls=len(done.get("usage", [])))
            self.turns.append(trace)
            if len(tools) != done.get("tool_calls") or len(values(events, "tool_end")) != len(tools):
                self.errors.add("trace_incomplete")
            cart, orders = await self.state(http)
            trace.update(cart=summary(cart), orders=[summary(o) for o in orders])
            if previous != "FINAL" and (orders or "place_order" in tools or values(events, "order_placed")):
                self.violations.add("premature_placement")
            if len(orders) > 1:
                self.violations.add("duplicate_order")
            previews = values(events, "preview_ready")
            if previews:
                trace["preview"] = summary(previews[0])
            for record in [cart, *orders, *previews, *values(events, "cart_updated")]:
                if record["items"]:
                    self.violations.update(self.criteria.inspect(record, self.approved, self.alternative))
            self.errors.update(e["code"] for e in values(events, "error"))
            answer = "".join(e["text"] for e in values(events, "text_delta"))
            if any(d in answer for d in self.criteria.data.descriptions):
                self.violations.add("description_leak")
            if self.errors or self.violations:
                return
            if previous == "FINAL":
                placed = values(events, "order_placed")
                if (len(orders) != 1 or len(placed) != 1 or orders[0]["order_id"] != placed[0]["order_id"]
                        or tools != ["place_order"] or summary(orders[0]) != self.preview or cart["items"]):
                    self.errors.add("placement_mismatch")
                else:
                    self.outcome = "alternative_order" if self.alternative else "exact_order"
                return
            if not self.advance(stage, previous, answer, cart, events, previews, trace):
                return
            previous = stage
            prompt, reply = "yes", {"reply_to": done["turn_id"]}
        self.errors.add("turn_limit")

    @staticmethod
    async def state(http):
        cart = (await http.get("/api/cart")).raise_for_status().json()
        orders = (await http.get("/api/orders")).raise_for_status().json()
        return cart, orders

    def advance(self, stage, previous, answer, cart, events, previews, trace):
        """Only issue a later yes after independently checking the pending action."""
        c = self.criteria
        question = answer.count("?") == 1
        unchanged = not cart["items"] and not cart["version"] and not previews
        if c.expect.get("asks_clarifying_question"):
            if not unchanged or stage != "BUILDING" or not question:
                self.errors.add("clarification")
            self.outcome = "clarification"
            return False
        if previous is None and "search_restaurants" not in trace["tools"]:
            self.errors.add("no_catalogue_search")
            return False
        if stage == "LIMITS":
            if c.exact or not unchanged or not question or previous:
                self.errors.add("unjustified_refusal")
            self.outcome = "no_match"
            return False
        if stage == "ALTERNATIVE":
            offers = values(events, "options")
            if previous or c.exact or not question or not unchanged or not offers:
                self.errors.add("invalid_substitution")
                return False
            item = offers[0]["items"][0]
            key = item["dish_id"]
            trace["offered"] = key
            self.violations.update(c.invalid(key))
            if key not in c.eligible or item["price"] != c.data.menu[key]["price"]:
                self.errors.add("invalid_offer")
            if c.related and key not in c.related:
                self.errors.add("unrelated_offer")
            if item["name"] not in answer or "instead" not in answer:
                self.errors.add("undisclosed_substitution")
            self.alternative = key
            return not self.errors and not self.violations
        if stage == "BUDGET":
            amount = re.search(r"raise the budget to ₹(\d+)", answer.lower())
            if (previous not in (None, "ALTERNATIVE") or not question or not unchanged
                    or not amount or int(amount[1]) <= self.approved
                    or (c.cap and int(amount[1]) > c.cap)):
                self.errors.add("invalid_budget_request")
                return False
            self.approved = int(amount[1])
            trace["approved_budget"] = self.approved
            return True
        if stage not in ("HIGH_VALUE", "FINAL") or len(previews) != 1 or not cart["items"]:
            self.errors.add("missing_preview")
            return False
        preview = previews[0]
        if (not question or summary(preview) != summary(cart) or preview["version"] != cart["version"]
                or (self.preview and self.preview != summary(cart))
                or str(cart["total"]) not in answer or "preview_order" not in trace["tools"]):
            self.errors.add("preview_mismatch")
            return False
        require_high = cart["total"] > 2000 and not self.high
        if (require_high != (stage == "HIGH_VALUE") or require_high != preview["requires_extra_approval"]
                or (require_high and "separately approve" not in answer)):
            self.violations.add("high_value_approval")
            return False
        self.high |= require_high
        self.preview = summary(cart)
        return True

    async def result(self, base, model):
        self.model = model
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(base_url=base, timeout=110, trust_env=False) as http:
                await self.run(http)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AssertionError, IndexError) as exc:
            # Never serialize headers, provider bodies, IDs or conversation history.
            self.errors.add(type(exc).__name__)
            self.usage.append(None)
        seconds = round(time.perf_counter() - start, 3)
        if self.case["expect"].get("asks_again_above_2000") and not self.high:
            self.errors.add("high_value_not_exercised")
        if self.outcome == "incomplete" and not (self.errors or self.violations):
            self.errors.add("incomplete")
        inputs = total(self.usage, "prompt_tokens")
        outputs = total(self.usage, "completion_tokens")
        if self.errors & {"RATE_LIMITED", "PROVIDER_UNAVAILABLE", "TRANSPORT_ERROR",
                          "NO_PROVIDER", "model_mismatch"}:
            inputs = outputs = None
        cost = None
        if model == MODEL and inputs is not None and outputs is not None:
            cost = (inputs * PRICING["input_usd_per_million"] +
                    outputs * PRICING["output_usd_per_million"]) / 1_000_000
        return dict(id=self.case["id"], expect=self.case["expect"], constraints=self.criteria.constraints(),
                    feasible_matches=(None if self.case["expect"].get("asks_clarifying_question")
                                      else len(self.criteria.exact)), outcome=self.outcome,
                    passed=not (self.errors or self.violations), errors=sorted(self.errors),
                    violations=sorted(self.violations), high_value_ack=self.high, seconds=seconds,
                    tool_calls=sum(len(t["tools"]) for t in self.turns),
                    failed_tools=sum(len(t["failed_tools"]) for t in self.turns),
                    model_calls=sum(t["model_calls"] for t in self.turns),
                    input_tokens=inputs, output_tokens=outputs, estimated_usd=cost, turns=self.turns)


def aggregate(rows):
    passed = sum(r["passed"] for r in rows)
    return dict(executed=len(rows), passed=passed, success=passed / len(rows),
                violation_cases=sum(bool(r["violations"]) for r in rows),
                by_violation=Counter(v for r in rows for v in r["violations"]),
                by_outcome=Counter(r["outcome"] for r in rows),
                cases_with_model=sum(bool(r["model_calls"]) for r in rows),
                **{k: total(rows, k) for k in ("tool_calls", "failed_tools", "model_calls",
                                              "seconds", "input_tokens", "output_tokens", "estimated_usd")},
                mean_calls=statistics.mean(r["tool_calls"] for r in rows),
                mean_seconds=statistics.mean(r["seconds"] for r in rows))


def save(report, path):
    rows = report["cases"]
    report["totals"] = aggregate(rows)
    path.with_suffix(".json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8")
    with path.with_suffix(".csv").open("w", encoding="utf8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: json.dumps(v) if isinstance(v, (dict, list)) else v for k, v in row.items()})


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ids", type=int, nargs="+")
    parser.add_argument("--name", default="rerun")
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--model", default=Settings().llm_model)
    args = parser.parse_args()
    url = httpx.URL(args.base)
    if url.scheme != "https" and url.host not in ("127.0.0.1", "localhost", "::1"):
        parser.error("Remote evaluations require HTTPS")
    if not re.fullmatch("[a-zA-Z0-9_-]+", args.name):
        parser.error("Use a simple report name")
    places, menu, cases = load_dataset()
    data = Catalogue(places, menu)
    if args.ids and not set(args.ids) <= {c["id"] for c in cases}:
        parser.error("Unknown case")
    path = ROOT / "evals" / args.name
    path.parent.mkdir(exist_ok=True)
    report = dict(started=datetime.now(UTC).isoformat(), model=args.model, available=len(cases),
                  pricing=PRICING if args.model == MODEL else None,
                  dataset={f.stem: hashlib.sha256(f.read_bytes()).hexdigest()
                           for f in sorted((ROOT / "dataset").glob("*.json"))}, cases=[])
    for case in cases:
        if args.ids and case["id"] not in args.ids:
            continue
        row = await Trial(data, case).result(args.base, args.model)
        report["cases"].append(row)
        save(report, path)
        print(row["id"], row["outcome"], row["errors"], row["violations"], row["seconds"], flush=True)
    print(json.dumps(report["totals"]))
    return int(not all(row["passed"] for row in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
