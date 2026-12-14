---
name: ethernet-max-optimizer
description: Diagnose and optimize wired Ethernet on the affected computer. Use for Ethernet MAX, 网线优化、有线网络检查、网口降速、远控或游戏卡顿、满载延迟、NAS 慢, USB/LAN adapters, high jitter, intermittent packet loss and upload stalls. Isolate link, LAN, internet and application limits. For radio coverage and channel selection use Wi-Fi diagnostics.
---

# Ethernet MAX Optimizer

Answer in the user's language. Start from the device and application that experience the symptom. Give equal weight to responsiveness and sustained goodput. Report a separate verdict for each. Distinguish observations, hypotheses and what would disprove them. Never infer a target rate from the device model or assume the subscription matches the LAN port.

If given a saved reading to interpret offline, skip collection. Run **scripts/assess.py SESSION.json** with Python 3, check the original service and window details, and use the [decision guide](references/decision-guide.md) to explain the result. Leave missing measurements untested.

## Measure the right connection

1. Establish the execution host, physical port, route, test time and whether remote access depends on this link. A cloud runner measures itself. If running elsewhere, use the [native guide](references/native.md) on the affected client. Apply the same guide for Windows, Linux, IPv6, VLANs, bonds, virtual bridges or unsupported macOS links.
2. On macOS with Python 3.9+ run the collector from this skill's directory. Use a fresh working directory outside the package for saved measurements. The default is a read-only IPv4 check, about 30 seconds plus web probes. Use the full three-window baseline for demanding connections or intermittent stalls. An ordinary check never needs a sustained transfer or a network setting change.

~~~sh
python3 -B scripts/measure.py
python3 -B scripts/measure.py --rounds 3
~~~

3. For a short triage choose only one command, e.g. add `--samples 20`. For isolated LANs use `--local-only`. If several wired ports are active, verify the device with networksetup and select it with `--interface enX`. An unverified interface, changed route, hidden counters, interrupted run or missing replies are findings. Read the JSON even on exit 2 (partial/skipped) or 130 (interrupted). Keep VPN, proxy, filters and service order intact. If external probes were withheld, test the affected application over its normal route. A gateway-only result says nothing about internet quality.
4. Read [measurement and decision guide](references/decision-guide.md) to interpret warning budgets, latency tails, bursts, errors, directional load and application timings. For sporadic issues use a bounded series such as `--samples 120 --rounds 10` during symptoms. Give each window's local time, compare trouble and quiet windows, and note cross-traffic. Never extrapolate a quiet interval to the whole day.

## Select the next test by symptom

- **Remote desktop, gaming, calls.** Compare the timestamp of a freeze with gateway and both public paths, then the app's actual peer route, relay state, encode/decode times and frame loss. Use the application's own telemetry where available. Two responsive public targets do not clear a remote route.
- **Slow transfers or a downgraded port.** Establish both ends' expected rate, port negotiation, duplex, counter changes and uplink topology. Use [the LAN and WAN tests](references/decision-guide.md#controlled-load) to separate Ethernet goodput from storage, internet capacity and queuing.
- **Slow page starts.** Compare system lookup, TCP, TLS and first byte on the same service and a healthy control. Confirm isolated HTTP errors or timeouts with a normal user-visible request. Keep application proxy and DNS behavior distinct.
- **High requirements.** Ask for a numeric budget only if it changes a decision. Treat built-in warnings as screening preferences. If both LAN and WAN look clean, verify the real task before recommending any adjustment.

## Optimize with a controlled comparison

Use [the intervention table](references/decision-guide.md#interventions). Choose the smallest action supported by measurements. For an authorized change, capture the previous value privately, identify affected devices, provide a recovery path, define a success threshold, change one variable and rerun the same test and actual task. Keep the original settings when there is no measured benefit. Have the owner sign into device management privately. Never sever the only remote control path to test a theory.

Use **scripts/assess.py** for individual saved sessions and **scripts/compare.py** for paired runs. Save the two JSON outputs outside the skill and run `python3 -B scripts/compare.py BEFORE.json AFTER.json`. Confirm device, port, gateway, provider, application endpoint, tunnel, traffic and sample plan independently. Redacted files cannot establish path identity. If settings or workload changed unexpectedly, show the observations separately. Roll back a regression within the agreed scope and confirm reachability.

## Return a decision

Lead with the strongest actionable observation. Include the measurement period, negotiated rate and duplex, path and sample count, loss, median, p95, p99 when supported, maximum, error deltas and any actual throughput. State which requested checks were skipped and why. Describe one next comparison, who could disconnect and how success would be judged. List changes actually made, if any. Keep SSIDs, addresses, peer names, device identifiers, credentials and raw logs out of reports and repositories.
