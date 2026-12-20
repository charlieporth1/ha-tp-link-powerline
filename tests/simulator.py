"""Simulated TP-Link powerline adapters (Broadcom + Qualcomm) for testing.

Builds confirmation frames byte-for-byte to the layouts parsed by
``custom_components/tplink_powerline_ctp/protocol.py`` and, when run as a script,
answers real requests on a Linux interface (e.g. one end of a veth pair):

    sudo python3 tests/simulator.py veth-plc-sim
"""

from __future__ import annotations

from dataclasses import dataclass, field
import select
import socket
import struct
import sys

BCM = b"\x00\x00\x00\x1f\x84"
QCA = b"\x00\xb0\x52"


def _mac(s: str) -> bytes:
    return bytes.fromhex(s.replace(":", ""))


def _hfid(name: str) -> bytes:
    raw = name.encode()[:64]
    return raw + b"\x00" * (64 - len(raw))


@dataclass
class SimAdapter:
    mac: str
    name: str
    model: str = "TL-PA9020P"
    iface: int = 0  # 0 = MII0 (ethernet), 2 = PLC
    role: int = 3  # CCo
    tei: int = 1
    cco: str = ""
    uptime: int = 93784
    peers: list[tuple[str, int, int]] = field(default_factory=list)
    restarted: int = 0

    def discover_cnf(self) -> bytes:
        return b"\x02\x71\xa0" + BCM + b"\x01" + bytes([self.iface, 0]) + _hfid(self.name)

    def hfid_cnf(self, name: str) -> bytes:
        return b"\x02\x5d\xa0" + BCM + b"\x02\x01\x40\x00" + _hfid(name)

    def network_info_cnf(self) -> bytes:
        nid = (0x0123456789ABCD).to_bytes(7, "little")
        net = nid + bytes([0x05, self.tei, self.role]) + _mac(self.cco or self.mac) + bytes([0, 0, 0])
        return b"\x02\x29\xa0" + BCM + b"\x02" + b"\x01" + net + _mac(self.cco or self.mac)

    def network_stats_cnf(self) -> bytes:
        body = bytes([len(self.peers)])
        for mac, tx, rx in self.peers:
            body += _mac(mac) + struct.pack("<HH", tx, rx)
        return b"\x02\x2d\xa0" + BCM + b"\x02" + body

    def station_info_cnf(self) -> bytes:
        out = b"\x02\x4d\xa0" + BCM + b"\x02"
        out += struct.pack("<IIII", 0x117F024E, 0x00000002, 0x0000ABCD, 0x00001234)  # chip, hw, fw rev, chip id
        out += struct.pack("<II", 1, 2)  # param config versions
        out += b"\x01" + b"\x00" * 5  # one ucode entry (5 bytes)
        out += struct.pack("<I", self.uptime)
        boot = b"BOOT OK"
        out += bytes([len(boot)]) + boot
        out += bytes([12, 3, 2, 6]) + b"\x00" * 4  # fw build, minor, major, APOLLO
        out += struct.pack("<I", 0x00EF4016)  # flash W25Q32BV
        out += bytes([1, 2])  # HomePlug AV 2.0, max 1800 Mbit/s
        return out

    def handle(self, payload: bytes) -> bytes | None:
        mmtype = payload[1:3]
        if mmtype == b"\x70\xa0":
            return self.discover_cnf()
        if mmtype == b"\x4c\xa0":
            return self.station_info_cnf()
        if mmtype == b"\x5c\xa0":
            return self.hfid_cnf(self.model if payload[9] == 0x1B else self.name)
        if mmtype == b"\x28\xa0":
            return self.network_info_cnf()
        if mmtype == b"\x2c\xa0":
            return self.network_stats_cnf()
        if mmtype == b"\x58\xa0":
            self.name = payload[14:78].split(b"\x00", 1)[0].decode()
            return b"\x02\x59\xa0" + BCM + b"\x02\x00"
        if mmtype == b"\x20\xa0":
            self.restarted += 1
            return b"\x02\x21\xa0" + BCM + b"\x02\x00"
        return None


def qca_sw_ver_cnf(version: str = "MAC-QCA7420-1.4.0.20-00-20171027-CS", device: int = 0x21) -> bytes:
    v = version.encode()
    return b"\x00\x01\xa0" + QCA + bytes([0, device, len(v)]) + v


def qca_nw_info_cnf(peers: list[tuple[str, int, int]], cco: str) -> bytes:
    nid = (0x0123456789ABCD).to_bytes(7, "little")
    net = nid + bytes([3, 2, 0]) + _mac(cco) + bytes([1, len(peers)])
    for mac, tx, rx in peers:
        net += _mac(mac) + bytes([1]) + b"\x00" * 6 + bytes([tx, rx])
    return b"\x00\x39\xa0" + QCA + b"\x01" + net


def default_network() -> list[SimAdapter]:
    a, b, c = "50:c7:bf:00:00:01", "50:c7:bf:00:00:02", "50:c7:bf:00:00:03"
    return [
        SimAdapter(a, "Office", iface=0, role=3, tei=1, cco=a, peers=[(b, 812, 790), (c, 455, 470)]),
        SimAdapter(b, "Living Room", iface=2, role=2, tei=2, cco=a, peers=[(a, 795, 808), (c, 610, 600)]),
        SimAdapter(c, "Garage", iface=2, role=2, tei=3, cco=a, uptime=600, peers=[(a, 468, 452), (b, 598, 615)]),
    ]


def serve(interface: str) -> None:  # pragma: no cover - needs root + Linux
    adapters = {_mac(a.mac): a for a in default_network()}
    socks = []
    for et in (0x88E1, 0x8912):
        s = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(et))
        s.bind((interface, et))
        socks.append(s)
    print(f"simulating {len(adapters)} adapters on {interface}", flush=True)
    while True:
        ready, _, _ = select.select(socks, [], [])
        for s in ready:
            data = s.recv(4096)
            dst, src, et, payload = data[0:6], data[6:12], data[12:14], data[14:]
            if src in adapters:
                continue
            targets = adapters.values() if dst == b"\xff" * 6 else [adapters[dst]] if dst in adapters else []
            for adapter in targets:
                reply = adapter.handle(payload)
                if reply is None:
                    continue
                frame = src + _mac(adapter.mac) + et + reply
                s.send(frame + b"\x00" * max(0, 60 - len(frame)))
                print(f"{adapter.name}: {payload[1:3][::-1].hex()} -> {reply[1:3][::-1].hex()}", flush=True)


if __name__ == "__main__":  # pragma: no cover
    serve(sys.argv[1])
