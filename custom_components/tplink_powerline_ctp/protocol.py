"""Layer-2 HomePlug AV management protocol for TP-Link powerline adapters.

This module has no Home Assistant dependencies so it can be unit tested and
used from the command line (``python3 -m tplink_powerline_ctp.protocol eth0``).

Two chipset families are supported:

* **Broadcom** (TP-Link AV1000 / AV1300 / AV2000, e.g. TL-PA7017, TL-PA8010P,
  TL-PA9020P). Vendor messages use ethertype 0x8912 (MediaXtream) with OUI
  00:1F:84; the standard HomePlug AV messages use 0x88E1. Message layouts follow
  the open source ``pla-util`` project (https://github.com/serock/pla-util).
* **Qualcomm Atheros** (TP-Link AV200 .. AV600 and many AV1000 models). Vendor
  messages use ethertype 0x88E1 with OUI 00:B0:52, following ``open-plc-utils``.

All offsets in the parsers are 0-based from the first byte after the Ethernet
header (the MMV byte).
"""

from __future__ import annotations

import ctypes
from dataclasses import dataclass, field
import errno
import select
import socket
import struct
import time
from typing import Callable, Iterable, NamedTuple

ETH_P_HOMEPLUG = 0x88E1
ETH_P_MEDIAXTREAM = 0x8912

BROADCAST = b"\xff" * 6
BCM_OUI = b"\x00\x1f\x84"
QCA_OUI = b"\x00\xb0\x52"

CHIPSET_BROADCOM = "broadcom"
CHIPSET_QUALCOMM = "qualcomm"

MIN_FRAME = 60  # minimum Ethernet frame length without FCS

# --- Broadcom request payloads (from pla-util messages-constructors.adb) -----

_BCM_HDR = b"\x00\x00" + BCM_OUI  # FMI + OUI
BCM_DISCOVER_REQ = (
    b"\x01\x70\xa0" + _BCM_HDR + b"\x01"
    + bytes.fromhex("a397a25553bef1fcf9796b521413e9e2")
)
BCM_DISCOVER_CNF = b"\x02\x71\xa0" + _BCM_HDR + b"\x01"
BCM_NETWORK_INFO_MEMBER_REQ = b"\x02\x28\xa0" + _BCM_HDR + b"\x02"
BCM_NETWORK_INFO_CNF = b"\x02\x29\xa0" + _BCM_HDR + b"\x02"
BCM_NETWORK_STATS_REQ = (
    b"\x02\x2c\xa0" + _BCM_HDR + b"\x02\x00" + bytes.fromhex("b0f2e695666b03")
)
BCM_NETWORK_STATS_CNF = b"\x02\x2d\xa0" + _BCM_HDR + b"\x02"
BCM_STATION_INFO_REQ = b"\x02\x4c\xa0" + _BCM_HDR + b"\x02"
BCM_STATION_INFO_CNF = b"\x02\x4d\xa0" + _BCM_HDR + b"\x02"
BCM_MFR_HFID_REQ = b"\x02\x5c\xa0" + _BCM_HDR + b"\x02\x1b"
BCM_USER_HFID_REQ = b"\x02\x5c\xa0" + _BCM_HDR + b"\x02\x25"
BCM_HFID_CNF = b"\x02\x5d\xa0" + _BCM_HDR + b"\x02\x01\x40\x00"
BCM_SET_USER_HFID_REQ = b"\x02\x58\xa0" + _BCM_HDR + b"\x02\x25\x00\x01\x40\x00"
BCM_SET_HFID_CNF = b"\x02\x59\xa0" + _BCM_HDR + b"\x02\x00"
BCM_RESTART_REQ = b"\x02\x20\xa0" + _BCM_HDR + b"\x02"
BCM_RESTART_CNF = b"\x02\x21\xa0" + _BCM_HDR + b"\x02\x00"

# --- Qualcomm request payloads (MMV 0 => no FMI) ------------------------------

