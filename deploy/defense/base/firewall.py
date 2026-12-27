#!/usr/bin/env python3
"""Правила только для сетей проекта axis-defense.

Не меняет политику INPUT, OUTPUT и FORWARD. Не пишет правил для порта 22.
Цепочки только AVD-IN, AVD-OUT и AVD-FWD. Daily и чужие сети не входят в DROP.
Прокси и узлы HA здесь не добавляются: если их контейнеры есть в axis-defense,
разрешения строятся по фактическим адресам уже запущенных сервисов.

  python3 deploy/defense/base/firewall.py --sample
  python3 deploy/defense/base/firewall.py --render
  sudo python3 deploy/defense/base/firewall.py --demo
  sudo python3 deploy/defense/base/firewall.py --remove
"""

import json
import subprocess
import sys
from ipaddress import IPv4Interface, IPv4Network
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2]
PROJECT = "axis-defense"
CHAINS = {"DOCKER-USER": "AVD-FWD", "OUTPUT": "AVD-OUT", "INPUT": "AVD-IN"}
PREFIX = PROJECT + "_"

FLOWS = [
    ("edge", "web", 8443, "AVD-F02"),
    ("edge", "mcp", 8444, "AVD-F02"),
    ("edge", "haproxy", 8445, "AVD-F03"),
    ("edge", "core", 8445, "AVD-F03"),
    ("mcp", "core", 8446, "AVD-F04"),
    ("mcp", "haproxy", 8446, "AVD-F04"),
    ("haproxy", "core", 8446, "AVD-F05"),
    ("haproxy", "core", 8445, "AVD-F05"),
    ("core", "postgres", 5432, "AVD-F07"),
    ("core", "redis", 6379, "AVD-F11"),
    ("core", "rabbitmq", 5671, "AVD-F12"),
    ("worker", "rabbitmq", 5671, "AVD-F12"),
]


def compose(*args, check=True):
    result = subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            PROJECT,
            "-f",
            "compose.yaml",
            "-f",
            "defense/base/compose.yaml",
            *args,
        ],
        cwd=DEPLOY,
        text=True,
        capture_output=True,
        check=False,
    )
    if check and result.returncode != 0:
        raise SystemExit(result.stderr.strip() or "compose не выполнен")
    return result


def iptables(*args, check=True):
    result = subprocess.run(
        ["iptables", "-w", "5", *args], text=True, capture_output=True, check=False
    )
    if check and result.returncode != 0:
        raise SystemExit(result.stderr.strip() or "iptables не выполнен")
    return result


def sample():
    print("*filter")
    print("# Образец. Адреса фиктивные, правила не применяются.")
    for chain in CHAINS.values():
        print(f"-N {chain}")
        print(f"-A {chain} -p tcp --dport 22 -j RETURN")
        print(f"-A {chain} -p tcp --sport 22 -j RETURN")
        print(f"-A {chain} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN")
    print("-A AVD-OUT -d 10.90.0.2 -p tcp --dport 443 -m comment --comment AVD-F01 -j RETURN")
    print(
        "-A AVD-FWD -s 10.90.1.2 -d 10.90.1.3 -p tcp --dport 5432 "
        "-m comment --comment AVD-F07 -j RETURN"
    )
    print(
        "-A AVD-FWD -s 10.90.2.2 -d 10.90.1.3 -p tcp --dport 5432 "
        "-m comment --comment AVD-F22 -j DROP"
    )
    print("-A AVD-FWD -s 10.90.0.0/24 -m comment --comment AVD-F23 -j DROP")
    print("-A AVD-FWD -d 10.90.0.0/24 -m comment --comment AVD-F23 -j DROP")
    print("COMMIT")


