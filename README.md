# Ethernet MAX Optimizer

Find out which part of a wired network is slowing down a remote session, a game or a file transfer. Ethernet MAX measures responsiveness and throughput separately, so an impressive speed result cannot hide delays under load.

**中文用法**　安装后对助手说「用 $ethernet-max-optimizer 检查我的有线网络，重点看远控卡顿、突发丢包和上下行吞吐量。先做轻载检查，保留当前网络设置。」

## Install

```sh
npx skills add m1nga/ethernet-max-optimizer
```

The [skill](skills/ethernet-max-optimizer/SKILL.md) includes a macOS IPv4 collector written in Python 3.9+ using the standard library and system tools. The [native workflow](skills/ethernet-max-optimizer/references/native.md) covers Windows, Linux, IPv6 and unusual topologies. Use the companion [Wi-Fi MAX Optimizer](https://github.com/m1nga/wifi-max-optimizer) for wireless coverage and radio issues.

## Run a baseline

From the repository root on the affected Mac, choose one of the following.

```sh
cd skills/ethernet-max-optimizer
python3 -B scripts/measure.py
```

| Goal | Command from the skill directory |
|---|---|
| Check cable-side latency without public traffic | `python3 -B scripts/measure.py --local-only` |
| Catch intermittent spikes over about five minutes | `python3 -B scripts/measure.py --rounds 10` |
| Analyze a saved reading offline | `python3 -B scripts/assess.py SESSION.json` |
| Compare two matched sessions offline | `python3 -B scripts/compare.py BEFORE.json AFTER.json` |

The collector verifies the selected Ethernet adapter, negotiated link, gateway and actual IPv4 routes. It measures the gateway, Cloudflare and Google concurrently, records counter changes per window, and times system lookups and two small HTTPS HEAD requests. It withholds public tests on non-default Ethernet or when it detects a tunnel, proxy or uncertain path. Use `--local-only` for a network that must stay offline.

JSON goes to standard output. Redirect it to a new file **outside the repository** to retain a baseline. Exit 2 can carry useful partial results. Read the status and reasons. Reports omit host addresses and device identifiers. The test endpoints still receive the traffic necessary for the requested checks.

## Test performance under load

Large transfers can consume gigabytes and interfere with remote sessions. Run only when appropriate. The optional Apple test checks each direction separately and samples latency during the test process. The optional LAN client requires a known, approved iperf3 server on the same private Ethernet subnet.

```sh
python3 -B scripts/measure.py --load both --seconds 10
```

For a specific throughput requirement, use `--min-download` and `--min-upload` in Mbps when running **assess.py**. Set `--load-budget` in milliseconds to change the tolerated p95 increase. Without a rate target the result reports observed throughput without grading it. The [decision guide](skills/ethernet-max-optimizer/references/decision-guide.md) covers measurement limits, LAN tests, reversible interventions and retesting.

**Example** — A remote desktop stalls while another app downloads files. If both internet paths show missing echoes while gateway latency and error counters stay steady, compare the same remote session with the downloader paused and then rate-limited. Check actual frame loss and file transfer speed. A short echo test alone cannot prove application loss or identify the responsible device.

## Validate offline

```sh
python3 -B -m unittest discover -s tests
```

Tests use synthetic observations and mocked system calls. The collector never changes network settings, starts a server or installs software.
