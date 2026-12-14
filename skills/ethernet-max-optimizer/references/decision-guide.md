# Measurement and decision guide

## Dual objective

Give two independent verdicts, **responsiveness** and **capacity**, each with measured, inconclusive or untested evidence. A quiet low-latency run cannot pass the capacity check. A fast download cannot pass the responsiveness check. Use the user's limits when supplied. For precision work agree on a maximum delay, tolerable loss, minimum sustained rate **per direction**, and the actual peer or service. Keep WAN, LAN and application ceilings distinct.

### Evaluate a saved file offline

~~~sh
python3 -B scripts/assess.py SESSION.json
~~~

Optionally set --min-download and --min-upload in Mbps and --load-budget in ms for a user-defined acceptable rise in p95. Leave a missing throughput minimum unspecified. A result of measured_without_target preserves the rate without inventing a pass. Both directions and the unloaded reference must meet their budgets to pass the combined screen. Check application and HTTP evidence separately, including any skipped tests. The session status describes collection, not network quality.

### Reading a baseline

- macOS runs simultaneous IPv4 echoes bound to the interface and source, every 250 ms per path. The default is 120 requests per path. Three windows provide three separate observations. Recheck the physical route, gateway, link and proxy policy at window boundaries. Transient changes inside a window can escape detection. Window times are UTC. A peak's approximate offset in seconds is peak_seq × 0.25, subject to scheduling.
- Count received packets against transmitted packets. A missing summary leaves loss unknown. Late echoes counted but omitted by macOS make timing coverage incomplete. The longest loss run counts consecutive missing sequence numbers within one window. Do not join windows. An unresponsive ICMP target can still serve HTTPS.
- p95 and p99 use nearest rank. Report p99 only at 100+ timed replies, ideally more. The adjacent delta is p95 of absolute RTT changes between successive replied sequence numbers. This gauges instability and does not measure one-way or RTP jitter. Never average percentiles and label the result as a pooled p99.
- The default high-sensitivity warnings are adjustable screening choices. Gateway p95 above 2 ms, external p95 minus median above 5 ms, any peak more than 20 ms above median, and any observed loss or new interface errors deserve a reproducing test. Use --gateway-budget, --spread-budget and --spike-budget in ms. Geography matters for absolute WAN delay. No universal SLA is implied. With fewer than 20 replies the collector withholds tail warnings.
- Compare new RX/TX errors, collisions and output drops in the measured window. Resets or unsupported counters are unknown. These host counters do not identify a damaged cable or expose all switch errors. Average interface traffic includes the probes and other apps. Warnings start at the smaller of 10 Mbps and 5% of negotiated rate, a conservative test guard. Other clients and microbursts can be invisible.
- System DNS timing may include a cache hit. A single IPv4 HTTPS HEAD uses the returned address, validates TLS and records cumulative TCP, TLS, first-byte and total times from curl start, excluding the separate DNS lookup. An HTTP error still proves a response arrived. Retest a slow site with the normal client before blaming DNS. System or app proxies, VPNs, IPv6, CDN selection and relays can all change the actual path.

## Controlled load

Run only for a requested or approved traffic test on an appropriate link. Saturation can degrade calls, gaming and remote control, incur charges and move gigabytes. At a constant 1 Gbps, 10 seconds would transfer about 1.25 GB per direction before overhead. The durations are tool targets, not byte limits. Defer during a live session that must remain uninterrupted. Keep individual tests separate and stop on errors or access deterioration.

**Internet test on macOS**

~~~sh
python3 -B scripts/measure.py --load both --seconds 10
~~~

Choose upload or download in place of both if only one leg matters. Each invocation takes an unloaded reference, checks whether the link is selected and unrestricted, and requests separate Apple networkQuality tests on that interface. The cost check uses macOS Network.framework via Swift. An unknown cost, tunnel, proxy, route mismatch or busy adapter can defer load. Do not override the guard. Missing Apple measurements remain missing.