def inspect_stand():
    ids = compose("ps", "-q").stdout.split()
    if not ids:
        raise SystemExit("Стенд axis-defense не запущен.")
    containers = json.loads(subprocess.check_output(["docker", "inspect", *ids], text=True))
    networks = {}
    for container in containers:
        labels = container["Config"]["Labels"]
        if labels.get("com.docker.compose.project") != PROJECT:
            raise SystemExit("Отказ: в выборке чужой проект.")
        service = labels["com.docker.compose.service"]
        for name, cfg in container["NetworkSettings"]["Networks"].items():
            if not name.startswith(PREFIX):
                raise SystemExit(f"Отказ: сеть {name} не принадлежит {PROJECT}.")
            if cfg.get("GlobalIPv6Address"):
                raise SystemExit("Отказ: у стенда включён IPv6, правила только IPv4.")
            addr = IPv4Interface(f"{cfg['IPAddress']}/{cfg['IPPrefixLen']}")
            networks.setdefault(name, {}).setdefault(service, []).append(addr)
    foreign = subprocess.check_output(
        ["docker", "network", "ls", "--format", "{{.Name}}"], text=True
    )
    own = []
    for name, members in networks.items():
        subnet = next(iter(next(iter(members.values())))).network
        own.append(subnet)
        if subnet.prefixlen < 16 or subnet.prefixlen > 28:
            raise SystemExit(f"Отказ: неожиданная маска {subnet}.")
    for name in foreign.splitlines():
        if not name or name.startswith(PREFIX):
            continue
        info = json.loads(
            subprocess.check_output(["docker", "network", "inspect", name], text=True)
        )
        for block in info[0].get("IPAM", {}).get("Config") or []:
            raw = block.get("Subnet")
            if not raw or ":" in raw:
                continue
            other = IPv4Network(raw)
            for subnet in own:
                if subnet.overlaps(other):
                    raise SystemExit(f"Отказ: {subnet} пересекается с {name}.")
    return networks


def endpoints(networks, source, target):
    found = []
    for members in networks.values():
        if source in members and target in members:
            for src in members[source]:
                for dst in members[target]:
                    found.append((src.ip, dst.ip))
    return found


def build(networks):
    subnets = []
    for members in networks.values():
        subnet = next(iter(next(iter(members.values())))).network
        if subnet not in subnets:
            subnets.append(subnet)
    allows = []
    edge_ips = []
    for members in networks.values():
        if "edge" in members and len(members) == 1:
            edge_ips.extend(item.ip for item in members["edge"])
    for ip in edge_ips:
        allows.append(
            (
                "AVD-OUT",
                [
                    "-d",
                    str(ip),
                    "-p",
                    "tcp",
                    "--dport",
                    "443",
                    "-m",
                    "comment",
                    "--comment",
                    "AVD-F01",
                    "-j",
                    "RETURN",
                ],
            )
        )
    for source, target, port, comment in FLOWS:
        pairs = endpoints(networks, source, target)
        for src, dst in pairs:
            allows.append(
                (
                    "AVD-FWD",
                    [
                        "-s",
                        str(src),
                        "-d",
                        str(dst),
                        "-p",
                        "tcp",
                        "--dport",
                        str(port),
                        "-m",
                        "comment",
                        "--comment",
                        comment,
                        "-j",
                        "RETURN",
                    ],
                )
            )
    drops = []
    postgres = []
    for members in networks.values():
        if "postgres" in members:
            postgres.extend(str(item.ip) for item in members["postgres"])
    for service in ("mcp", "web", "worker"):
        for members in networks.values():
            if service not in members:
                continue
            for src in members[service]:
                for dst in postgres:
                    drops.append(
                        [
                            "-s",
                            str(src.ip),
                            "-d",
                            dst,
                            "-p",
                            "tcp",
                            "--dport",
                            "5432",
                            "-m",
                            "comment",
                            "--comment",
                            "AVD-F22",
                            "-j",
                            "DROP",
                        ]
                    )
    for subnet in subnets:
        drops.append(["-s", str(subnet), "-m", "comment", "--comment", "AVD-F23", "-j", "DROP"])
        drops.append(["-d", str(subnet), "-m", "comment", "--comment", "AVD-F23", "-j", "DROP"])
    assert_scoped(allows, drops, subnets)
    return allows, drops, postgres


