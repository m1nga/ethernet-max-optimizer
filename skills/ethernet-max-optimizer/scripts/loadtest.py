"""Opt-in directional macOS load tests. No command is run on import."""

import json
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timezone


# Check both the default path and a wired-only path. A missing monitor reading,
# a path transition or a different preferred device cannot establish cost.
_PATH_CHECK = """
import Network
import Dispatch
let name = CommandLine.arguments.last!
for monitor in [NWPathMonitor(), NWPathMonitor(requiredInterfaceType: .wiredEthernet)] {
    let ready = DispatchSemaphore(value: 0)
    monitor.pathUpdateHandler = { path in
        let first = path.availableInterfaces.first
        let ok = path.status == .satisfied && path.usesInterfaceType(.wiredEthernet) &&
                 first?.type == .wiredEthernet && first?.name == name
        print(ok, path.isExpensive, path.isConstrained)
        ready.signal()
    }
    monitor.start(queue: DispatchQueue.global())
    if ready.wait(timeout: .now() + 2) == .timedOut { print("timeout") }
    monitor.cancel()
}
"""


def _block_reason(interface):
    try:
        # Avoid triggering the developer-tools installation prompt.
        subprocess.run(["/usr/bin/xcode-select", "-p"], capture_output=True,
                       timeout=4, check=True)
        result = subprocess.run(["/usr/bin/swift", "-", interface], input=_PATH_CHECK,
                                capture_output=True, text=True, timeout=20, check=True)
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return "cost_unverified"
    rows = [line.split() for line in result.stdout.splitlines()]
    if len(rows) != 2 or any(len(row) != 3 or row[0] != "true" for row in rows):
        return "wired_path_unverified"
    if any("true" in row[1:] for row in rows):
        return "costly_or_constrained"
    if any(row[1:] != ["false", "false"] for row in rows):
        return "cost_unverified"
    return None


def _metrics(output, returncode, interface, direction):
    try:
        data = json.loads(output)
    except (ValueError, RecursionError):
        data = None
    if not isinstance(data, dict):
        return {"status": "failed", "reason": "invalid_output"}
    name = data.get("interface_name")
    if name and name != interface:
        return {"status": "failed", "reason": "interface_mismatch",
                "interface_verified": False}
    result = {"interface_verified": name == interface}
    prefix = "dl" if direction == "download" else "ul"
    fields = [(prefix + "_throughput", "mbps", 1_000_000),
              ("base_rtt", "idle_ms", 1), (prefix + "_responsiveness", "rpm", 1),
              ("il_h2_req_resp", "idle_h2_ms", 1),
              ("lud_foreign_" + prefix + "_h2_req_resp", "loaded_h2_ms", 1)]
    for source, key, scale in fields:
        value = data.get(source)
        if type(value) in (float, int) and 0 < value < 10**18:
            measured = round(value / scale, 6)
            if measured > 0:
                result[key] = measured
    error = data.get("error_code")
    if type(error) is int and error:
        result["error_code"] = error
    if "mbps" not in result and "rpm" not in result:
        result.update(status="failed", reason="no_load_measurements")
    elif not result["interface_verified"]:
        result.update(status="partial", reason="interface_unverified")
    elif returncode or error or data.get("error_domain"):
        result.update(status="partial", reason="tool_error")
    elif not {"mbps", "rpm", "idle_ms"} <= result.keys():
        result.update(status="partial", reason="missing_metrics")
    else:
        result["status"] = "complete"
    return result


def _measure(interface, seconds, direction, observe):
    # -u disables upload, -d disables download. Force sequential mode so that
    # the response fields have an unambiguous direction.
    omit = "-u" if direction == "download" else "-d"
    args = ["/usr/bin/networkQuality", "-I", interface, "-s", omit,
            "-M", str(seconds), "-c"]
    stop = threading.Event()
    observations = []

    def monitor():
        try:
            value = observe(direction, stop)
            if isinstance(value, dict):
                observations.append(value)
        except Exception:
            pass  # Do not leak callback diagnostics or lose valid Apple data.

    worker = threading.Thread(target=monitor, daemon=True) if observe else None
    start = time.monotonic()
    when = datetime.now(timezone.utc).isoformat(timespec="seconds")
    process = None
    cleanup_failed = False
    try:
        process = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        if worker:
            worker.start()
        output, _ = process.communicate(timeout=seconds + 6)
    except subprocess.TimeoutExpired:
        result = {"status": "failed", "reason": "timeout"}
    except OSError:
        result = {"status": "failed", "reason": "tool_unavailable"}
    else:
        result = _metrics(output, process.returncode, interface, direction)
    finally:
        stop.set()
        elapsed = round(time.monotonic() - start, 3)
        if process is not None:
            if process.poll() is None:
                try:
                    process.kill()
                    process.wait(timeout=2)
                except (subprocess.TimeoutExpired, OSError):
                    cleanup_failed = True
            process.stdout.close()
        if worker and worker.ident is not None:
            worker.join(timeout=3)
    if cleanup_failed:
        result.update(status="failed", reason="termination_unverified")
    result.update(started_utc=when, elapsed_s=elapsed)
    if worker and worker.ident is not None:
        if worker.is_alive():
            result["observed"] = {"status": "timeout"}
        else:
            result["observed"] = observations[0] if observations else {"status": "failed"}
    return result


def run_load(interface, seconds=15, direction="both", observe=None, preflight=None):
    """Run after authorization and wired-route checks.

    preflight() must still approve each direction immediately before launch.
    observe(direction, stop_event) returns a pre-sanitized dict. Its sample
    window includes the Apple tool's startup, calibration and shutdown.
    """
    if not isinstance(interface, str) or not re.fullmatch(r"en[0-9]{1,5}", interface):
        raise ValueError("Expected a physical Ethernet interface")
    if type(seconds) is not int or not 5 <= seconds <= 30:
        raise ValueError("Expected 5 to 30 seconds per direction")
    if direction not in ("download", "upload", "both"):
        raise ValueError("Expected download, upload or both")
    report = {"service": "Apple networkQuality", "max_seconds_per_direction": seconds}
    if sys.platform != "darwin":
        return dict(report, status="skipped", reason="unsupported_platform")
    directions = ("download", "upload") if direction == "both" else (direction,)
    states = []
    for leg in directions:
        reason = _block_reason(interface)
        if not reason and preflight is not None:
            try:
                if not preflight():
                    reason = "preflight_failed"
            except Exception:
                reason = "preflight_failed"
        if reason:
            report[leg] = {"status": "skipped", "reason": reason}
            report["reason"] = reason
            states.append("skipped")
            break
        result = report[leg] = _measure(interface, seconds, leg, observe)
        states.append(result["status"])
        if (result.get("interface_verified") is False or result["status"] == "failed"
                or result.get("observed", {}).get("status") == "timeout"):
            break
    if states == ["complete"] * len(directions):
        report["status"] = "complete"
    elif any(s in ("complete", "partial") for s in states):
        report["status"] = "partial"
    else:
        report["status"] = states[0]
    return report
