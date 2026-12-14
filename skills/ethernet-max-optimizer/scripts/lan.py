#!/usr/bin/env python3
"""One approved, directly attached private iperf3 server. Never starts a listener."""
import argparse
import ipaddress
import json
import math
import re
import shutil
import subprocess
import sys
import time

import wired

PRIVATE = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
BIN_DIRS = "/opt/homebrew/bin:/usr/local/bin:/opt/local/bin"


def path_key(link, peer):
    """Reject local addresses, gateway, segment boundaries and routed peers."""
    if link["status"] != "ready":
        return None
    dev, src = link["interface"], link["ipv4"]
    if str(peer) in (src, link["gateway"], wired.route_to("default")[1]):
        return None
    config = wired._read("/sbin/ifconfig", "-a")
    if str(peer) in re.findall(r"^\s*inet\s+(\S+)", config, re.M):
        return None
    device = re.search(r"^" + re.escape(dev) + r":.*?(?=^\S|\Z)", config, re.M | re.S)
    mask = device and re.search(r"\binet " + re.escape(src) + r" netmask (0x[\da-fA-F]{8})\b", device[0])
    if not mask:
        return None
    try:
        net = ipaddress.IPv4Network((src, str(ipaddress.IPv4Address(int(mask[1], 16)))), strict=False)
    except ValueError:
        return None
    if (not any(net.subnet_of(block) for block in PRIVATE) or peer not in net
            or peer in (net.network_address, net.broadcast_address)
            or wired.route_to(str(peer)) != (dev, None)):
        return None
    return dev, src, net, link["gateway"], link["speed_mbps"], link["duplex"], link["mtu"]


def metrics(raw, src, peer, reverse, seconds):
    try:
        data = json.loads(raw)
        start, end = data["start"], data["end"]
        flow, = start["connected"]
        test = start["test_start"]
        if (data.get("error") or flow["local_host"] != src or flow["remote_host"] != str(peer)
                or flow["remote_port"] != 5201 or test["protocol"] != "TCP"
                or test["num_streams"] != 1 or test["reverse"] != reverse):
            return {"status": "unverified_flow"}
        rate = end["sum_received"]["bits_per_second"]
        duration = end["sum_received"]["seconds"]
        if any(type(n) not in (float, int) or not math.isfinite(n) or n <= 0 for n in (rate, duration)):
            return {"status": "invalid_measurement"}
        retransmits = end.get("sum_sent", {}).get("retransmits")
        status = "complete" if seconds * .9 <= duration <= seconds + 2 else "short_or_overlong"
        return dict(status=status, receiver_mbps=round(rate / 1e6, 3), receiver_s=round(duration, 3),
                    sender_retransmits=retransmits if type(retransmits) is int and retransmits >= 0 else None)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError, RecursionError):
        return {"status": "unreadable_result"}


def run(peer, seconds=8, interface=None, allow_load=False):
    if not allow_load:
        return {"status": "load_not_authorized"}
    if type(seconds) is not int or not 3 <= seconds <= 15:
        return {"status": "invalid_duration"}
    try:
        address = ipaddress.IPv4Address(peer)
    except ValueError:
        return {"status": "invalid_peer"}
    if str(address) != peer or not any(address in block for block in PRIVATE):
        return {"status": "invalid_peer"}
    if sys.platform != "darwin":
        return {"status": "unsupported_platform"}
    binary = shutil.which("iperf3", path=BIN_DIRS)
    if not binary:
        return {"status": "iperf3_not_found"}
    link = wired.inspect_link(interface)
    out = dict(link=wired.public_link(link), seconds_per_direction=seconds)
    key = path_key(link, address)
    if not key:
        return dict(out, status="unverified_local_path")
    dev, src = key[:2]
    args = [binary, "-4", "-J", "-c", peer, "-B", src, "-P", "1", "-t", str(seconds)]
    for direction in ("upload", "download"):
        reverse = direction == "download"
        before = wired.read_counters(dev)
        start = time.monotonic()
        try:
            proc = subprocess.run(args + (["-R"] if reverse else []), stdin=subprocess.DEVNULL,
                                  stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=seconds + 6)
            result = (metrics(proc.stdout, src, address, reverse, seconds)
                      if proc.returncode == 0 else {"status": "iperf3_failed"})
        except subprocess.TimeoutExpired:
            result = {"status": "timeout"}
        except OSError:
            result = {"status": "iperf3_unavailable"}
        after = wired.read_counters(dev)
        elapsed = time.monotonic() - start
        # This recheck also gates the next direction. Discard unverified throughput.
        if path_key(wired.inspect_link(dev), address) != key:
            result = {"status": "path_changed"}
        out[direction] = dict(result, elapsed_s=round(elapsed, 3), counters=wired.deltas(before, after, elapsed))
        if result["status"] != "complete":
            return dict(out, status="partial" if reverse else result["status"])
    return dict(out, status="complete")


class Parser(argparse.ArgumentParser):
    def error(self, message):
        print('{"status":"invalid_arguments"}')
        self.exit(2)


def main():
    parser = Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--peer", required=True, help="one approved RFC1918 IPv4 address, TCP/5201")
    parser.add_argument("--interface", help="Ethernet enX, selected automatically by default")
    parser.add_argument("--seconds", type=int, default=8, help="3–15 seconds per direction, default 8")
    parser.add_argument("--allow-load", action="store_true", help="allow sequential upload and download saturation")
    try:
        result = run(**vars(parser.parse_args()))
    except KeyboardInterrupt:
        result = {"status": "interrupted"}
    print(json.dumps(result, indent=2))
    return 0 if result["status"] == "complete" else 2


if __name__ == "__main__":
    sys.exit(main())