def assert_scoped(allows, drops, subnets):
    for chain, args in allows:
        if chain not in CHAINS.values() or args[-2:] != ["-j", "RETURN"]:
            raise SystemExit("Отказ: разрешение вне цепочек AVD.")
        if "--dport" in args and args[args.index("--dport") + 1] == "22":
            raise SystemExit("Отказ: порт 22 не фильтруется этим стендом.")
    for args in drops:
        if args[-2:] != ["-j", "DROP"]:
            raise SystemExit("Отказ: постороннее завершающее действие.")
        text = " ".join(args)
        if "--dport 22" in text or "--sport 22" in text:
            raise SystemExit("Отказ: DROP задевает SSH.")
        if not any(
            str(subnet) in text or str(subnet.network_address) in text for subnet in subnets
        ):
            if "-d" not in args and "-s" not in args:
                raise SystemExit("Отказ: DROP без адреса стенда.")


def render_text(allows, drops):
    lines = ["*filter"]
    for chain in CHAINS.values():
        lines.append(f"-N {chain}")
        lines.append(f"-A {chain} -p tcp --dport 22 -j RETURN")
        lines.append(f"-A {chain} -p tcp --sport 22 -j RETURN")
        lines.append(f"-A {chain} -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN")
    for chain, args in allows:
        lines.append(f"-A {chain} " + " ".join(args))
    for args in drops:
        lines.append("-A AVD-FWD " + " ".join(args))
        if args[-1] == "DROP" and "--dport" not in args:
            lines.append("-A AVD-IN " + " ".join(args[: args.index("-j")] + ["-j", "DROP"]))
            if args[0] == "-d":
                lines.append("-A AVD-OUT " + " ".join(args))
    lines.append("COMMIT")
    return "\n".join(lines)


def chain_exists():
    listed = iptables("-S", check=False)
    text = listed.stdout
    return any(
        f"-N {name}" in text or f"-A {parent} -j {name}" in text for parent, name in CHAINS.items()
    )


def remove_chains():
    if sys.platform != "linux":
        raise SystemExit("Снятие цепочек выполняется на Linux.")
    for parent, chain in CHAINS.items():
        iptables("-D", parent, "-j", chain, check=False)
        iptables("-F", chain, check=False)
        iptables("-X", chain, check=False)
    print("AVD_REMOVED")


def install(allows, drops):
    if sys.platform != "linux":
        raise SystemExit("Применение выполняется на Linux-стенде.")
    if hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() != 0:
        raise SystemExit("Нужен root. Политики таблиц скрипт не меняет.")
    if iptables("-S", "DOCKER-USER", check=False).returncode != 0:
        raise SystemExit("Цепочки DOCKER-USER нет. Правила не создавались.")
    if chain_exists():
        raise SystemExit("Цепочки AVD уже есть. Сначала --remove.")
    try:
        for chain in CHAINS.values():
            iptables("-N", chain)
        for parent, chain in CHAINS.items():
            iptables("-I", parent, "1", "-j", chain)
            iptables("-A", chain, "-p", "tcp", "--dport", "22", "-j", "RETURN")
            iptables("-A", chain, "-p", "tcp", "--sport", "22", "-j", "RETURN")
            iptables(
                "-A", chain, "-m", "conntrack", "--ctstate", "ESTABLISHED,RELATED", "-j", "RETURN"
            )
        for chain, args in allows:
            iptables("-A", chain, *args)
        for args in drops:
            iptables("-A", "AVD-FWD", *args)
            if "--dport" not in args:
                iptables("-A", "AVD-IN", *args)
                if args[0] == "-d":
                    iptables("-A", "AVD-OUT", *args)
    except SystemExit:
        remove_chains()
        raise
    print("AVD_APPLIED")


def show_counters():
    for table in ("INPUT", "OUTPUT", "FORWARD"):
        header = iptables("-L", table, "-n").stdout.splitlines()
        print(header[0] if header else table)
    for chain in CHAINS.values():
        print(iptables("-L", chain, "-v", "-n", "-x", "--line-numbers").stdout)


def connect_result(service, statement):
    result = compose("exec", "-T", service, "python", "-c", statement, check=False)
    text = (result.stdout or "") + (result.stderr or "")
    print(service, "OPEN" if "OPEN" in result.stdout else "BLOCKED")
    if "OPEN" not in result.stdout:
        print(text.strip().splitlines()[-1] if text.strip() else "no-output")
    return "OPEN" in result.stdout


