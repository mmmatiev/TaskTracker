"""Render (do not apply) a scoped iptables-restore file for the Linux test host."""

import argparse
from ipaddress import IPv4Interface
import json
from pathlib import Path
import subprocess

FLOWS = [
    ("edge", "web", 8443),
    ("edge", "mcp", 8444),
    ("edge", "core", 8445),
    ("mcp", "core", 8446),
    ("core", "postgres", 5432),
    ("core", "redis", 6379),
    ("core", "rabbitmq", 5671),
    ("worker", "rabbitmq", 5671),
]


def inspect_networks():
    ids = subprocess.check_output(
        ["docker", "compose", "ps", "-q"], cwd=Path(__file__).parent, text=True
    ).split()
    if len(ids) != 8:
        raise SystemExit("Start the eight services first.")
    networks = {}
    for c in json.loads(subprocess.check_output(["docker", "inspect", *ids])):
        service = c["Config"]["Labels"]["com.docker.compose.service"]
        for name, cfg in c["NetworkSettings"]["Networks"].items():
            if cfg["GlobalIPv6Address"]:
                raise SystemExit("IPv6 enabled. Do not apply IPv4-only rules.")
            addr = IPv4Interface(f"{cfg['IPAddress']}/{cfg['IPPrefixLen']}")
            networks.setdefault(name, {})[service] = addr
    return networks


def rules(networks, remove=False):
    chains = {"DOCKER-USER": "AV2-FWD", "OUTPUT": "AV2-OUT", "INPUT": "AV2-IN"}
    print("*filter")
    if remove:
        for parent, chain in chains.items():
            print(f"-D {parent} -j {chain}")
            print(f"-F {chain}")
            print(f"-X {chain}")
    else:
        pairs = {frozenset(members): members for members in networks.values()}
        if len(networks) != 9 or set(pairs) != {frozenset([a, b]) for a, b, _ in FLOWS} | {
            frozenset(["edge"])
        }:
            raise SystemExit("Unexpected topology")
        for parent, chain in chains.items():
            print(f"-N {chain}")
            print(f"-I {parent} 1 -j {chain}")
            print(f"-A {chain} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN")
        for source, target, port in FLOWS:
            members = pairs[frozenset([source, target])]
            print(
                f"-A AV2-FWD -s {members[source].ip} -d {members[target].ip} -p tcp --dport {port} -j RETURN"
            )
        # F01 is loopback-only. Permit local DNAT and the Docker userland proxy.
        edge = pairs[frozenset(["edge"])]["edge"].ip
        print(f"-A AV2-OUT -d {edge} -p tcp --dport 443 -j RETURN")
        for members in networks.values():
            subnet = next(iter(members.values())).network
            print(f"-A AV2-FWD -s {subnet} -j DROP")
            print(f"-A AV2-FWD -d {subnet} -j DROP")
            print(f"-A AV2-IN -s {subnet} -j DROP")
            print(f"-A AV2-OUT -d {subnet} -j DROP")
    print("COMMIT")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--remove", action="store_true", help="render removal of AV2 chains")
    options = parser.parse_args()
    rules({} if options.remove else inspect_networks(), options.remove)
