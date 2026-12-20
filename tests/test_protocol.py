"""Unit tests for the powerline protocol parsers (no Home Assistant needed).

Run with:  python3 -m pytest tests/   (or  python3 tests/test_protocol.py)
"""

from __future__ import annotations

import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

_spec = importlib.util.spec_from_file_location(
    "protocol", os.path.join(HERE, "..", "custom_components", "tplink_powerline_ctp", "protocol.py")
)
p = importlib.util.module_from_spec(_spec)
sys.modules["protocol"] = p
_spec.loader.exec_module(p)

import simulator as sim  # noqa: E402

NET = sim.default_network()
OFFICE, LIVING, GARAGE = NET


def test_mac_helpers():
    assert p.mac_str(b"\x50\xc7\xbf\x00\x00\x01") == "50:c7:bf:00:00:01"
    assert p.mac_bytes("50-C7-BF-00-00-01") == b"\x50\xc7\xbf\x00\x00\x01"
    assert p.mac_bytes("50c7.bf00.0001") == b"\x50\xc7\xbf\x00\x00\x01"


def test_bcm_discover():
    d = p.parse_bcm_discover(p.mac_bytes(LIVING.mac), LIVING.discover_cnf())
    assert d.mac == LIVING.mac
    assert d.chipset == p.CHIPSET_BROADCOM
    assert d.interface == "powerline"
    assert d.name == "Living Room"
    assert p.parse_bcm_discover(p.mac_bytes(OFFICE.mac), OFFICE.discover_cnf()).interface == "ethernet"


def test_bcm_hfid():
    assert p.parse_bcm_hfid(OFFICE.hfid_cnf("TL-PA9020P")) == "TL-PA9020P"


def test_bcm_network_info():
    (net,) = p.parse_bcm_network_info(LIVING.network_info_cnf())
    assert net.role == "sta"
    assert net.tei == 2
    assert net.cco_mac == OFFICE.mac
    assert net.status == "joined"
    assert net.snid == 5
    assert net.nid == "0123456789abcd"


def test_bcm_network_stats():
    peers = p.parse_bcm_network_stats(OFFICE.network_stats_cnf())
    assert [(x.mac, x.tx_mbps, x.rx_mbps) for x in peers] == [
        (LIVING.mac, 812, 790),
        (GARAGE.mac, 455, 470),
    ]


def test_bcm_network_stats_masks_reserved_bits():
    raw = bytearray(OFFICE.network_stats_cnf())
    raw[10 + 7] |= 0xF8  # reserved high bits of TX rate
    assert p.parse_bcm_network_stats(bytes(raw))[0].tx_mbps == 812


def test_bcm_station_info():
    info = p.parse_bcm_station_info(GARAGE.station_info_cnf())
    assert info.chip == "BCM60500 B0"
    assert info.firmware == "APOLLO 2.3.12"
    assert info.uptime == 600
    assert info.homeplug_version == "2.0"
    assert info.max_bit_rate == 1800
    assert info.boot_message == "BOOT OK"
    assert info.hardware_version == "0x00000002"


def test_wrong_confirmation_rejected():
    try:
        p.parse_bcm_network_stats(OFFICE.network_info_cnf())
    except p.PowerlineError:
        return
    raise AssertionError("expected PowerlineError")


def test_truncated_rejected():
    for fn, raw in (
        (p.parse_bcm_station_info, GARAGE.station_info_cnf()[:30]),
        (p.parse_bcm_network_stats, OFFICE.network_stats_cnf()[:15]),
    ):
        try:
            fn(raw)
        except p.PowerlineError:
            continue
        raise AssertionError(f"{fn.__name__} accepted truncated frame")


def test_qca_sw_ver():
    d = p.parse_qca_sw_ver(p.mac_bytes("98:da:c4:00:00:01"), sim.qca_sw_ver_cnf())
    assert d.chipset == p.CHIPSET_QUALCOMM
    assert d.chip == "QCA7420"
    assert d.firmware.startswith("MAC-QCA7420")


def test_qca_nw_info():
    peers_in = [("98:da:c4:00:00:02", 140, 133), ("98:da:c4:00:00:03", 98, 101)]
    nets, peers = p.parse_qca_nw_info(sim.qca_nw_info_cnf(peers_in, "98:da:c4:00:00:01"))
    assert nets[0].role == "sta"
    assert nets[0].cco_mac == "98:da:c4:00:00:01"
    assert [(x.mac, x.tx_mbps, x.rx_mbps) for x in peers] == peers_in


def test_adapter_state_averages():
    st = p.AdapterState(mac="a", chipset="broadcom", interface="ethernet")
    assert st.avg_tx is None and st.peer_count == 0
    st.peers = {x.mac: x for x in p.parse_bcm_network_stats(OFFICE.network_stats_cnf())}
    assert st.peer_count == 2
    assert st.avg_tx == 633.5
    assert st.avg_rx == 630.0


def test_simulator_set_name_roundtrip():
    adapter = sim.default_network()[0]
    raw = "Den".encode()
    req = p.BCM_SET_USER_HFID_REQ + raw + b"\x00" * (64 - len(raw))
    assert adapter.handle(req).startswith(p.BCM_SET_HFID_CNF)
    assert adapter.name == "Den"


def test_parse_vlans():
    assert p.parse_vlans("") == (0,)
    assert p.parse_vlans(" untagged ") == (0,)
    assert p.parse_vlans("20, 5,10-12") == (5, 10, 11, 12, 20)
    assert p.parse_vlans("5, native") == (0, 5)
    for bad in ("abc", "4095", "-5", "10-", "20-10", "5 6"):
        try:
            p.parse_vlans(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted {bad!r}")


def test_format_vlans_roundtrip():
    assert p.format_vlans([0]) == ""
    assert p.format_vlans([12, 10, 11, 5]) == "5, 10-12"
    for text in ("", "5", "untagged, 5", "5, 10-12, 301", "untagged, 1-4094"):
        assert p.format_vlans(p.parse_vlans(text)) == text


def test_frame_tagging():
    dst, src = b"\xff" * 6, p.mac_bytes(OFFICE.mac)
    plain = p.build_frame(dst, src, 0x8912, b"\x02abc")
    tagged = p.build_frame(dst, src, 0x8912, b"\x02abc", vlan=301)
    assert len(plain) == 60 and len(tagged) == 64
    assert tagged[12:18].hex() == "8100012d8912"
    assert tagged[:12] + tagged[16:] == plain  # what an access port delivers
    assert p.parse_frame(plain).vlan == 0
    assert p.parse_frame(tagged) == p.parse_frame(plain)._replace(vlan=301)


def test_parse_frame_kernel_stripped_tag():
    plain = p.build_frame(b"\xff" * 6, p.mac_bytes(OFFICE.mac), 0x88E1, b"\x00abc")
    assert p.parse_frame(plain, tci=0xA005).vlan == 5  # priority bits are ignored
    assert p.parse_frame(plain, tci=0xA000).vlan == 0  # priority tag only
    assert p.parse_frame(plain[:16]) is None


if __name__ == "__main__":
    failed = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as err:  # noqa: BLE001
                failed += 1
                print(f"FAIL {name}: {err!r}")
    sys.exit(1 if failed else 0)
