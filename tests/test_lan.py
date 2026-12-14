"""All iperf3 calls and network observations are synthetic."""
import json
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import lan

SRC, PEER, ROUTER = "10.2.0.25", "10.2.0.26", "10.2.0.1"
LINK = dict(interface="en5", ipv4=SRC, gateway=ROUTER, status="ready",
            speed_mbps=2500, duplex="full", mtu=1500)
CONFIG = (f"en5: flags=0<UP> mtu 1500\n\tinet {SRC} netmask 0xffffff00 broadcast 10.2.0.255\n"
          "en1: flags=0<UP> mtu 1500\n\tinet 10.2.0.27 netmask 0xffffff00\n")


def response(reverse=False):
    start = {"connected": [{"local_host": SRC, "remote_host": PEER, "remote_port": 5201}],
             "test_start": {"protocol": "TCP", "num_streams": 1, "reverse": int(reverse)}}
    end = {"sum_sent": {} if reverse else {"retransmits": 2},
           "sum_received": {"seconds": 8.05, "bits_per_second": 2_340_000_000}}
    return SimpleNamespace(returncode=0, stdout=json.dumps(dict(start=start, end=end)).encode())


class LanTests(unittest.TestCase):
    def setUp(self):
        def mock(module, name, **kwargs):
            p = patch.object(module, name, **kwargs)
            self.addCleanup(p.stop)
            return p.start()
        mock(lan.sys, "platform", new="darwin")
        self.which = mock(lan.shutil, "which", return_value="/opt/homebrew/bin/iperf3")
        self.inspect = mock(lan.wired, "inspect_link", return_value=LINK)
        self.config = mock(lan.wired, "_read", return_value=CONFIG)
        self.route = mock(lan.wired, "route_to", side_effect=lambda ip: ("en5", ROUTER if ip == "default" else None))
        mock(lan.wired, "read_counters", side_effect=[{"rx_bytes": i} for i in range(4)])
        self.execute = mock(lan.subprocess, "run", side_effect=[response(), response(True)])

    def test_sanitized_two_directions(self):
        out = lan.run(PEER, allow_load=True)
        self.assertEqual(out["status"], "complete")
        self.assertEqual(out["upload"]["sender_retransmits"], 2)
        self.assertIsNone(out["download"]["sender_retransmits"])
        self.assertEqual(out["download"]["receiver_mbps"], 2340.0)
        self.assertEqual(out["download"]["counters"]["rx_bytes"], 1)
        for value in (SRC, ROUTER, PEER, "en5"):
            self.assertNotIn(value, json.dumps(out))
        self.assertEqual(self.execute.call_count, 2)
        for i, call in enumerate(self.execute.call_args_list):
            argv = call.args[0]
            self.assertEqual(argv[argv.index("-B") + 1], SRC)
            self.assertEqual(argv[argv.index("-c") + 1], PEER)
            self.assertEqual(argv[argv.index("-P") + 1], "1")
            self.assertEqual("-R" in argv, bool(i))
            self.assertNotIn("-s", argv)
            self.assertLessEqual(call.kwargs["timeout"], 14)

    def test_gate_and_invalid_addresses(self):
        self.assertEqual(lan.run(PEER)["status"], "load_not_authorized")
        for peer in ("172.32.0.1", "8.8.8.8", "127.0.0.1", "localhost", "::1",
                     "10.2.0.0/24", "169.254.3.4", "172.16.0.1,172.16.0.2"):
            self.assertEqual(lan.run(peer, allow_load=True)["status"], "invalid_peer")
        self.assertEqual(lan.run(PEER, 30, allow_load=True)["status"], "invalid_duration")
        self.which.return_value = None
        self.assertEqual(lan.run(PEER, allow_load=True)["status"], "iperf3_not_found")
        self.execute.assert_not_called()
        self.inspect.assert_not_called()

    def test_local_addresses_and_gateway_never_probed(self):
        for peer in (SRC, ROUTER, "10.2.0.27", "10.2.0.255", "10.2.0.0", "10.2.1.1"):
            self.assertEqual(lan.run(peer, allow_load=True)["status"], "unverified_local_path")
        self.route.side_effect = lambda ip: ("utun5", None)
        self.assertEqual(lan.run(PEER, allow_load=True)["status"], "unverified_local_path")
        self.execute.assert_not_called()

    def test_path_change_discard_and_stop(self):
        self.inspect.side_effect = [LINK, dict(LINK, speed_mbps=100)]
        out = lan.run(PEER, allow_load=True)
        self.assertEqual(out["status"], "path_changed")
        self.assertNotIn("receiver_mbps", out["upload"])
        self.execute.assert_called_once()

    def test_partial_timeout_redacted(self):
        self.execute.side_effect = [response(), lan.subprocess.TimeoutExpired(PEER, 14)]
        out = lan.run(PEER, allow_load=True)
        self.assertEqual(out["status"], "partial")
        self.assertEqual(out["download"]["status"], "timeout")
        self.assertNotIn(PEER, json.dumps(out))

    def test_invalid_client_output(self):
        for payload in (b"", b'{"error":"secret"}', b'null', b'[]'):
            self.assertEqual(lan.metrics(payload, SRC, PEER, False, 8)["status"], "unreadable_result")
        self.assertEqual(lan.metrics(response().stdout, SRC, PEER, True, 8)["status"], "unverified_flow")


if __name__ == "__main__":
    unittest.main()
