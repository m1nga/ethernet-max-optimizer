"""Exercise both CLIs with synthetic Mac sessions. Never launch a process."""
import io
import json
import os
import sys
import threading
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import compare
import measure


class Sessions(unittest.TestCase):
    def replace(self, target, *args, **kwargs):
        stub = patch(target, *args, **kwargs)
        self.addCleanup(stub.stop)
        return stub.start()

    def setUp(self):
        self.link = dict(status="ready", active=True, interface="en6", ipv4="192.0.2.9",
                         gateway="192.0.2.1", default_interface="en6", is_default=True,
                         default_kind="ethernet", speed_mbps=1000, duplex="full", mtu=1500,
                         proxy_known=True, proxy_modes=[])
        self.nwi = "Network interfaces: en6"
        self.vpn = "* (Disconnected)"
        self.replace("subprocess.Popen", side_effect=AssertionError("unexpected process"))
        self.replace("subprocess.run", side_effect=self.scutil)
        self.replace("sys.platform", "darwin")
        self.replace("signal.signal")
        self.replace("measure.time.sleep")
        env = patch.dict(os.environ, {}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.inspect = self.replace("wired.inspect_link", return_value=self.link)
        self.replace("wired.read_counters", return_value=dict.fromkeys(
            ["rx_packets", "rx_errors", "rx_bytes", "tx_packets", "tx_errors",
             "tx_bytes", "drops", "collisions"], 0))
        self.routes = self.replace("probes.on_link", return_value=True)
        self.ping = self.replace("probes.parallel_ping", side_effect=self.echoes)
        self.web = self.replace("probes.https", return_value={"status": "response", "http_code": 200})
        self.load = self.replace("loadtest.run_load", side_effect=self.directional_load)

    def scutil(self, cmd, **kwargs):
        answers = {("/usr/sbin/scutil", "--nwi"): self.nwi,
                   ("/usr/sbin/scutil", "--nc", "list"): self.vpn}
        return SimpleNamespace(stdout=answers[tuple(cmd)])

    def echoes(self, link, targets, samples, stop):
        return {name: dict(status="complete", timed_replies=samples, sent=samples,
                           received=samples, median_ms=base, p95_ms=base + 0.5,
                           max_ms=base + 1, loss_pct=0, longest_loss_run=0)
                for name in targets for base in [1 if name == "gateway" else 25]}

    def directional_load(self, interface, seconds, direction, observe, preflight):
        self.assertEqual((interface, seconds, direction), ("en6", 10, "both"))
        result = dict(status="complete", max_seconds_per_direction=seconds)
        for name, increase in (("download", 7.125), ("upload", 19.25)):
            self.assertTrue(preflight())
            window = observe(name, threading.Event())
            window["paths"]["cloudflare"]["p95_ms"] += increase
            window["paths"]["google"]["timed_replies"] = 12
            result[name] = dict(status="complete", observed=window, interface_verified=True,
                                mbps=100, rpm=500, idle_ms=22)
        return result

    def run_cli(self, module, *args, expect=0):
        out = io.StringIO()
        with patch.object(sys, "argv", [module.__name__, *args]), redirect_stdout(out):
            self.assertEqual(module.main(), expect)
        self.assertNotIn("192.0.2.", out.getvalue())
        return json.loads(out.getvalue())

    def comparison(self, a, b, expect=0):
        with patch.object(Path, "read_text", side_effect=[json.dumps(a), json.dumps(b)]):
            return self.run_cli(compare, "before.json", "after.json", expect=expect)

    def test_normal_session_and_directional_deltas(self):
        data = self.run_cli(measure, "--load", "both", "--seconds", "10")
        self.assertEqual(data["public_path"], "wired")
        self.assertEqual(data["windows"][0]["flags"], [])
        self.assertEqual(len(data["services"]), 2)
        for direction, delta in (("download", 7.125), ("upload", 19.25)):
            paths = data["load"][direction]["observed"]["paths"]
            self.assertEqual(paths["cloudflare"]["p95_increase_ms"], delta)
            self.assertEqual(paths["gateway"]["p95_increase_ms"], 0)
            self.assertNotIn("p95_increase_ms", paths["google"])
        after = deepcopy(data)
        after["load"]["download"]["mbps"] = 110
        self.assertEqual(self.comparison(data, after)["load"]["download"]["mbps"]["delta"], 10)
        after["load"]["max_seconds_per_direction"] = 15
        self.assertIn("load_not_comparable", self.comparison(data, after)["cautions"])

    def test_route_switch_keeps_partial_window_but_stops(self):
        self.inspect.side_effect = [self.link, dict(self.link, gateway="192.0.2.254")]
        result = self.run_cli(measure, "--load", "both", expect=2)
        self.assertEqual(result["status"], "path_changed")
        self.assertFalse(result["windows"][0]["stable_at_boundaries"])
        self.web.assert_not_called()
        self.load.assert_not_called()

    def test_policy_guards_retain_only_the_gateway(self):
        cases = [({"is_default": False}, "non_default_ethernet"),
                 ({"proxy_modes": ["HTTPS"]}, "proxy_or_unknown_policy"),
                 ({"proxy_known": False}, "proxy_or_unknown_policy"),
                 ({}, "active_tunnel"), ({}, "mixed_or_unknown_routes")]
        for extra, reason in cases:
            with self.subTest(reason=reason):
                self.inspect.return_value = dict(self.link, **extra)
                self.vpn = "* (Connected)" if reason == "active_tunnel" else "* (Disconnected)"
                self.routes.return_value = reason != "mixed_or_unknown_routes"
                result = self.run_cli(measure, "--load", "both", expect=2)
                self.assertEqual(result["load"], {"status": "skipped", "reason": reason})
                self.assertEqual(set(self.ping.call_args.args[1]), {"gateway"})
                self.web.assert_not_called()
                self.load.assert_not_called()

    def test_inconsistent_or_unstable_sessions_rejected(self):
        before = self.run_cli(measure, "--samples", "40")
        after = self.run_cli(measure, "--samples", "80")
        self.assertEqual(self.comparison(before, after, 2)["reason"], "different_sampling_or_routes")
        after = deepcopy(before)
        after["windows"][0]["stable_at_boundaries"] = False
        self.assertEqual(self.comparison(before, after, 2)["reason"], "route_instability")

    def test_summary_has_pooled_loss_median_tail_and_worst_peak(self):
        before = self.run_cli(measure, "--local-only", "--rounds", "2", "--samples", "100")
        after = deepcopy(before)
        for window, lost, tail, peak in zip(after["windows"], [1, 3], [2, 4], [8, 5]):
            window["paths"]["gateway"].update(received=100-lost, timed_replies=100-lost,
                                               loss_pct=lost, p95_ms=tail, max_ms=peak)
            window["counters"]["drops"] = lost
        result = self.comparison(before, after)
        self.assertEqual(result["status"], "descriptive_only")
        self.assertEqual(result["counters"]["drops"]["delta"], 4)
        metrics = result["paths"]["gateway"]
        self.assertEqual(metrics["loss_pct"]["after"], 2)
        self.assertEqual(metrics["p95_ms"], {"before": 1.5, "after": 3, "delta": 1.5})
        self.assertEqual(metrics["max_ms"]["after"], 8)
        self.web.assert_not_called()
        self.load.assert_not_called()


if __name__ == "__main__":
    unittest.main()
