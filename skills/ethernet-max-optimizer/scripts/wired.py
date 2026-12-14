"""Read-only macOS Ethernet discovery. Keep addresses and absolute counters local."""
import ipaddress
import math
import os
import re
import subprocess


_NIC = re.compile(r"en[0-9]+")
_WIRELESS = re.compile(r"wi[ -]?fi|wireless|wlan|airport|802\.11|无线", re.I)
_WIRED = re.compile(r"ethernet|\blan\b|以太网|有線|有线", re.I)
_BASE = re.compile(r"\b(\d+(?:\.\d+)?)\s*([gm]?)base[-_]?[a-z0-9]+", re.I)
_FIELDS = {"Ipkts": "rx_packets", "Opkts": "tx_packets", "Ierrs": "rx_errors",
           "Oerrs": "tx_errors", "Ibytes": "rx_bytes", "Obytes": "tx_bytes",
           "Coll": "collisions", "Drop": "drops"}


def _read(*args):
    try:
        result = subprocess.run(args, capture_output=True, text=True, errors="replace",
                                timeout=4, env=dict(os.environ, LC_ALL="C"))
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _ipv4(value):
    try:
        ip = ipaddress.IPv4Address(value)
    except ValueError:
        return None
    if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local or ip.is_reserved:
        return None
    return str(ip)


def route_to(ip, interface=None):
    """Return route interface and next hop, or (None, None) for unavailable routes."""
    if ip != "default" and not _ipv4(ip):
        return None, None
    if interface is not None and not _NIC.fullmatch(interface):
        return None, None
    scope = ["-ifscope", interface] if interface else []
    output = _read("/sbin/route", "-n", "get", *scope, ip)
    if re.search(r"\b(?:REJECT|BLACKHOLE)\b", output):
        return None, None
    fields = dict(re.findall(r"^\s*(interface|gateway):\s*(\S+)", output, re.M))
    dev, hop = fields.get("interface"), fields.get("gateway")
    if interface and dev != interface:
        return None, None
    # A direct route can show a link-layer peer in place of a gateway.
    if hop and (hop.startswith("link#") or re.fullmatch(r"(?:[\da-f]{1,2}:){5}[\da-f]{1,2}", hop, re.I)):
        hop = None
    return dev, hop


def read_counters(interface):
    """Use the link row once. IP rows repeat byte counts and mask errors with '-'."""
    if not _NIC.fullmatch(interface or ""):
        return {}
    lines = _read("/usr/sbin/netstat", "-ibdn", "-I", interface).splitlines()
    header = lines[0].split() if lines else []
    if "Ipkts" not in header:
        return {}
    columns = header[header.index("Ipkts"):]
    for line in lines[1:]:
        row = line.split()
        if (len(row) >= 3 + len(columns) and row[0].rstrip("*") == interface
                and row[2].startswith("<Link#")):
            values = zip(columns, row[-len(columns):])
            return {_FIELDS[name]: int(value) for name, value in values
                    if name in _FIELDS and value.isdecimal()}
    return {}


def deltas(before, after, elapsed_s):
    """Never interpret a reset, wrap or missing field as zero new errors."""
    result = dict.fromkeys([*_FIELDS.values(), "rx_mbps", "tx_mbps"])
    if not isinstance(elapsed_s, (float, int)) or not math.isfinite(elapsed_s) or elapsed_s <= 0:
        return dict(result, status="invalid_interval")
    for field in _FIELDS.values():
        a, b = before.get(field), after.get(field)
        if a is None or b is None:
            continue
        if b < a:
            return dict.fromkeys(result) | {"status": "reset"}
        result[field] = b - a
    for side in ("rx", "tx"):
        count = result[side + "_bytes"]
        if count is not None:
            result[side + "_mbps"] = round(8 * count / (elapsed_s * 1e6), 6)
    available = sum(value is not None for value in result.values())
    result["status"] = "ok" if available == len(result) else "partial" if available else "unavailable"
    return result


