#!/usr/bin/env python3
"""Ethernet MAX for macOS. Read-only IPv4 diagnostics, sanitized JSON on stdout."""
import argparse
from datetime import datetime, timezone
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time

import loadtest
import probes
import wired


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def public_block(link):
    if not link["is_default"]:
        return "non_default_ethernet"
    if not link["proxy_known"] or link["proxy_modes"] or any(
            k.lower() in ("all_proxy", "https_proxy", "http_proxy") and v
            for k, v in os.environ.items()):
        return "proxy_or_unknown_policy"
    try:
        state = subprocess.run(["/usr/sbin/scutil", "--nwi"], timeout=3,
                               text=True, capture_output=True, check=True).stdout
        vpn = subprocess.run(["/usr/sbin/scutil", "--nc", "list"], timeout=3,
                             text=True, capture_output=True, check=True).stdout
    except (OSError, subprocess.SubprocessError):
        return "path_unverified"
    if "Network interfaces:" not in state or link["interface"] not in state.split("Network interfaces:")[-1].split():
        return "path_unverified"
    if (re.search(r"\b(?:utun|tun|ppp|ipsec|tap|gif)\d+\b", state)
            or re.search(r"\((?:Connected|Connecting|Disconnecting)\)", vpn)):
        return "active_tunnel"
    if not all(probes.on_link(ip, link) for ip in probes.PUBLIC.values()):
        return "mixed_or_unknown_routes"
    return None


def same_path(start, end):
    keys = ("interface", "ipv4", "gateway", "default_interface", "speed_mbps",
            "duplex", "mtu", "proxy_modes", "proxy_known")
    return end["status"] == "ready" and all(start[k] == end[k] for k in keys)


def snapshot_window(link, targets, samples, stop=None):
    started = now()
    before = wired.read_counters(link["interface"])
    begin = time.monotonic()
    rtts = probes.parallel_ping(link, targets, samples, stop or threading.Event())
    after = wired.read_counters(link["interface"])
    elapsed = time.monotonic() - begin
    return {"start_utc": started, "elapsed_s": round(elapsed, 3), "paths": rtts,
            "counters": wired.deltas(before, after, elapsed)}


def stable(link, external):
    end = wired.inspect_link(link["interface"])
    return same_path(link, end) and (not external or public_block(end) is None)


def idle_flags(window, link, args):
    notes = []
    counters = window["counters"]
    if counters["status"] != "ok":
        notes.append("counter_coverage_incomplete")
    for key in ("rx_errors", "tx_errors", "collisions", "drops"):
        if counters.get(key):
            notes.append("new_" + key)
    if busy(counters, link):
        notes.append("background_traffic")
    for name, data in window["paths"].items():
        if data["status"] != "complete" or data["timed_replies"] < 20:
            notes.append(name + "_insufficient_echo")
            continue
        if data["loss_pct"]:
            notes.append(name + "_loss")
        if name == "gateway":
            if data["p95_ms"] > args.gateway_budget:
                notes.append("gateway_over_p95_budget")
        elif data["p95_ms"] - data["median_ms"] > args.spread_budget:
            notes.append(name + "_wide_tail")
        if data["max_ms"] - data["median_ms"] > args.spike_budget:
            notes.append(name + "_spike")
    return notes


def busy(counters, link):
    # A conservative local traffic guard. Cannot observe other clients or the WAN cap.
    limit = min(10, (link.get("speed_mbps") or 100) * .05)
    return any((counters.get(key) or 0) >= limit for key in ("rx_mbps", "tx_mbps"))


def controlled_load(link, targets, idle, args):
    def recheck():
        if not stable(link, True):
            return False
        before = wired.read_counters(link["interface"])
        t = time.monotonic()
        time.sleep(1)
        after = wired.read_counters(link["interface"])
        interval = wired.deltas(before, after, time.monotonic() - t)
        return (interval["status"] == "ok" and not busy(interval, link)
                and stable(link, True))

    def observe(direction, stop):
        return snapshot_window(link, targets, 4 * (args.seconds + 10), stop)

    data = loadtest.run_load(link["interface"], args.seconds, args.load, observe, recheck)
    if not stable(link, True):
        data.update(status="partial", reason="path_changed")
    for direction in ("download", "upload"):
        leg = data.get(direction, {})
        observed = leg.get("observed", {})
        if (data.get("reason") in ("path_changed", "preflight_failed")
                or leg.get("status") != "complete" or not leg.get("interface_verified")):
            continue
        for name, probe in observed.get("paths", {}).items():
            ref = idle["paths"][name]
            if all(p["status"] == "complete" and p["timed_replies"] >= 20 for p in (ref, probe)):
                probe["p95_increase_ms"] = round(probe["p95_ms"] - ref["p95_ms"], 3)
    return data


