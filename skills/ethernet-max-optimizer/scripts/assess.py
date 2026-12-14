#!/usr/bin/env python3
"""Score a saved Ethernet MAX session against separate response and goodput budgets."""
import argparse
import json
from pathlib import Path
import sys

PATHS = ("gateway", "cloudflare", "google")
DIRECTIONS = ("download", "upload")


def valid(value):
    return type(value) in (int, float) and 0 < value < 1e9


def evaluate(data, minimums, load_budget=10):
    if data.get("schema") != "ethernet-max/1" or not data.get("windows"):
        return {"status": "missing_reference"}
    windows = data["windows"]
    if (data.get("status") not in ("complete", "partial") or
            not all(w.get("stable_at_boundaries") for w in windows)):
        return {"status": "invalid_session"}
    flags = sorted(set(f for w in windows for f in w.get("flags", [])))
    coverage = all(all(path in w["paths"] and w["paths"][path]["status"] == "complete"
                       and w["paths"][path]["timed_replies"] >= 20 for path in PATHS)
                   and w["counters"]["status"] == "ok" for w in windows)
    if data["link"].get("duplex") == "half":
        flags.append("half_duplex")
    assessment = {"status": "review", "baseline_flags": flags,
                  "baseline": "inconclusive" if not coverage else "review" if flags else "within_budgets",
                  "load_p95_increase_budget_ms": load_budget}
    load = data.get("load", {})
    for name in DIRECTIONS:
        leg = load.get(name, {})
        goal = minimums.get(name)
        result = assessment[name] = {"capacity": "unmeasured", "response": "unmeasured"}
        if goal:
            result["minimum_mbps"] = goal
        if (leg.get("status") != "complete" or not leg.get("interface_verified") or
                load.get("reason") in ("path_changed", "preflight_failed")):
            continue
        if valid(leg.get("mbps")):
            result["mbps"] = leg["mbps"]
            result["capacity"] = ("measured_without_target" if not goal else
                                  "meets_minimum" if leg["mbps"] >= goal else "below_minimum")
        observed = leg.get("observed", {})
        counters = observed.get("counters", {})
        reasons = [k for k in ("rx_errors", "tx_errors", "drops", "collisions") if counters.get(k)]
        complete = coverage and counters.get("status") == "ok"
        for path in PATHS:
            probe = observed.get("paths", {}).get(path, {})
            if probe.get("status") != "complete" or "p95_increase_ms" not in probe:
                complete = False
                continue
            if probe["loss_pct"]:
                reasons.append(path + "_missing_echo")
            if probe["p95_increase_ms"] > load_budget:
                reasons.append(path + "_excess_p95")
        result.update(response="review" if reasons else "within_budgets" if complete else "inconclusive",
                      complete_coverage=complete, flags=reasons)
    if (assessment["baseline"] == "within_budgets" and
            all(assessment[d]["capacity"] == "meets_minimum"
                and assessment[d]["response"] == "within_budgets" for d in DIRECTIONS)):
        assessment["status"] = "meets_measured_budgets"
    return assessment


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("session", type=Path)
    parser.add_argument("--min-download", type=float, help="minimum measured download Mbps")
    parser.add_argument("--min-upload", type=float, help="minimum measured upload Mbps")
    parser.add_argument("--load-budget", type=float, default=10, help="max increase in p95 RTT, ms")
    args = parser.parse_args()
    limits = {"download": args.min_download, "upload": args.min_upload}
    if not valid(args.load_budget) or any(v is not None and not valid(v) for v in limits.values()):
        parser.error("expected positive finite budgets below 1e9")
    try:
        result = evaluate(json.loads(args.session.read_text(encoding="utf-8")), limits, args.load_budget)
    except (OSError, TypeError, ValueError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        result = {"status": "invalid_session"}
    print(json.dumps(result, indent=2, allow_nan=False))
    return 2 if result["status"] in ("invalid_session", "missing_reference") else 0


if __name__ == "__main__":
    sys.exit(main())
