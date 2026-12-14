import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import probes


def trace(sent, observations, received=None):
    lines = [f"64 bytes from device: icmp_seq={i} ttl=64 time={t} ms" for i, t in observations]
    received = len(observations) if received is None else received
    return "\n".join(lines + [f"{sent} packets transmitted, {received} packets received"])


class Timing(unittest.TestCase):
    def test_duplicate_order_and_missing_edges(self):
        actual = probes.ping_stats(trace(10, [(3, 5), (2, 2), (6, 7), (3, 99)], 3), 10)
        self.assertEqual(actual["longest_loss_run"], 3)
        self.assertEqual(actual["adjacent_delta_p95_ms"], 3)
        self.assertEqual(actual["max_ms"], 7)
        self.assertEqual(actual["loss_pct"], 70)
        self.assertNotIn("p99_ms", actual)

    def test_missing_summary_does_not_fabricate_loss(self):
        data = probes.ping_stats("timeout")
        self.assertNotIn("loss_pct", data)
        self.assertEqual(data["status"], "incomplete")

    def test_late_unprinted_reply(self):
        actual = probes.ping_stats(trace(20, [(0, 3)], 2), 20)
        self.assertNotIn("longest_loss_run", actual)
        self.assertEqual(actual["loss_pct"], 90)
        self.assertEqual(actual["status"], "incomplete")

    def test_no_reply(self):
        actual = probes.ping_stats(trace(20, []), 20)
        self.assertEqual(actual["status"], "no_echo")
        self.assertNotIn("median_ms", actual)

    def test_percentiles(self):
        actual = probes.ping_stats(trace(100, list(enumerate(range(1, 101)))), 100)
        self.assertEqual(actual["p95_ms"], 95)
        self.assertEqual(actual["p99_ms"], 99)
        self.assertEqual(actual["median_ms"], 50.5)
        self.assertEqual(actual["longest_loss_run"], 0)

    @patch("probes.subprocess.run")
    @patch("probes.lookup", return_value=(1.2, "192.168.1.1"))
    def test_nonpublic_lookup(self, lookup, run):
        data = probes.https({}, "test.invalid")
        run.assert_not_called()
        self.assertNotIn("192.168", json.dumps(data))
        self.assertEqual(data["status"], "unverified_service_path")

    @patch("probes.subprocess.run")
    @patch("probes.on_link", return_value=True)
    @patch("probes.lookup", return_value=(1.2, "1.1.1.1"))
    def test_wrong_source(self, lookup, on_link, run):
        run.return_value.stdout = "200 0.1 0.2 0.25 0.26 192.168.1.27 1.1.1.1"
        run.return_value.returncode = 0
        data = probes.https({"ipv4":"192.168.1.28","interface":"en9"}, "test.invalid")
        self.assertEqual(data["status"], "unverified_connection")
        self.assertNotIn("192.168", json.dumps(data))