QCA_SW_VER_REQ = b"\x00\x00\xa0" + QCA_OUI
QCA_SW_VER_CNF = b"\x00\x01\xa0" + QCA_OUI
QCA_NW_INFO_REQ = b"\x00\x38\xa0" + QCA_OUI
QCA_NW_INFO_CNF = b"\x00\x39\xa0" + QCA_OUI
QCA_RS_DEV_REQ = b"\x00\x1c\xa0" + QCA_OUI
QCA_RS_DEV_CNF = b"\x00\x1d\xa0" + QCA_OUI

HFID_LEN = 64

STATION_ROLES = ["unassociated_sta", "unassociated_cco", "sta", "cco", "backup_cco"]
NETWORK_STATUS = ["joined", "not_joined_have_nmk", "not_joined_no_nmk"]
BCM_INTERFACES = {0: "ethernet", 1: "ethernet", 2: "powerline", 3: "powerline", 4: "sdr"}
BCM_CHIPS = {
    0x017F0000: "BCM60500 A0",
    0x017F024E: "BCM60500 A1",
    0x117F024E: "BCM60500 B0",
    0x017F024F: "BCM60333 A1",
    0x117F024F: "BCM60333 B0",
    0x017F025A: "BCM60335 A0",
}
BCM_FW_NAMES = {0: "CONCORDE", 5: "GEMINI", 6: "APOLLO", 7: "HYDRA"}
BCM_MAX_BIT_RATE = {0: 200, 1: 1000, 2: 1800}
QCA_DEVICES = {
    0x01: "INT6000",
    0x02: "INT6300",
    0x03: "INT6400",
    0x04: "AR7400",
    0x05: "AR6405",
    0x20: "QCA7450",
    0x21: "QCA7420",
    0x22: "QCA6410",
    0x23: "QCA7000",
    0x24: "QCA7005",
    0x25: "QCA7500",
}


class PowerlineError(Exception):
    """Raised for transport or protocol errors."""


# --- Data model ---------------------------------------------------------------


def mac_str(raw: bytes) -> str:
    """Format 6 bytes as aa:bb:cc:dd:ee:ff."""
    return ":".join(f"{b:02x}" for b in raw)


def mac_bytes(mac: str) -> bytes:
    """Parse aa:bb:cc:dd:ee:ff (or - separated / bare hex) into 6 bytes."""
    raw = bytes.fromhex(mac.replace(":", "").replace("-", "").replace(".", ""))
    if len(raw) != 6:
        raise ValueError(f"invalid MAC address: {mac}")
    return raw


def _cstr(raw: bytes) -> str:
    return raw.split(b"\x00", 1)[0].decode("ascii", errors="replace").strip()


@dataclass
class DiscoveredAdapter:
    """An adapter that answered a broadcast discovery."""

    mac: str
    chipset: str
    interface: str  # "ethernet" (directly attached) or "powerline" (remote)
    name: str | None = None
    firmware: str | None = None
    chip: str | None = None
    vlan: int = 0  # 802.1Q VLAN ID it answered on; 0 = untagged


@dataclass
class NetworkInfo:
    """The powerline (AVLN) network an adapter is a member of."""

    nid: str
    snid: int
    tei: int
    role: str
    cco_mac: str
    status: str = "joined"


@dataclass
class PeerRate:
    """Average PHY rate between an adapter and one peer, in Mbit/s."""

    mac: str
    tx_mbps: int
    rx_mbps: int


@dataclass
class StationInfo:
    """Broadcom station (hardware/firmware) information."""

    chip: str
    hardware_version: str
    firmware: str
    uptime: int
    homeplug_version: str
    max_bit_rate: int | None
    boot_message: str


