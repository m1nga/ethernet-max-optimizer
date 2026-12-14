"""Synthetic macOS command output. The tests never access network devices."""
import json
import pathlib
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "skills" / "ethernet-max-optimizer" / "scripts"))
import wired


def config(media, status="active"):
    return f"en0: flags=0<UP> mtu 1500\n\tmedia: {media}\n\tstatus: {status}\n"


class Mac:
    def __init__(self):
        self.ports = {"en0": "Wi-Fi", "en1": "USB 10/100/1G/2.5G LAN",
                      "en2": "Ethernet Adapter (en2)", "en3": "iPhone USB"}
        self.details = {
            "en0": config("autoselect"), "en1": config("autoselect (2500baseT <full-duplex>)"),
            "en2": config("none", "inactive"), "en3": config("1000baseT"),
        }
        self.ip = "192.0.2.55"
        self.gateway = "192.0.2.1"
        self.default = "en1"
        self.hop = ""
        self.proxy = "<dictionary> {\n  HTTPEnable : 0\n}"

    def __call__(self, program, *args):
        if program == "/usr/sbin/networksetup":
            return "".join(f"Hardware Port: {label}\nDevice: {name}\nEthernet Address: masked\n"
                           for name, label in self.ports.items())
        if program == "/sbin/ifconfig":
            return self.details[args[0]]
        if program == "/usr/sbin/ipconfig":
            return self.ip
        if program == "/sbin/route":
            dev = args[-2] if "-ifscope" in args else self.default
            via = self.gateway if args[-1] == "default" else self.hop
            return f"  interface: {dev}\n" + (f"  gateway: {via}\n" if via else "")
        if program == "/usr/sbin/scutil":
            return self.proxy
        if program == "/usr/sbin/netstat":
            return ""
        raise AssertionError(program)


class LinkTests(unittest.TestCase):
    def setUp(self):
        self.mac = Mac()
        reader = patch.object(wired, "_read", side_effect=self.mac)
        reader.start()
        self.addCleanup(reader.stop)

    def test_default_usb_and_public_projection(self):
        state = wired.inspect_link()
        self.assertEqual(state["status"], "ready")
        self.assertEqual(state["interface"], "en1")
        self.assertEqual(state["speed_mbps"], 2500)
        self.assertEqual(state["duplex"], "full")
        self.assertEqual(state["mtu"], 1500)
        self.assertTrue(state["is_default"])
        self.assertTrue(state["proxy_known"])
        for private in (self.mac.ip, self.mac.gateway, "en1", "counters"):
            self.assertNotIn(private, json.dumps(wired.public_link(state)))

    def test_chipset_name_actual_speed_and_half_duplex(self):
        self.mac.ports["en1"] = "AX88179A"
        self.mac.details["en1"] = config("1000baseT <full-duplex> (100baseTX <half-duplex>)")
        state = wired.inspect_link("en1")
        self.assertEqual(state["speed_mbps"], 100)
        self.assertEqual(state["duplex"], "half")
        for media, mbps in [("10Gbase-SR", 10000), ("2.5GBase-T", 2500), ("autoselect", None)]:
            self.assertEqual(wired._link_info(config(media))["speed_mbps"], mbps)

    def test_non_ethernet_or_inactive_adapter(self):
        for name in ("en0", "en3", "utun0", "en1;foo", "en99"):
            self.assertEqual(wired.inspect_link(name)["status"], "unverified_ethernet")
        self.assertEqual(wired.inspect_link("en2")["status"], "inactive")
        self.mac.ports.pop("en1")
        self.assertEqual(wired.inspect_link()["status"], "inactive")
        self.mac.ports.pop("en2")
        self.assertEqual(wired.inspect_link()["status"], "ethernet_not_found")

    def test_unknown_status_does_not_claim_link_is_down(self):
        self.mac.details["en1"] = ""
        self.assertEqual(wired.inspect_link()["status"], "unverified_ethernet")
        self.assertIsNone(wired.inspect_link("en1")["active"])

    def test_dual_active_nics_and_tunnel(self):
        self.mac.details["en2"] = config("1000baseT")
        self.assertEqual(wired.inspect_link()["interface"], "en1")
        self.mac.default = "utun6"
        self.assertEqual(wired.inspect_link()["status"], "ambiguous_ethernet")
        local = wired.inspect_link("en2")
        self.assertEqual(local["default_kind"], "tunnel")
        self.assertFalse(local["is_default"])
        self.assertEqual(local["status"], "ready")
        self.mac.default = "en0"
        self.mac.details["en1"] = config("none", "inactive")
        local = wired.inspect_link()
        self.assertEqual(local["default_kind"], "wifi")
        self.assertFalse(local["is_default"])

    def test_gateway_must_be_direct_and_distinct(self):
        self.mac.hop = "192.0.2.9"
        self.assertEqual(wired.inspect_link()["status"], "gateway_not_direct")
        self.mac.hop = "link#11"
        self.assertEqual(wired.inspect_link()["status"], "ready")
        self.mac.gateway = self.mac.ip
        self.assertEqual(wired.inspect_link()["status"], "no_scoped_gateway")
        self.mac.gateway = ""
        self.assertEqual(wired.inspect_link()["status"], "no_scoped_gateway")
        self.mac.ip = "169.254.1.1"
        self.assertEqual(wired.inspect_link()["status"], "no_usable_ipv4")

    def test_unknown_and_enabled_proxies(self):
        self.mac.proxy = ""
        self.assertFalse(wired.inspect_link()["proxy_known"])
        self.mac.proxy = "<dictionary> {\n ProxyAutoConfigEnable : 1\n HTTPSEnable : 1\n SOCKSEnable : 0\n}"
        self.assertEqual(wired.inspect_link()["proxy_modes"], ["HTTPS", "ProxyAutoConfig"])

    def test_route_scope_mismatch_and_blackhole(self):
        for output in ("interface: en2\n", "interface: en1\nflags: <UP,BLACKHOLE>\n", ""):
            with patch.object(wired, "_read", return_value=output):
                self.assertEqual(wired.route_to("192.0.2.1", "en1"), (None, None))


