"""Offline load tests. Both subprocess entry points are always replaced."""
import json
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import loadtest


def sample(**values):
    raw = {"interface_name": "en2", "base_rtt": 14.1, "dl_throughput": 814050000,
           "ul_throughput": 42050000, "dl_responsiveness": 875, "ul_responsiveness": 220,
           "server": "private.example", "os_version": "private.example"}
    raw.update(values)
    return json.dumps(raw).encode()


def child(output):
    process = MagicMock(returncode=0)
    process.communicate.return_value = (output, None)
    process.poll.return_value = 0
    return process


class LoadTests(unittest.TestCase):
    def setUp(self):
        self.launch = self.replace("subprocess.Popen")
        self.probe = self.replace("subprocess.run")
        self.probe.return_value.stdout = "true false false\n" * 2
        self.replace("sys.platform", "darwin")

    def replace(self, key, *args):
        stub = patch("loadtest." + key, *args)
        self.addCleanup(stub.stop)
        return stub.start()

    def test_directional_metrics_and_observer(self):
        self.launch.side_effect = [child(sample()), child(sample())]

        def observer(direction, event):
            return {"phase": direction, "done": event.wait(1)}

        report = loadtest.run_load("en2", seconds=12, observe=observer)
        self.assertEqual(report["status"], "complete")
        self.assertNotIn("private.example", json.dumps(report))
        for call, name, flag, speed, rpm in zip(
                self.launch.call_args_list, ("download", "upload"), ("-u", "-d"),
                (814.05, 42.05), (875, 220)):
            self.assertEqual(call.args[0], ["/usr/bin/networkQuality", "-I", "en2",
                                            "-s", flag, "-M", "12", "-c"])
            leg = report[name]
            self.assertEqual((leg["mbps"], leg["rpm"], leg["idle_ms"]), (speed, rpm, 14.1))
            self.assertEqual(leg["observed"], {"phase": name, "done": True})

    def test_cost_uncertain_or_blocked(self):
        for rows in ["", "true false false", "true false false\nfalse false false",
                     "true false true\ntrue false false", "true false false\ntrue true false"]:
            self.probe.return_value.stdout = rows
            self.assertEqual(loadtest.run_load("en2")["status"], "skipped")
        self.probe.side_effect = FileNotFoundError()
        self.assertEqual(loadtest.run_load("en2")["reason"], "cost_unverified")
        self.launch.assert_not_called()

    def test_policy_change_between_directions(self):
        self.launch.return_value = child(sample())
        policy = iter([True, False])
        report = loadtest.run_load("en2", preflight=lambda: next(policy))
        self.assertEqual(report["download"]["status"], "complete")
        self.assertEqual(report["upload"]["reason"], "preflight_failed")
        self.assertEqual(report["status"], "partial")
        self.assertEqual(self.launch.call_count, 1)

    def test_timeout_and_interrupt_cleanup(self):
        for error in (subprocess.TimeoutExpired("test", 6), KeyboardInterrupt()):
            proc = self.launch.return_value = child(sample())
            proc.poll.return_value = None
            proc.communicate.side_effect = error
            stopped = threading.Event()

            def observer(direction, event):
                if event.wait(1):
                    stopped.set()
                return {}

            if isinstance(error, KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    loadtest.run_load("en2", observe=observer)
            else:
                report = loadtest.run_load("en2", observe=observer)
                self.assertEqual(report["download"]["reason"], "timeout")
            proc.kill.assert_called_once()
            proc.wait.assert_called_once()
            self.assertTrue(stopped.is_set())

    def test_stalled_cleanup_prevents_next_load(self):
        proc = self.launch.return_value = child(sample())
        proc.poll.return_value = None
        proc.communicate.side_effect = subprocess.TimeoutExpired("test", 6)
        proc.wait.side_effect = subprocess.TimeoutExpired("test", 2)
        report = loadtest.run_load("en2")
        self.assertEqual(report["download"]["reason"], "termination_unverified")
        self.assertEqual(self.launch.call_count, 1)

    def test_failed_or_misrouted_data(self):
        for payload in (b"private.example", sample(interface_name="en7"),
                        sample(dl_throughput=False, dl_responsiveness=float("inf"))):
            self.launch.return_value = child(payload)
            report = loadtest.run_load("en2")
            self.assertEqual(report["status"], "failed")
            self.assertNotIn("upload", report)
            self.assertNotIn("mbps", report["download"])
            self.assertNotIn("private.example", json.dumps(report))

    def test_incomplete_and_error_results(self):
        for overrides in ({"ul_responsiveness": 0}, {"base_rtt": float("nan")},
                          {"error_code": -25}, {"interface_name": None}):
            self.launch.return_value = child(sample(**overrides))
            report = loadtest.run_load("en2", direction="upload")
            self.assertEqual(report["status"], "partial")
            self.assertEqual(report["upload"]["mbps"], 42.05)
            json.dumps(report, allow_nan=False)

    def test_invalid_input_does_not_run(self):
        for args in [("utun2",), ("en2", 31), ("en2", -1), ("en2", 15, "both-ways")]:
            with self.assertRaises(ValueError):
                loadtest.run_load(*args)
        self.probe.assert_not_called()
        self.launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