@dataclass
class AdapterState:
    """Everything polled from one adapter."""

    mac: str
    chipset: str
    interface: str
    name: str | None = None
    model: str | None = None
    firmware: str | None = None
    hardware_version: str | None = None
    chip: str | None = None
    uptime: int | None = None
    homeplug_version: str | None = None
    max_bit_rate: int | None = None
    network: NetworkInfo | None = None
    peers: dict[str, PeerRate] = field(default_factory=dict)
    vlan: int = 0  # 802.1Q VLAN ID; 0 = untagged

    @property
    def peer_count(self) -> int:
        return len(self.peers)

    @property
    def avg_tx(self) -> float | None:
        if not self.peers:
            return None
        return round(sum(p.tx_mbps for p in self.peers.values()) / len(self.peers), 1)

    @property
    def avg_rx(self) -> float | None:
        if not self.peers:
            return None
        return round(sum(p.rx_mbps for p in self.peers.values()) / len(self.peers), 1)


# --- Parsers --------------------------------------------------------------------


def _expect(payload: bytes, prefix: bytes) -> None:
    if not payload.startswith(prefix):
        raise PowerlineError(
            f"unexpected confirmation {payload[:len(prefix)].hex()} (want {prefix.hex()})"
        )


def parse_bcm_discover(src: bytes, payload: bytes) -> DiscoveredAdapter:
    _expect(payload, BCM_DISCOVER_CNF)
    return DiscoveredAdapter(
        mac=mac_str(src),
        chipset=CHIPSET_BROADCOM,
        interface=BCM_INTERFACES.get(payload[9], "unknown"),
        name=_cstr(payload[11 : 11 + HFID_LEN]) or None,
    )


def parse_bcm_hfid(payload: bytes) -> str:
    _expect(payload, BCM_HFID_CNF)
    return _cstr(payload[12 : 12 + HFID_LEN])


def _nid(raw: bytes) -> str:
    value = int.from_bytes(raw[:7], "little") & ((1 << 54) - 1)
    return f"{value:014x}"


def parse_bcm_network_info(payload: bytes) -> list[NetworkInfo]:
    _expect(payload, BCM_NETWORK_INFO_CNF)
    count = payload[9]
    out: list[NetworkInfo] = []
    x = 10
    for _ in range(count):
        e = payload[x : x + 19]
        if len(e) < 19:
            raise PowerlineError("truncated network info")
        out.append(
            NetworkInfo(
                nid=_nid(e[0:7]),
                snid=e[7] & 0x0F,
                tei=e[8],
                role=STATION_ROLES[e[9]] if e[9] < len(STATION_ROLES) else f"unknown_{e[9]}",
                cco_mac=mac_str(e[10:16]),
                status=NETWORK_STATUS[e[18]] if e[18] < len(NETWORK_STATUS) else f"unknown_{e[18]}",
            )
        )
        x += 19
    return out


def parse_bcm_network_stats(payload: bytes) -> list[PeerRate]:
    _expect(payload, BCM_NETWORK_STATS_CNF)
    count = payload[9]
    out: list[PeerRate] = []
    x = 10
    for _ in range(count):
        e = payload[x : x + 10]
        if len(e) < 10:
            raise PowerlineError("truncated network stats")
        out.append(
            PeerRate(
                mac=mac_str(e[0:6]),
                tx_mbps=e[6] + 256 * (e[7] & 0x07),
                rx_mbps=e[8] + 256 * (e[9] & 0x07),
            )
        )
        x += 10
    return out


def parse_bcm_station_info(payload: bytes) -> StationInfo:
    _expect(payload, BCM_STATION_INFO_CNF)
    try:
        chip_id, hw_ver = struct.unpack_from("<II", payload, 9)
        ucodes = payload[33]
        i = 34 + 5 * ucodes
        (uptime,) = struct.unpack_from("<I", payload, i)
        i += 4
        boot_len = payload[i]
        i += 1
        boot = _cstr(payload[i : i + boot_len])
        i += boot_len
        build, minor, major, name_code = payload[i], payload[i + 1], payload[i + 2], payload[i + 3]
        i += 8 + 4  # firmware version (8) + flash model id (4)
        hpav = {0: "1.1", 1: "2.0"}.get(payload[i], "unknown")
        mbr = BCM_MAX_BIT_RATE.get(payload[i + 1])
    except (IndexError, struct.error) as err:
        raise PowerlineError("truncated station info") from err
    fw_name = BCM_FW_NAMES.get(name_code, "INVALID")
    return StationInfo(
        chip=BCM_CHIPS.get(chip_id, f"0x{chip_id:08x}"),
        hardware_version=f"0x{hw_ver:08x}",
        firmware=f"{fw_name} {major}.{minor}.{build}",
        uptime=uptime,
        homeplug_version=hpav,
        max_bit_rate=mbr,
        boot_message=boot,
    )