def core_sql_open():
    statement = (
        "import psycopg\n"
        "from axis_core.dependencies import password\n"
        "psycopg.connect(host='postgres', dbname='axis', user='axis_core', "
        "password=password('postgres'), sslmode='verify-full', "
        "sslrootcert='/run/axis/ca.crt', connect_timeout=3).close()\n"
        "print('OPEN')\n"
    )
    return connect_result("core", statement)


def f07_rules():
    lines = iptables("-S", "AVD-FWD").stdout.splitlines()
    rules = []
    for line in lines:
        if "AVD-F07" not in line or not line.startswith("-A "):
            continue
        parts = line.split()
        rules.append(parts[2:])
    return rules


def demo():
    networks = inspect_stand()
    allows, drops, postgres = build(networks)
    if not postgres:
        raise SystemExit("В проекте axis-defense нет сервиса postgres.")
    install(allows, drops)
    removed = []
    mcp_network = None
    mcp_id = None
    try:
        print("ALLOW_CORE", "yes" if core_sql_open() else "no")
        show_counters()
        mcp = compose("ps", "-q", "mcp").stdout.split()
        if len(mcp) != 1:
            raise SystemExit("Нужен один контейнер mcp этого проекта.")
        mcp_id = mcp[0]
        info = json.loads(subprocess.check_output(["docker", "inspect", mcp_id], text=True))[0]
        if info["Config"]["Labels"].get("com.docker.compose.project") != PROJECT:
            raise SystemExit("Отказ: mcp не из axis-defense.")
        network_name = PREFIX + "core_db"
        listed = subprocess.check_output(
            ["docker", "network", "ls", "--format", "{{.Name}}"], text=True
        )
        if network_name not in listed.splitlines():
            raise SystemExit("Сеть core_db стенда не найдена.")
        subprocess.check_call(["docker", "network", "connect", network_name, mcp_id])
        mcp_network = network_name
        fresh = json.loads(subprocess.check_output(["docker", "inspect", mcp_id], text=True))[0]
        mcp_ip = fresh["NetworkSettings"]["Networks"][network_name]["IPAddress"]
        for dst in postgres:
            iptables(
                "-I",
                "AVD-FWD",
                "4",
                "-s",
                mcp_ip,
                "-d",
                dst,
                "-p",
                "tcp",
                "--dport",
                "5432",
                "-m",
                "comment",
                "--comment",
                "AVD-F22",
                "-j",
                "DROP",
            )
        blocked = connect_result(
            "mcp",
            "import socket,sys\n"
            "s=socket.socket();s.settimeout(3)\n"
            f"s.connect(('{postgres[0]}',5432));print('OPEN')\n",
        )
        print("DENY_MCP", "yes" if not blocked else "no")
        show_counters()
        for rule in f07_rules():
            iptables("-D", "AVD-FWD", *rule)
            removed.append(rule)
        print("F07_OFF", "blocked" if not core_sql_open() else "still-open")
        for rule in removed:
            iptables("-A", "AVD-FWD", *rule)
        removed = []
        print("F07_ON", "open" if core_sql_open() else "still-blocked")
        print("FIREWALL_OK")
    finally:
        for rule in removed:
            iptables("-A", "AVD-FWD", *rule, check=False)
        if mcp_network and mcp_id:
            subprocess.run(
                ["docker", "network", "disconnect", mcp_network, mcp_id],
                check=False,
            )
        print("F07_RESTORED_AND_MCP_DETACHED")


def main():
    if len(sys.argv) != 2 or sys.argv[1] not in {"--sample", "--render", "--demo", "--remove"}:
        raise SystemExit("Использование: firewall.py --sample|--render|--demo|--remove")
    mode = sys.argv[1]
    if mode == "--sample":
        sample()
        return
    if mode == "--remove":
        remove_chains()
        return
    networks = inspect_stand()
    allows, drops, _ = build(networks)
    if mode == "--render":
        print(render_text(allows, drops))
        return
    demo()


if __name__ == "__main__":
    main()
