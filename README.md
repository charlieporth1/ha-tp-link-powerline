# TP-Link Powerline (HomePlug AV) for Home Assistant

<img src="custom_components/tplink_powerline_ctp/brand/icon.png" alt="TP-Link Powerline icon" width="128">

A local, cloud-free Home Assistant integration for **TP-Link powerline (HomePlug AV / AV2) adapters**. It talks to the adapters the way TP-Link's own *tpPLC* utility does: with layer-2 HomePlug AV management frames sent straight onto your LAN. It needs no IP addresses, passwords or cloud account.

> **Status: early release, not yet confirmed on real adapters.** So far it has only been tested end to end against simulated Broadcom adapters. If you try it on real hardware, please [open an issue](https://github.com/charlieporth1/ha-tp-link-powerline/issues) with your model and whether it worked.

> Not affiliated with or endorsed by TP-Link. "TP-Link" is a trademark of its owner.

For TP-Link's **G.hn** adapters (PG2400P, PGW2440 and similar), which use a different protocol, see [crivabene/ha-tplink-powerline](https://github.com/crivabene/ha-tplink-powerline). The two can be installed side by side.

| Chipset | TP-Link models (examples) | Support |
|---|---|---|
| **Broadcom** (BCM60355 / BCM60500 / BCM6033x) | TL-PA7017, TL-PA7019, TL-PA8010P, TL-PA8030P, TL-PA9020P (AV1000 / AV1300 / AV2000) | All features: rates, name, model, firmware, uptime, role, rename, restart |
| **Qualcomm Atheros** (INT6x00 / AR7400 / QCA74xx / QCA7500) | TL-PA4010, TL-PA4020, TL-PA6010, older AV200 to AV600 kits | Best effort: rates, firmware, chip, role, restart |

The Broadcom message layouts come from [`pla-util`](https://github.com/serock/pla-util) and the Qualcomm ones from `open-plc-utils`.

## What you get

One **device per adapter** (named after the adapter's own name, its "HFID"), with:

| Entity | Notes |
|---|---|
| `binary_sensor.<adapter>_powerline_connected` | On when the adapter answers, has joined a powerline network and has at least one peer |
| `sensor.<adapter>_tx_rate_to_<peer>` / `_rx_rate_from_<peer>` | PHY rate to/from **each** other adapter, in Mbit/s |
| `sensor.<adapter>_average_tx_rate` / `_average_rx_rate` | Mean PHY rate across all peers |
| `sensor.<adapter>_connected_peers` | Number of adapters it can see |
| `sensor.<adapter>_network_role` | Central coordinator / station / backup coordinator |
| `sensor.<adapter>_last_restart` | Boot time (from adapter uptime); Broadcom only |
| `sensor.<adapter>_maximum_phy_rate` | 200 / 1000 / 1800 Mbit/s class; Broadcom only |
| `sensor.<adapter>_reached_via` | `ethernet` (the adapter wired to HA's LAN) or `powerline` (a remote one) |
| `sensor.<adapter>_coordinator_mac`, `_network_id`, `_terminal_equipment_id` | Diagnostics (the last two are disabled by default) |
| `button.<adapter>_restart` | Reboots the adapter |
| `text.<adapter>_adapter_name` | Rename the adapter (writes the user HFID); Broadcom only |

The device page also shows the model (manufacturer HFID, e.g. `TL-PA9020P`), firmware and chip revision. Adapters and peers that appear later are added automatically. Every 10 polls the integration repeats discovery, and it runs discovery again straight away whenever an adapter goes missing.

## Requirements

- **Linux host with raw socket access.** Home Assistant OS and Supervised work out of the box. For Docker, run the container with `network_mode: host` and `CAP_NET_RAW` (or `privileged: true`).
- **Layer-2 adjacency.** HomePlug management frames are not routed. At least one adapter's Ethernet port must be on a **VLAN / broadcast domain that reaches HA's host**, either directly or over an 802.1Q trunk. HA then reaches every other adapter in the same powerline network through that one.

### VLAN trunks

If HA's host is connected to a trunk port, pick the physical NIC and fill in the **VLANs** field. The integration adds and reads the 802.1Q tags itself, so the host needs no VLAN sub-interfaces. Existing sub-interfaces can stay; they don't interfere.

| VLANs field | Meaning |
|---|---|
| *(empty)* | Untagged only: access ports, VLAN sub-interfaces such as `eth0.20`, or the trunk's native VLAN |
| `5` or `5, 10-20` | These tagged VLANs |
| `untagged, 5` | The native VLAN plus VLAN 5 |
| `auto` | Scan untagged and VLANs 1-4094 once (about 3 seconds), then store only the VLANs where adapters answered |

Two things the switch must do:
1. **Allow the adapters' VLAN on the trunk to HA's host.** The integration can't see a VLAN that the switch doesn't send.
2. **Deliver that VLAN untagged to the adapter**, as an access port or as the native VLAN of a trunk. Adapters are expected to answer only untagged management frames on their Ethernet port.

`auto` sends about 8,000 small broadcast frames. If your switch has strict broadcast storm control, enter the VLAN IDs instead. While a tagged poll runs, the NIC is put in promiscuous mode, because some NICs otherwise drop VLANs that have no sub-interface; the kernel may log this.

## Installation

### HACS

[![Open this repository in HACS](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=charlieporth1&repository=ha-tp-link-powerline&category=integration)

Use the button, or add `https://github.com/charlieporth1/ha-tp-link-powerline` as a custom repository of type **Integration**. Then download **TP-Link Powerline (HomePlug AV)** and restart Home Assistant.

### Manual
Copy `custom_components/tplink_powerline_ctp` into `<config>/custom_components/` and restart Home Assistant.

## Configuration

*Settings → Devices & services → Add integration → TP-Link Powerline (HomePlug AV)*

| Field | Default | Meaning |
|---|---|---|
| Network interface | first interface | Physical NIC, trunk or VLAN sub-interface that reaches an adapter |
| VLANs | empty (untagged) | VLAN IDs to use on a trunk, or `auto`; see [VLAN trunks](#vlan-trunks) |
| Polling interval | 30 s | How often adapters are queried |
| Reply timeout | 1.0 s | How long to wait for each adapter's reply |
| Add even if no adapters answer | off | Create the entry anyway (e.g. adapters are unplugged right now) |

Add one entry per interface if you have several separate powerline networks. You can change the VLANs, polling interval and timeout later under **Configure**.

## Troubleshooting

- **"No powerline adapters answered"**: the chosen interface is not on the adapter's VLAN, or the VLAN is not allowed on the trunk to the HA host. You can confirm from the host with the built-in CLI (run as root):
  ```bash
  python3 custom_components/tplink_powerline_ctp/protocol.py eth0            # untagged
  python3 custom_components/tplink_powerline_ctp/protocol.py eth0 "5, 10-20" # tagged VLANs on a trunk
  python3 custom_components/tplink_powerline_ctp/protocol.py eth0 auto       # scan every VLAN
  ```
- **"Permission denied"**: the container lacks `CAP_NET_RAW` / host networking.
- **Qualcomm adapters show no rates**: some QCA firmware uses a newer `VS_NW_INFO` layout. Download diagnostics from the integration page and open an issue.
- Download **diagnostics** from the integration's ⋮ menu to see the raw values for every adapter.

## Development

```
custom_components/tplink_powerline_ctp/
  protocol.py      # raw-socket HomePlug AV client + parsers (no HA imports)
  coordinator.py   # discovery + polling, miss tolerance
  config_flow.py   # interface picker, options flow
  sensor.py / binary_sensor.py / button.py / text.py / diagnostics.py
tests/
  test_protocol.py # parser unit tests (python3 tests/test_protocol.py)
  simulator.py     # simulated Broadcom adapters; can answer real frames on a veth
```

End-to-end test without hardware (Linux, root):
```bash
ip link add plc-test type veth peer name plc-sim
ip link set plc-test up && ip link set plc-sim up
python3 tests/simulator.py plc-sim &          # 3 simulated TL-PA9020P adapters
python3 custom_components/tplink_powerline_ctp/protocol.py plc-test
```
To test a trunk, add `ip link add link plc-sim name plc-sim.301 type vlan id 301`, bring it up, run the simulator on `plc-sim.301`, and pass `301` or `auto` as the second CLI argument.

## License

MIT