def parse_qca_sw_ver(src: bytes, payload: bytes) -> DiscoveredAdapter:
    _expect(payload, QCA_SW_VER_CNF)
    if payload[6] != 0:
        raise PowerlineError(f"VS_SW_VER status {payload[6]}")
    device_id, ver_len = payload[7], payload[8]
    return DiscoveredAdapter(
        mac=mac_str(src),
        chipset=CHIPSET_QUALCOMM,
        interface="unknown",
        firmware=_cstr(payload[9 : 9 + ver_len]) or None,
        chip=QCA_DEVICES.get(device_id, f"0x{device_id:02x}"),
    )


def parse_qca_nw_info(payload: bytes) -> tuple[list[NetworkInfo], list[PeerRate]]:
    """Parse VS_NW_INFO.CNF (classic HomePlug AV 1.1 layout, 1-byte rates)."""
    _expect(payload, QCA_NW_INFO_CNF)
    networks: list[NetworkInfo] = []
    peers: list[PeerRate] = []
    try:
        count = payload[6]
        x = 7
        for _ in range(count):
            nid = _nid(payload[x : x + 7])
            snid, tei, role = payload[x + 7], payload[x + 8], payload[x + 9]
            cco = mac_str(payload[x + 10 : x + 16])
            stations = payload[x + 17]
            x += 18
            # Qualcomm role codes: 0 STA, 1 proxy coordinator, 2 CCo
            role_name = {0: "sta", 1: "pco", 2: "cco"}.get(role, f"unknown_{role}")
            networks.append(NetworkInfo(nid=nid, snid=snid & 0x0F, tei=tei, role=role_name, cco_mac=cco))
            for _ in range(stations):
                e = payload[x : x + 15]
                if len(e) < 15:
                    raise PowerlineError("truncated station list")
                peers.append(PeerRate(mac=mac_str(e[0:6]), tx_mbps=e[13], rx_mbps=e[14]))
                x += 15
    except IndexError as err:
        raise PowerlineError("truncated network info") from err
    return networks, peers


# --- VLAN helpers ---------------------------------------------------------------

UNTAGGED = 0  # pseudo VLAN ID for untagged / native-VLAN frames
MAX_VID = 4094
ALL_VLANS: tuple[int, ...] = tuple(range(UNTAGGED, MAX_VID + 1))


def parse_vlans(text: str) -> tuple[int, ...]:
    """Parse "5, 10-20, untagged" into sorted VLAN IDs. Empty means untagged."""
    vids: set[int] = set()
    for part in text.replace(";", ",").split(","):
        part = part.strip().lower()
        if not part:
            continue
        if part in ("untagged", "native"):
            vids.add(UNTAGGED)
            continue
        lo, sep, hi = part.partition("-")
        try:
            first = int(lo)
            last = int(hi) if sep else first
        except ValueError as err:
            raise ValueError(f"invalid VLAN: {part}") from err
        if not UNTAGGED <= first <= last <= MAX_VID:
            raise ValueError(f"VLAN out of range: {part}")
        vids.update(range(first, last + 1))
    return tuple(sorted(vids)) or (UNTAGGED,)


def format_vlans(vlans: Iterable[int]) -> str:
    """Inverse of parse_vlans; plain untagged access gives an empty string."""
    vids = sorted(set(vlans))
    if vids in ([], [UNTAGGED]):
        return ""
    parts: list[str] = []
    if vids[0] == UNTAGGED:
        parts.append("untagged")
        vids = vids[1:]
    start = prev = vids[0]
    for vid in [*vids[1:], None]:
        if vid is not None and vid == prev + 1:
            prev = vid
            continue
        parts.append(str(start) if start == prev else f"{start}-{prev}")
        if vid is not None:
            start = prev = vid
    return ", ".join(parts)


