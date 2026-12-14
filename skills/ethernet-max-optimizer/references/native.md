# Native fallback and application paths

Keep identifiers in the local session. Identify the affected host and physical adapter. Use an observed interface, gateway and known target for all placeholders. An assigned address, active link and selected route answer different questions. For a multi-port host verify the actual egress before and after each window. Preserve the VPN or proxy and report its path separately.

## Windows PowerShell

~~~powershell
Get-NetAdapter -Physical | Select-Object Name,ifIndex,Status,LinkSpeed,MediaType,PhysicalMediaType
Get-NetIPConfiguration
Find-NetRoute -RemoteIPAddress 1.1.1.1
Find-NetRoute -RemoteIPAddress 8.8.8.8
~~~

Choose the actual wired adapter's name for $adapter. Check the returned interface and next hop, then the direct route to the router. Keep raw data local.

~~~powershell
$cfg = Get-NetIPConfiguration -InterfaceAlias $adapter
$gateways = @($cfg.IPv4DefaultGateway.NextHop)
if ($gateways.Count -eq 1 -and $gateways[0]) {
    Find-NetRoute -RemoteIPAddress $gateways[0]
}
Get-NetAdapterStatistics -Name $adapter
~~~

If the selected interface is verified, run ping.exe -4 -n 120 -w 1500 for each relevant target in separate terminals during the same interval. Repeat Get-NetAdapterStatistics after the run and subtract per-field values. Treat less-than-one-millisecond readings as bounded. Record rounded values and unavailable percentiles honestly. Use Resolve-DnsName www.apple.com for a resolver check, then the normal application. Prefer a user-approved transfer with application throughput and paired ping samples for load.

## Linux

~~~sh
ip -br link
ip -4 route show default
ip -4 route get 1.1.1.1
ip -4 route get 8.8.8.8
ip -s link show dev "$dev"
ethtool "$dev"
~~~

Verify the device and set $dev before the last two commands. Confirm carrier, negotiated speed and duplex when exposed. Verify the direct route to the gateway. Only for targets whose normal route uses the verified wired device, run parallel ping -n -I "$dev" -c 120 -i 0.25 -W 2 "$target" commands and repeat the counter reading. getent ahostsv4 www.apple.com checks system name service. Missing privileges or tools leave the corresponding measurement unknown.

## macOS manual and IPv6

Use networksetup -listallhardwareports, ifconfig "$dev", route -n get default, route -n get -ifscope "$dev" default, route -n get "$target" and netstat -ibdn -I "$dev". Check that physical media and route match. For a verified IPv4 path use ping -n -b "$dev" -S "$source" -c 120 -i 0.25 "$target". On a VLAN, bridge or bond identify the underlying physical members before attributing an error.

If the app uses IPv6, verify A and AAAA replies and routes to the same service. Use route -n get -inet6 "$destination" on macOS, ip -6 route get "$destination" on Linux or Find-NetRoute on Windows. Compare the native client over each enabled family, retaining normal proxy policy. Check scoped link-local gateways carefully. A successful IPv4 baseline leaves IPv6 untested.

## Remote work

Identify which end sends the screen stream. Match app statistics to the same minute on both ends, including relay/direct status, connection type, send bitrate, frame loss, encode/decode delay and render latency. Compare a static view and the same moving scene. A local-gateway or generic internet echo cannot measure the entire remote-control round trip. Keep local and remote baselines separate.