class CountersTests(unittest.TestCase):
    def test_only_link_row_counts(self):
        sample = ("Name Mtu Network Address Ipkts Ierrs Ibytes Opkts Oerrs Obytes Coll Drop\n"
                  "en0 1500 <Link#1> id 50 0 50 60 0 60 0 0\n"
                  "en1 1500 <Link#2> id 400 1 9000000001 330 4 5000 0 2\n"
                  "en1 1500 192.0.2 192.0.2.55 400 - 12 330 - 5000 - -\n")
        with patch.object(wired, "_read", return_value=sample):
            start = wired.read_counters("en1")
            self.assertEqual(start["rx_bytes"], 9000000001)
            self.assertEqual(start["tx_errors"], 4)
            self.assertEqual(start["drops"], 2)
            self.assertEqual(wired.read_counters("en7"), {})
        end = dict(start, rx_bytes=9002000001, tx_bytes=1005000, tx_errors=7)
        data = wired.deltas(start, end, 2)
        self.assertEqual(data["status"], "ok")
        self.assertEqual((data["rx_mbps"], data["tx_mbps"]), (8, 4))
        self.assertEqual(data["tx_errors"], 3)
        self.assertEqual(data["drops"], 0)

    def test_missing_and_reset_data_are_unknown(self):
        start = {"rx_bytes": 250, "rx_errors": 2}
        result = wired.deltas(start, {"rx_bytes": 300}, 1)
        self.assertEqual(result["status"], "partial")
        self.assertIsNone(result["rx_errors"])
        reset = wired.deltas(start, {"rx_bytes": 15, "rx_errors": 4}, 1)
        self.assertEqual(reset["status"], "reset")
        self.assertIsNone(reset["rx_mbps"])
        self.assertIsNone(reset["rx_errors"])
        self.assertEqual(wired.deltas({}, {}, 2)["status"], "unavailable")
        self.assertEqual(wired.deltas({}, {}, 0)["status"], "invalid_interval")


if __name__ == "__main__":
    unittest.main()