# --- Transport -----------------------------------------------------------------

# Linux constants that the socket module does not export.
_SOL_PACKET = 263
_PACKET_ADD_MEMBERSHIP = 1
_PACKET_AUXDATA = 8
_PACKET_MR_PROMISC = 1
_PACKET_OUTGOING = 4
_SO_ATTACH_FILTER = 26
_ETH_P_ALL = 0x0003
_ETH_P_8021Q = 0x8100
_TP_STATUS_VLAN_VALID = 0x10
_AUXDATA = struct.Struct("=IIIHHHH")  # struct tpacket_auxdata

# Classic BPF: accept only HomePlug / MediaXtream frames, tagged or not, so the
# capture-all socket never hands other trunk traffic to Python.
_FILTER = (
    (0x28, 0, 0, 12),  # ldh [12]           outer ethertype
    (0x15, 0, 1, _ETH_P_8021Q),  # 802.1Q tag still inline?
    (0x28, 0, 0, 16),  # ldh [16]           inner ethertype
    (0x15, 1, 0, ETH_P_HOMEPLUG),
    (0x15, 0, 1, ETH_P_MEDIAXTREAM),
    (0x06, 0, 0, 0x40000),  # accept
    (0x06, 0, 0, 0),  # drop
)


class Frame(NamedTuple):
    """A received management frame."""

    src: bytes
    ethertype: int
    payload: bytes
    vlan: int = UNTAGGED


def build_frame(dst: bytes, src: bytes, ethertype: int, payload: bytes, vlan: int = UNTAGGED) -> bytes:
    """Build an Ethernet frame, with an 802.1Q tag unless vlan is UNTAGGED."""
    tag = struct.pack("!HH", _ETH_P_8021Q, vlan) if vlan else b""
    # Pad so that the frame is still long enough once a switch removes the tag.
    return (dst + src + tag + struct.pack("!H", ethertype) + payload).ljust(MIN_FRAME + len(tag), b"\x00")


def parse_frame(data: bytes, tci: int | None = None) -> Frame | None:
    """Decode a frame; ``tci`` is the tag the kernel or NIC already removed."""
    if len(data) < 17:
        return None
    vlan = (tci or 0) & 0x0FFF
    (ethertype,) = struct.unpack_from("!H", data, 12)
    offset = 14
    if ethertype == _ETH_P_8021Q:
        if len(data) < 21:
            return None
        inline_tci, ethertype = struct.unpack_from("!HH", data, 14)
        vlan = inline_tci & 0x0FFF
        offset = 18
    return Frame(data[6:12], ethertype, data[offset:], vlan)


