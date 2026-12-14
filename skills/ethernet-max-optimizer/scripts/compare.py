#!/usr/bin/env python3
"""Compare two saved Ethernet MAX readings offline. No commands or network requests."""
import argparse
import json
import math
from pathlib import Path
from statistics import median
import sys


def numeric(v):
    return type(v) in (int, float) and -1e15 < v < 1e15 and math.isfinite(v)


def difference(a, b):
    return {"before": a, "after": b, "delta": round(b - a, 4)}


def summarize(rows):
    data = {}
    for field in ("median_ms", "p95_ms", "p99_ms", "adjacent_delta_p95_ms",
                  "max_ms", "longest_loss_run"):
        values = [r.get(field) for r in rows]
        if all(numeric(x) for x in values):
            op = max if field in ("max_ms", "longest_loss_run") else median
            data[field] = round(op(values), 4)
    sent = sum(r["sent"] for r in rows)
    replies = sum(r["received"] for r in rows)
    data["loss_pct"] = round(100 * (sent-replies) / sent, 4)
    return data


def compare(a, b):
    def blocked(reason):
        return {"status": "not_comparable", "reason": reason}

    for src in (a, b):
        if src.get("schema") != "ethernet-max/1" or src.get("status") not in ("complete", "partial"):
            return blocked("wrong_schema_or_incomplete_session")
        if not src["windows"] or len(src["windows"]) != src["sampling"]["rounds"]:
            return blocked("incomplete_windows")
        if any(w.get("stable_at_boundaries") is not True for w in src["windows"]):
            return blocked("route_instability")
    if a["sampling"] != b["sampling"] or a["public_path"] != b["public_path"]:
        return blocked("different_sampling_or_routes")
    if any(a["link"].get(k) != b["link"].get(k) for k in
           ("default_kind", "is_default", "proxy_known", "proxy_modes")):
        return blocked("different_path_policy")
    result = {"status": "descriptive_only", "paths": {}, "changed_link_fields": [],
              "counters": {}, "load": {}, "cautions": ["confirm_same_host_router_route_and_workload"]}
    for key in ("speed_mbps", "duplex", "mtu"):
        if a["link"].get(key) != b["link"].get(key):
            result["changed_link_fields"].append(key)
    windows = a["windows"] + b["windows"]
    if any("background_traffic" in w.get("flags", []) for w in windows):
        result["cautions"].append("background_traffic")
    if any(w["counters"].get("status") != "ok" for w in windows):
        result["cautions"].append("counter_coverage_incomplete")
    for key in ("rx_errors", "tx_errors", "drops", "collisions"):
        if all(numeric(w["counters"].get(key)) for w in windows):
            result["counters"][key] = difference(*(sum(w["counters"][key] for w in s["windows"])
                                                   for s in (a, b)))
    for name in ("gateway", "cloudflare", "google"):
        rows = [w["paths"].get(name) for w in windows]
        if not any(rows):
            continue
        if not all(r and r["status"] == "complete" and r["sent"] == a["sampling"]["samples"]
                   and 0 < r["received"] <= r["sent"] and r["received"] == r["timed_replies"]
                   for r in rows):
            result["cautions"].append(name + "_insufficient_data")
            continue
        x, y = [summarize([w["paths"][name] for w in s["windows"]]) for s in (a, b)]
        result["paths"][name] = {k: difference(v, y[k]) for k, v in x.items() if k in y}
    if not result["paths"]:
        return blocked("no_matching_measurements")
    x, y = a.get("load", {}), b.get("load", {})
    if x or y:
        if (x.get("status") == y.get("status") == "complete" and
                x.get("max_seconds_per_direction") == y.get("max_seconds_per_direction")):
            for key in ("download", "upload"):
                pair = [v.get(key, {}) for v in (x, y)]
                if all(p.get("interface_verified") and p.get("status") == "complete" for p in pair):
                    result["load"][key] = {
                        k: difference(pair[0][k], pair[1][k]) for k in ("mbps", "rpm", "idle_ms")
                        if all(numeric(p.get(k)) for p in pair)}
        if not result["load"]:
            result["cautions"].append("load_not_comparable")
        else:
            result["cautions"].append("apple_endpoint_may_vary")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    try:
        result = compare(*(json.loads(p.read_text(encoding="utf-8")) for p in (args.before, args.after)))
    except (OSError, TypeError, ValueError, KeyError, IndexError, AttributeError, ArithmeticError, RecursionError):
        result = {"status": "not_comparable", "reason": "invalid_input"}
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "descriptive_only" else 2


if __name__ == "__main__":
    sys.exit(main())
