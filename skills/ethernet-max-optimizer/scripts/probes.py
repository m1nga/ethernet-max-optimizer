"""Bounded, concurrent macOS path measurements. No raw addresses in results."""
import concurrent.futures as futures
import ipaddress
import math
import os
import re
import signal
import statistics
import subprocess
import sys
import time

import wired

INTERVAL = 0.25
PUBLIC = {"cloudflare": "1.1.1.1", "google": "8.8.8.8"}
ENV = {**os.environ, "LC_ALL": "C", "LANG": "C"}


def percentile(values, fraction):
    return sorted(values)[math.ceil(fraction * len(values)) - 1]


def ping_stats(output, requested=None):
    """macOS counts replies later than -W even when their timings are hidden."""
    match = re.search(r"(\d+) packets transmitted,\s*(\d+) packets received", output)
    result = {"status": "incomplete"}
    rows = {}
    for seq, ms in re.findall(r"icmp_seq=(\d+)[^\n]*?\btime[=<]([\d.]+)\s*ms", output):
        try:
            value = float(ms)
        except ValueError:
            continue
        if math.isfinite(value):
            rows.setdefault(int(seq), value)
    if match:
        sent, received = map(int, match.groups())
        if 0 < sent <= 65535 and 0 <= received <= sent:
            rows = {k: v for k, v in rows.items() if k < sent}
            result.update(sent=sent, received=received,
                          loss_pct=round(100 * (sent - received) / sent, 4))
            if (requested is None or sent == requested) and received == len(rows):
                result["status"] = "complete" if received else "no_echo"
            if len(rows) == received:
                previous, worst = -1, 0
                for seq in sorted(rows) + [sent]:
                    worst = max(worst, seq - previous - 1)
                    previous = seq
                result["longest_loss_run"] = worst
    result["timed_replies"] = len(rows)
    if rows:
        values = list(rows.values())
        differences = [abs(rtt - rows[k - 1]) for k, rtt in rows.items() if k - 1 in rows]
        result.update(median_ms=round(statistics.median(values), 3),
                      max_ms=max(values), peak_seq=max(rows, key=rows.get),
                      p95_ms=percentile(values, .95))
        if len(values) >= 100:
            result["p99_ms"] = percentile(values, .99)
        if differences:
            result["adjacent_delta_p95_ms"] = round(percentile(differences, .95), 3)
    return result


def ping(link, address, count, stop=None):
    # Use each responder's own statistics. A forcibly truncated capture has no loss estimate.
    args = ["/sbin/ping", "-n", "-b", link["interface"], "-S", link["ipv4"],
            "-i", str(INTERVAL), "-W", "1500", "-c", str(count), address]
    try:
        child = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                 text=True, errors="replace", env=ENV)
    except OSError:
        return {"status": "unavailable"}
    deadline = time.monotonic() + count * INTERVAL + 4
    try:
        while True:
            try:
                output, _ = child.communicate(timeout=.1)
                return ping_stats(output, None if stop else count)
            except subprocess.TimeoutExpired:
                if (stop and stop.is_set()) or time.monotonic() >= deadline:
                    child.send_signal(signal.SIGINT)
                    try:
                        output, _ = child.communicate(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        output, _ = child.communicate()
                    return ping_stats(output, None if stop else count)
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def parallel_ping(link, targets, count, stop):
    with futures.ThreadPoolExecutor(max_workers=3) as pool:
        jobs = {name: pool.submit(ping, link, ip, count, stop) for name, ip in targets.items()}
        try:
            return {name: job.result() for name, job in jobs.items()}
        except BaseException:
            stop.set()
            raise


def on_link(address, link):
    device, via = wired.route_to(address)
    return device == link["interface"] and via == link["gateway"]


def lookup(host):
    # A worker process gives getaddrinfo a real timeout without changing the resolver.
    code = ("import socket,sys,time\ns=time.monotonic()\n"
            "answer=socket.getaddrinfo(sys.argv[1],443,socket.AF_INET,socket.SOCK_STREAM)\n"
            "print(round((time.monotonic()-s)*1000,3),answer[0][4][0])")
    try:
        out = subprocess.run([sys.executable, "-I", "-c", code, host], timeout=5,
                             capture_output=True, text=True, check=True)
        ms, ip = out.stdout.split()
        return float(ms), str(ipaddress.IPv4Address(ip))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, None


def https(link, host):
    """One ordinary HEAD. No redirects, config files, credentials or private destinations."""
    dns, ip = lookup(host)
    if not ip:
        return {"status": "lookup_failed"}
    data = {"system_lookup_ms": dns}
    if not ipaddress.IPv4Address(ip).is_global or not on_link(ip, link):
        return dict(data, status="unverified_service_path")
    args = ["/usr/bin/curl", "-q", "-sI", "-4", "--max-time", "6", "--connect-timeout", "3",
            "--interface", link["interface"], "--resolve", f"{host}:443:{ip}",
            "-o", "/dev/null", "-w",
            "%{http_code} %{time_connect} %{time_appconnect} %{time_starttransfer} %{time_total} %{local_ip} %{remote_ip}",
            f"https://{host}/"]
    try:
        out = subprocess.run(args, timeout=8, text=True, capture_output=True, env=ENV)
    except (OSError, subprocess.SubprocessError):
        return dict(data, status="unavailable")
    fields = out.stdout.split()
    if len(fields) != 7 or fields[-2:] != [link["ipv4"], ip] or not on_link(ip, link):
        return dict(data, status="unverified_connection", curl_code=out.returncode)
    tcp, secure, first, total = [round(float(n) * 1000, 2) for n in fields[1:5]]
    return dict(data, status="response" if not out.returncode and int(fields[0]) else "failed",
                http_code=int(fields[0]) or None, curl_code=out.returncode,
                tcp_at_ms=tcp or None, tls_at_ms=secure or None, first_byte_at_ms=first or None,
                total_ms=total)