class Transport:
    """One raw AF_PACKET socket carrying both management ethertypes.

    The socket taps the interface before the kernel hands tagged frames to VLAN
    sub-interfaces, and reads the removed tag from PACKET_AUXDATA. That makes it
    work on an 802.1Q trunk whether or not a sub-interface exists for a VLAN.

    Requires Linux and CAP_NET_RAW (Home Assistant OS / Supervised / a Docker
    container started with ``network_mode: host``).
    """

    def __init__(self, interface: str, tagged: bool = False) -> None:
        self.interface = interface
        self.tagged = tagged
        self._sock: socket.socket | None = None
        self.mac: bytes = b""

    def open(self) -> None:
        if self._sock:
            return
        if not hasattr(socket, "AF_PACKET"):
            raise PowerlineError("raw Ethernet sockets need Linux (AF_PACKET)")
        try:
            # Protocol 0 receives nothing until bind(), so the filter is in place first.
            s = self._sock = socket.socket(socket.AF_PACKET, socket.SOCK_RAW, 0)
            prog = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *i) for i in _FILTER))
            s.setsockopt(
                socket.SOL_SOCKET,
                _SO_ATTACH_FILTER,
                struct.pack("@HP", len(_FILTER), ctypes.addressof(prog)),
            )
            s.setsockopt(_SOL_PACKET, _PACKET_AUXDATA, 1)
            s.bind((self.interface, _ETH_P_ALL))
            if self.tagged:
                # NICs with VLAN filtering drop IDs that have no sub-interface
                # unless promiscuous. The kernel reverts this on close().
                s.setsockopt(
                    _SOL_PACKET,
                    _PACKET_ADD_MEMBERSHIP,
                    struct.pack("@iHH8s", socket.if_nametoindex(self.interface), _PACKET_MR_PROMISC, 0, b""),
                )
            s.setblocking(False)
            self.mac = s.getsockname()[4]
        except PermissionError as err:
            self.close()
            raise PowerlineError("permission denied opening raw socket (needs CAP_NET_RAW)") from err
        except OSError as err:
            self.close()
            raise PowerlineError(f"cannot open interface {self.interface}: {err}") from err

    def close(self) -> None:
        if self._sock:
            self._sock.close()
        self._sock = None

    def __enter__(self) -> Transport:
        self.open()
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _recv(self) -> Frame | None:
        """Read one frame. Raises BlockingIOError when the queue is empty."""
        data, ancillary, _flags, addr = self._sock.recvmsg(4096, socket.CMSG_SPACE(_AUXDATA.size))
        if addr[2] == _PACKET_OUTGOING:
            return None
        tci = None
        for level, kind, raw in ancillary:
            if level == _SOL_PACKET and kind == _PACKET_AUXDATA and len(raw) >= _AUXDATA.size:
                aux = _AUXDATA.unpack_from(raw)
                if aux[0] & _TP_STATUS_VLAN_VALID:
                    tci = aux[5]
        frame = parse_frame(data, tci)
        return None if frame is None or frame.src == self.mac else frame

    def drain(self) -> None:
        while True:
            try:
                self._recv()
            except (BlockingIOError, InterruptedError):
                return
            except OSError as err:
                raise PowerlineError(f"receive failed on {self.interface}: {err}") from err

    def send(self, dst: bytes, ethertype: int, payload: bytes, vlan: int = UNTAGGED) -> None:
        frame = build_frame(dst, self.mac, ethertype, payload, vlan)
        for attempt in range(5):
            try:
                self._sock.send(frame)
                return
            except OSError as err:
                # A full transmit queue is normal while scanning many VLANs.
                if attempt < 4 and err.errno in (errno.ENOBUFS, errno.EAGAIN):
                    time.sleep(0.01)
                    continue
                raise PowerlineError(f"send failed on {self.interface}: {err}") from err

    def collect(
        self,
        accept: Callable[[Frame], bool],
        timeout: float,
        first_only: bool = False,
    ) -> list[Frame]:
        """Receive frames that ``accept`` approves until timeout (or the first one)."""
        out: list[Frame] = []
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return out
            ready, _, _ = select.select([self._sock], [], [], remaining)
            if not ready:
                return out
            try:
                frame = self._recv()
            except (BlockingIOError, InterruptedError):
                continue
            except OSError as err:
                raise PowerlineError(f"receive failed on {self.interface}: {err}") from err
            if frame is not None and accept(frame):
                out.append(frame)
                if first_only:
                    return out

    def request(
        self,
        dst: bytes,
        ethertype: int,
        payload: bytes,
        expect: bytes,
        timeout: float,
        vlan: int = UNTAGGED,
    ) -> bytes:
        """Send one request and return the payload of the matching confirmation."""
        self.drain()
        self.send(dst, ethertype, payload, vlan)
        frames = self.collect(
            lambda f: f.src == dst and f.vlan == vlan and f.payload.startswith(expect[:3]),
            timeout,
            first_only=True,
        )
        if not frames:
            raise PowerlineError(f"no reply from {mac_str(dst)}")
        return frames[0].payload


