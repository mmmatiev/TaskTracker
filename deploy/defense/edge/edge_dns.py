#!/usr/bin/env python3
"""Resolve the name core to haproxy for MCP. Forward every other query."""

import os
import socket
import struct
import sys
import threading

UPSTREAM = ("127.0.0.11", 53)
LISTEN = ("0.0.0.0", 53)


def encode_name(name):
    out = b""
    for label in name.strip(".").split("."):
        if not label:
            continue
        raw = label.encode()
        if len(raw) > 63:
            raise ValueError("label")
        out += bytes([len(raw)]) + raw
    return out + b"\x00"


def decode_name(packet, offset):
    labels = []
    jumped = False
    end = offset
    seen = 0
    while seen < 20:
        if offset >= len(packet):
            raise ValueError("name")
        length = packet[offset]
        if length == 0:
            if not jumped:
                end = offset + 1
            return ".".join(labels), end
        if length & 0xC0 == 0xC0:
            if offset + 1 >= len(packet):
                raise ValueError("pointer")
            if not jumped:
                end = offset + 2
            offset = ((length & 0x3F) << 8) | packet[offset + 1]
            jumped = True
            seen += 1
            continue
        offset += 1
        labels.append(packet[offset : offset + length].decode("ascii", "replace"))
        offset += length
        seen += 1
    raise ValueError("loop")


def question(packet):
    name, offset = decode_name(packet, 12)
    qtype, qclass = struct.unpack("!HH", packet[offset : offset + 4])
    return name, qtype, qclass, offset + 4


def parse_a(packet):
    if len(packet) < 12:
        return []
    ancount = struct.unpack("!H", packet[6:8])[0]
    try:
        _name, _qtype, _qclass, offset = question(packet)
    except (ValueError, struct.error):
        return []
    ips = []
    for _ in range(ancount):
        try:
            _owner, offset = decode_name(packet, offset)
            rtype, rclass, _ttl, rdlen = struct.unpack("!HHIH", packet[offset : offset + 10])
            offset += 10
            data = packet[offset : offset + rdlen]
            offset += rdlen
        except (ValueError, struct.error):
            break
        if rtype == 1 and rclass == 1 and len(data) == 4:
            ips.append(socket.inet_ntoa(data))
    return ips


def dns_query(name, qtype=1):
    # 12-byte header: id, flags, qdcount, ancount, nscount, arcount.
    header = os.urandom(2) + struct.pack("!HHHHH", 0x0100, 1, 0, 0, 0)
    return header + encode_name(name) + struct.pack("!HH", qtype, 1)


def response_a(query, ips, ttl=2):
    _name, _qtype, _qclass, qend = question(query)
    flags = 0x8180 if ips else 0x8182
    header = query[:2] + struct.pack("!HHHHH", flags, 1, len(ips), 0, 0)
    answers = b""
    for ip in ips:
        answers += b"\xc0\x0c" + struct.pack("!HHIH", 1, 1, ttl, 4) + socket.inet_aton(ip)
    return header + query[12:qend] + answers


def is_core(name):
    labels = name.lower().rstrip(".").split(".")
    return bool(labels) and labels[0] == "core"


def exchange(payload):
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.settimeout(1)
    try:
        sock.sendto(payload, UPSTREAM)
        data, _addr = sock.recvfrom(4096)
        return data
    finally:
        sock.close()


def lookup_haproxy():
    return parse_a(exchange(dns_query("haproxy")))


def empty_answer(payload, qend, flags):
    return payload[:2] + struct.pack("!HHHHH", flags, 1, 0, 0, 0) + payload[12:qend]


def answer(payload):
    try:
        name, qtype, _qclass, qend = question(payload)
    except (ValueError, struct.error):
        return payload[:2] + struct.pack("!HHHHH", 0x8182, 0, 0, 0, 0)
    if is_core(name) and qtype == 28:
        return empty_answer(payload, qend, 0x8180)
    if is_core(name) and qtype == 1:
        try:
            ips = lookup_haproxy()
        except OSError:
            ips = []
        print("edge-dns core -> " + (",".join(ips) if ips else "servfail"), flush=True)
        return response_a(payload, ips)
    try:
        return exchange(payload)
    except OSError:
        return empty_answer(payload, qend, 0x8182)


def serve_udp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(LISTEN)
    while True:
        payload, addr = sock.recvfrom(4096)
        try:
            reply = answer(payload)
        except Exception:
            reply = payload[:2] + struct.pack("!HHHHH", 0x8182, 0, 0, 0, 0)
        sock.sendto(reply, addr)


def read_full(conn, count):
    buf = b""
    while len(buf) < count:
        chunk = conn.recv(count - len(buf))
        if not chunk:
            return None
        buf += chunk
    return buf


def handle_tcp(conn):
    try:
        conn.settimeout(3)
        header = read_full(conn, 2)
        if header is None:
            return
        payload = read_full(conn, struct.unpack("!H", header)[0])
        if payload is None:
            return
        reply = answer(payload)
        conn.sendall(struct.pack("!H", len(reply)) + reply)
    except Exception:
        pass
    finally:
        conn.close()


def serve_tcp():
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(LISTEN)
    sock.listen(16)
    while True:
        conn, _addr = sock.accept()
        threading.Thread(target=handle_tcp, args=(conn,), daemon=True).start()


def self_test():
    query = dns_query("core")
    name, qtype, _qclass, _end = question(query)
    assert name == "core" and qtype == 1
    built = response_a(query, ["10.1.2.3"])
    assert parse_a(built) == ["10.1.2.3"]
    again, _qtype, _qclass, _end = question(built)
    assert again == "core"
    assert is_core("core.mcp_core")
    assert not is_core("haproxy")
    empty = response_a(query, [])
    assert struct.unpack("!H", empty[2:4])[0] & 0x000F == 2
    print("edge-dns self-test OK")


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
    else:
        print("edge-dns listening on :53, core -> haproxy", flush=True)
        threading.Thread(target=serve_tcp, daemon=True).start()
        serve_udp()