1. Report per-direction Mbps, RPM (higher means more responses per minute), idle RTT and duration. RPM and ICMP latency use different methods. Keep them separate.
2. Compare gateway and both public p95 values during the Apple process against their own reference. These windows include startup and calibration. Observation stops when the transfer tool exits. A last outstanding echo may still be in flight. Report counts, repeat borderline results and avoid translating missing ICMP replies to application loss. For confirmed complete legs the script reports p95 increases where at least 20 replies were timed in both windows. A rise above 10 ms is a useful investigation trigger for a latency-sensitive user, not proof of queue location. Note any simultaneous increase in loss or interface errors.
3. Confirm a suspected queue by reproducing the actual task with and without competing transfer. If both distant paths slow only during upload and the gateway stays flat, prioritize the upload queue. For a single slow test service compare another suitable service before proposing a network-wide change.

**LAN test on macOS**

Use only an explicitly designated, already running [iperf3](https://software.es.net/iperf/invoking.html) server on another capable wired machine on the same private IPv4 subnet. The optional client must be available in a standard Homebrew or MacPorts bin directory. Keep the peer private. No peer discovery, listener setup or software installation is part of a check.

~~~sh
python3 -B scripts/lan.py --peer "$APPROVED_LAN_IPV4" --seconds 8 --allow-load
~~~

This client uploads and then runs a reverse download over a single TCP stream to port 5201. It checks the direct route and source, and reports receiver goodput, sender retransmissions if present and counter deltas. A test peer, USB bus, CPU or switch uplink can cap the result. Compare real file transfers separately, with attention to storage, protocol overhead and encryption. Convert MB/s to Mbps by multiplying by eight. Record which unit the file tool actually used. Without a suitable peer leave LAN capacity untested.

## Interventions

Use the smallest relevant row. Establish the previous state and a way to restore it. If a change could drop remote control, arrange a local helper or verified independent access first.

| Repeated evidence | First comparison or reversible intervention | Success check |
|---|---|---|
| Rate below both ports' capability, new errors or link flaps | Inspect both ends' auto-negotiation and port counters. Swap only the patch cable for a known-good one. If unchanged, restore it before trying a different switch port with equivalent configuration. | Stable expected negotiation, no new errors, improved two-way LAN goodput. |
| Good speed but gateway and both external paths spike together | Compare a wired peer with the gateway. Correlate host CPU, adapter/dock traffic and switch uplink use. Try a direct port during an approved window. | Lower p95 and fewer spikes at the same application load without new loss. |
| Gateway alone responds poorly, data and other targets stay stable | Compare real transfers and a trusted wired peer. The router may deprioritize echo replies. | Withhold hardware diagnosis until a forwarded flow is affected. |
| LAN fast, gateway steady, both public paths degrade only during uploads | First cap the competing app slightly below the repeatedly measured sustainable upload rate. Restore the previous limit after comparison. Consider router [active queue management](https://www.rfc-editor.org/rfc/rfc7567.html) only with owner authorization and adequate router CPU. | Lower excess latency and fewer stalls while maintaining the agreed upload floor. |
| One remote application stalls despite healthy controls | Compare the app's direct/relay state, actual peer location, frame loss, codec load, bitrate and decoding time. Temporarily lower one stream-rate setting if authorized. | Better frame delivery during the same scene without unacceptable quality loss. |
| Large transfers fail but small requests work | Compare the same service using the normal application path and check documented tunnel overhead and end-to-end MTU support. | Reproducible completion of the failing transfer, with unchanged unrelated services. |

Avoid forcing duplex, jumbo frames, alternate DNS or arbitrary kernel tuning without a matching failure and a recovery plan. For changes to a shared router preserve voice, IPTV, VLANs, guest isolation and dependent devices. Compare repeated A/B runs under comparable traffic. The offline comparison uses medians of per-window time statistics, worst peak and burst, aggregate packet loss and summed error deltas. Positive deltas are after minus before. A new endpoint or load mix can explain a difference. Either objective can veto an otherwise promising adjustment.