# --- High level client -------------------------------------------------------------


class PowerlineClient:
    """Blocking client: run it in an executor from async code."""

    # Pace broadcasts so a wide VLAN scan does not look like a storm.
    SCAN_BURST = 16
    SCAN_PAUSE = 0.01

    def __init__(
        self, interface: str, timeout: float = 1.0, vlans: Iterable[int] = (UNTAGGED,)
    ) -> None:
        self.interface = interface
        self.timeout = timeout
        self.vlans = tuple(vlans) or (UNTAGGED,)

    def _transport(self) -> Transport:
        return Transport(self.interface, tagged=any(self.vlans))

    def discover(self) -> dict[str, DiscoveredAdapter]:
        """Broadcast discovery for both chipsets on every configured VLAN."""
        found: dict[str, DiscoveredAdapter] = {}
        wanted = set(self.vlans)

        def accept(f: Frame) -> bool:
            return f.vlan in wanted and f.payload.startswith((BCM_DISCOVER_CNF, QCA_SW_VER_CNF))

        with self._transport() as t:
            t.drain()
            frames: list[Frame] = []
            for i, vlan in enumerate(self.vlans, 1):
                t.send(BROADCAST, ETH_P_MEDIAXTREAM, BCM_DISCOVER_REQ, vlan)
                t.send(BROADCAST, ETH_P_HOMEPLUG, QCA_SW_VER_REQ, vlan)
                if i % self.SCAN_BURST == 0:
                    frames += t.collect(accept, self.SCAN_PAUSE)
            frames += t.collect(accept, self.timeout)
        for src, _et, payload, vlan in frames:
            try:
                if payload.startswith(BCM_DISCOVER_CNF):
                    adapter = parse_bcm_discover(src, payload)
                else:
                    adapter = parse_qca_sw_ver(src, payload)
            except (PowerlineError, IndexError):
                continue
            adapter.vlan = vlan
            found.setdefault(adapter.mac, adapter)
        return found

    def poll(self, adapters: dict[str, DiscoveredAdapter]) -> dict[str, AdapterState]:
        """Query every adapter; adapters that do not answer are left out."""
        states: dict[str, AdapterState] = {}
        with self._transport() as t:
            for mac, disc in adapters.items():
                try:
                    if disc.chipset == CHIPSET_BROADCOM:
                        states[mac] = self._poll_broadcom(t, disc)
                    else:
                        states[mac] = self._poll_qualcomm(t, disc)
                except PowerlineError:
                    continue
        return states

    def _poll_broadcom(self, t: Transport, disc: DiscoveredAdapter) -> AdapterState:
        dst = mac_bytes(disc.mac)
        to = self.timeout
        st = AdapterState(mac=disc.mac, chipset=disc.chipset, interface=disc.interface, name=disc.name, vlan=disc.vlan)
        # Station info is the "is it alive" probe; the rest is best effort.
        info = parse_bcm_station_info(
            t.request(dst, ETH_P_MEDIAXTREAM, BCM_STATION_INFO_REQ, BCM_STATION_INFO_CNF, to, disc.vlan)
        )
        st.chip, st.hardware_version, st.firmware = info.chip, info.hardware_version, info.firmware
        st.uptime, st.homeplug_version, st.max_bit_rate = info.uptime, info.homeplug_version, info.max_bit_rate
        try:
            st.name = parse_bcm_hfid(
                t.request(dst, ETH_P_MEDIAXTREAM, BCM_USER_HFID_REQ, BCM_HFID_CNF, to, disc.vlan)
            ) or disc.name
        except PowerlineError:
            pass
        try:
            st.model = parse_bcm_hfid(
                t.request(dst, ETH_P_MEDIAXTREAM, BCM_MFR_HFID_REQ, BCM_HFID_CNF, to, disc.vlan)
            ) or None
        except PowerlineError:
            pass
        try:
            nets = parse_bcm_network_info(
                t.request(dst, ETH_P_MEDIAXTREAM, BCM_NETWORK_INFO_MEMBER_REQ, BCM_NETWORK_INFO_CNF, to, disc.vlan)
            )
            st.network = nets[0] if nets else None
        except PowerlineError:
            pass
        try:
            peers = parse_bcm_network_stats(
                t.request(dst, ETH_P_MEDIAXTREAM, BCM_NETWORK_STATS_REQ, BCM_NETWORK_STATS_CNF, to, disc.vlan)
            )
            st.peers = {p.mac: p for p in peers}
        except PowerlineError:
            pass
        return st

    def _poll_qualcomm(self, t: Transport, disc: DiscoveredAdapter) -> AdapterState:
        dst = mac_bytes(disc.mac)
        st = AdapterState(
            mac=disc.mac,
            chipset=disc.chipset,
            interface=disc.interface,
            name=disc.name,
            firmware=disc.firmware,
            chip=disc.chip,
            vlan=disc.vlan,
        )
        sw = parse_qca_sw_ver(
            dst, t.request(dst, ETH_P_HOMEPLUG, QCA_SW_VER_REQ, QCA_SW_VER_CNF, self.timeout, disc.vlan)
        )
        st.firmware, st.chip = sw.firmware, sw.chip
        try:
            nets, peers = parse_qca_nw_info(
                t.request(dst, ETH_P_HOMEPLUG, QCA_NW_INFO_REQ, QCA_NW_INFO_CNF, self.timeout, disc.vlan)
            )
            st.network = nets[0] if nets else None
            st.peers = {p.mac: p for p in peers}
        except PowerlineError:
            pass
        return st

    def restart(self, mac: str, chipset: str, vlan: int = UNTAGGED) -> None:
        dst = mac_bytes(mac)
        with self._transport() as t:
            if chipset == CHIPSET_BROADCOM:
                reply = t.request(dst, ETH_P_MEDIAXTREAM, BCM_RESTART_REQ, BCM_RESTART_CNF, self.timeout, vlan)
                _expect(reply, BCM_RESTART_CNF)
            else:
                reply = t.request(dst, ETH_P_HOMEPLUG, QCA_RS_DEV_REQ, QCA_RS_DEV_CNF, self.timeout, vlan)
                _expect(reply, QCA_RS_DEV_CNF)

    def set_name(self, mac: str, name: str, vlan: int = UNTAGGED) -> None:
        """Set the user HFID (adapter name). Broadcom only."""
        raw = name.encode("ascii", errors="replace")[:HFID_LEN]
        payload = BCM_SET_USER_HFID_REQ + raw + b"\x00" * (HFID_LEN - len(raw))
        with self._transport() as t:
            reply = t.request(mac_bytes(mac), ETH_P_MEDIAXTREAM, payload, BCM_SET_HFID_CNF, self.timeout, vlan)
        _expect(reply, BCM_SET_HFID_CNF)


def list_interfaces() -> list[str]:
    """Physical/VLAN interfaces worth offering in the config flow."""
    import os

    skip = ("lo", "veth", "docker", "br-", "tailscale", "wg", "tun", "tap", "virbr", "dummy", "hassio")
    base = "/sys/class/net"
    try:
        names = sorted(os.listdir(base))
    except OSError:
        return []
    # /sys/class/net also holds plain files such as "bonding_masters".
    return [n for n in names if not n.startswith(skip) and os.path.isdir(os.path.join(base, n))]


if __name__ == "__main__":  # pragma: no cover - manual diagnostics
    import sys

    # Usage: protocol.py <interface> [vlans]   vlans: "5, 10-20, untagged" or "auto"
    iface = sys.argv[1] if len(sys.argv) > 1 else "eth0"
    spec = sys.argv[2] if len(sys.argv) > 2 else ""
    client = PowerlineClient(iface, vlans=ALL_VLANS if spec == "auto" else parse_vlans(spec))
    found = client.discover()
    print(f"{len(found)} adapter(s) on {iface}")
    for state in client.poll(found).values():
        print(state)