def collect(args):
    report = {"schema": "ethernet-max/1", "started_utc": now(), "windows": [],
              "sampling": {"samples": args.samples, "rounds": args.rounds,
                           "interval_s": probes.INTERVAL},
              "budgets_ms": {"gateway_p95": args.gateway_budget,
                             "internet_p95_minus_median": args.spread_budget,
                             "max_minus_median": args.spike_budget}}
    if sys.platform != "darwin":
        return dict(report, status="unsupported_platform")
    link = wired.inspect_link(args.interface)
    report["link"] = wired.public_link(link)
    if link["status"] != "ready":
        return dict(report, status="unverified_link")
    reason = "local_only" if args.local_only else public_block(link)
    report["public_path"] = reason or "wired"
    targets = {"gateway": link["gateway"]}
    if not reason:
        targets.update(probes.PUBLIC)
    report["status"] = "partial" if reason and not args.local_only else "complete"
    try:
        for i in range(args.rounds):
            if i and not stable(link, not reason):
                return dict(report, status="path_changed")
            window = snapshot_window(link, targets, args.samples)
            report["windows"].append(window)
            window["stable_at_boundaries"] = stable(link, not reason)
            if not window["stable_at_boundaries"]:
                return dict(report, status="path_changed")
            window["flags"] = idle_flags(window, link, args)
            if (any(p["status"] != "complete" for p in window["paths"].values())
                    or window["counters"]["status"] != "ok"):
                report["status"] = "partial"
        if not reason:
            report["services"] = {}
            for label, host in (("apple", "www.apple.com"), ("microsoft", "www.microsoft.com")):
                if not stable(link, True):
                    return dict(report, status="path_changed")
                report["services"][label] = probes.https(link, host)
            if not stable(link, True):
                return dict(report, status="path_changed")
            if any(s["status"] != "response" for s in report["services"].values()):
                report["status"] = "partial"
        if args.load:
            if reason or busy(window["counters"], link) or window["counters"]["status"] != "ok":
                report["load"] = {"status": "skipped", "reason": reason or "busy_or_unknown_counters"}
            else:
                report["load"] = controlled_load(link, targets, window, args)
            if report["load"]["status"] != "complete":
                report["status"] = "partial"
    except KeyboardInterrupt:
        return dict(report, status="interrupted")
    return report


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface", help="specific hardware Ethernet device, e.g. en0")
    parser.add_argument("--samples", type=int, default=120, help="20–1200 per target per round, 4/s")
    parser.add_argument("--rounds", type=int, default=1, help="repeat for intermittent issues, up to 14400 samples per target")
    parser.add_argument("--local-only", action="store_true", help="gateway and link only, no public probes")
    parser.add_argument("--load", choices=["upload", "download", "both"],
                        help="opt in to Apple throughput test, can consume gigabytes and disrupt calls")
    parser.add_argument("--seconds", type=int, help="5–30 per load direction, default 15")
    parser.add_argument("--gateway-budget", type=float, default=2, help="gateway p95 warning in ms")
    parser.add_argument("--spread-budget", type=float, default=5, help="internet p95 minus median warning in ms")
    parser.add_argument("--spike-budget", type=float, default=20, help="max minus median warning in ms")
    a = parser.parse_args(argv)
    if a.interface and not re.fullmatch(r"en\d{1,5}", a.interface):
        parser.error("expected a macOS en device")
    if not 20 <= a.samples <= 1200 or a.rounds < 1 or a.samples * a.rounds > 14400:
        parser.error("choose 20–1200 samples, 1+ rounds and at most 14400 samples per path")
    if not all(0 < x <= 60000 for x in (a.gateway_budget, a.spread_budget, a.spike_budget)):
        parser.error("budgets must be finite and between 0 (exclusive) and 60000 ms")
    if a.load and (a.local_only or a.rounds != 1):
        parser.error("load requires one round and a public path")
    if a.seconds is not None and (not a.load or not 5 <= a.seconds <= 30):
        parser.error("use --seconds 5–30 with --load")
    a.seconds = a.seconds or 15
    return a


def interrupt(signum, frame):
    raise KeyboardInterrupt


def main():
    args = options()
    for sig in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, interrupt)
    try:
        data = collect(args)
    except KeyboardInterrupt:
        data = {"schema": "ethernet-max/1", "status": "interrupted"}
    data["finished_utc"] = now()
    print(json.dumps(data, indent=2, allow_nan=False))
    return 0 if data["status"] == "complete" else 130 if data["status"] == "interrupted" else 2


if __name__ == "__main__":
    sys.exit(main())
