#!/usr/bin/env python3
"""Print node_exporter text from lines: RULE accept|deny COUNT. Does not call iptables."""

import sys

print("# HELP axis_firewall_packets_total Packet counters by rule id.")
print("# TYPE axis_firewall_packets_total counter")
found = False
for raw in sys.stdin:
    line = raw.strip()
    if not line or line.startswith("#"):
        continue
    rule, result, count = line.split()
    if result not in ("accept", "deny"):
        sys.exit("result must be accept or deny")
    if len(rule) < 2 or rule[0] != "F" or not rule[1:].isdigit():
        sys.exit("rule id must look like F14")
    print(f'axis_firewall_packets_total{{rule="{rule}",result="{result}"}} {int(count)}')
    found = True
if not found:
    sys.exit("no counters on stdin")