def _link_info(text):
    media = re.search(r"^\s*media:[ \t]*(.*)$", text, re.M)
    actual = media[1].split("(")[-1] if media else ""
    speed = _BASE.search(actual)
    duplex = re.search(r"\b(full|half)[- ]duplex\b", actual, re.I)
    mtu = re.search(r"\bmtu\s+(\d+)", text)
    status = re.search(r"^\s*status:\s*(active|inactive)\s*$", text, re.M)
    return {
        "active": status[1] == "active" if status else None,
        "speed_mbps": int(float(speed[1]) * (1000 if speed[2].lower() == "g" else 1)) if speed else None,
        "duplex": duplex[1].lower() if duplex else None,
        "mtu": int(mtu[1]) if mtu else None,
    }


def _ports():
    listing = _read("/usr/sbin/networksetup", "-listallhardwareports")
    return {device: label for label, device in
            re.findall(r"^Hardware Port: (.+)\nDevice: (en[0-9]+)\s*$", listing, re.M)}


def _inventory(ports):
    candidates = {}
    for device, label in ports.items():
        if _WIRELESS.search(label) or re.search(r"iphone|ipad|tether|bluetooth|bridge", label, re.I):
            continue
        info = _link_info(_read("/sbin/ifconfig", device))
        # Chipset-only USB labels require affirmative wired PHY evidence.
        if _WIRED.search(label) or info["speed_mbps"] is not None:
            candidates[device] = info
    return candidates


def inspect_link(requested=None):
    """Inspect a physical Ethernet route. A local path can exist under a VPN.

    Only use a non-default interface for its own verified gateway. Confirm actual
    unscoped target routes separately before any internet traffic.
    """
    default, primary_gateway = route_to("default")
    ports = _ports()
    candidates = _inventory(ports)
    active = [name for name in candidates if candidates[name]["active"]]
    proxies = _read("/usr/sbin/scutil", "--proxy")
    enabled = re.findall(r"^\s*(HTTP|HTTPS|SOCKS|ProxyAutoConfig|ProxyAutoDiscovery)Enable\s*:\s*1\s*$",
                         proxies, re.M)
    kind = "other" if default else "unknown"
    if default in candidates:
        kind = "ethernet"
    elif _WIRELESS.search(ports.get(default, "")):
        kind = "wifi"
    elif re.match(r"^(utun|tun|ppp|ipsec|tap|gif)\d+$", default or ""):
        kind = "tunnel"
    link = dict(interface=None, default_interface=default, default_kind=kind, is_default=False,
                ipv4=None, gateway=None, active=None, speed_mbps=None, duplex=None, mtu=None,
                proxy_modes=sorted(set(enabled)), proxy_known="<dictionary>" in proxies, counters={})
    if requested is not None:
        if requested not in candidates:
            return dict(link, status="unverified_ethernet")
        dev = requested
    elif default in active:
        dev = default
    elif len(active) == 1:
        dev = active[0]
    elif active:
        return dict(link, status="ambiguous_ethernet")
    elif not candidates:
        return dict(link, status="ethernet_not_found")
    elif any(info["active"] is None for info in candidates.values()):
        return dict(link, status="unverified_ethernet")
    else:
        return dict(link, status="inactive", active=False)
    link.update(candidates[dev], interface=dev, is_default=dev == default)
    if link["active"] is None:
        return dict(link, status="unverified_ethernet")
    if not link["active"]:
        return dict(link, status="inactive")
    link["ipv4"] = _ipv4(_read("/usr/sbin/ipconfig", "getifaddr", dev).strip())
    if not link["ipv4"]:
        return dict(link, status="no_usable_ipv4")
    scoped_dev, router = route_to("default", dev)
    if scoped_dev != dev or not _ipv4(router) or router == link["ipv4"]:
        return dict(link, status="no_scoped_gateway")
    if link["is_default"] and router != primary_gateway:
        return dict(link, status="gateway_changed")
    if route_to(router, dev) != (dev, None):
        return dict(link, status="gateway_not_direct")
    link.update(status="ready", gateway=router, counters=read_counters(dev))
    return link


def public_link(link):
    return {key: link.get(key) for key in ("status", "active", "default_kind", "is_default",
                                           "speed_mbps", "duplex", "mtu", "proxy_modes", "proxy_known")}
