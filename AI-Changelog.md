# AI Changelog

Changes made by AI to the TP-Link Powerline (HomePlug AV) integration.

## [1.2.0] - 2026-12-19

First public release.

### Changed
- The integration domain is now `tplink_powerline_ctp`, because `tplink_powerline` is used by [crivabene/ha-tplink-powerline](https://github.com/crivabene/ha-tplink-powerline) for TP-Link's G.hn adapters. Both can be installed together.
- The display name is now "TP-Link Powerline (HomePlug AV)".

### Added
- HACS, hassfest and unit test workflows.

## [1.1.0] - 2026-12-19

### Added
- **802.1Q VLAN trunk support.** New **VLANs** field in the config and options flows: empty (untagged), IDs and ranges (`5, 10-20`), `untagged`, or `auto`, which scans every VLAN once and stores those where adapters answered. No host sub-interfaces are needed.
- The adapter's VLAN appears as a `vlan` attribute on the *Powerline connected* sensor and in diagnostics. The CLI takes a VLAN list or `auto` as its second argument.
- Integration icon (original artwork, no TP-Link logo).

### Changed
- One capture-all `AF_PACKET` socket with a kernel BPF filter replaces the two per-ethertype sockets. Linux strips the VLAN tag before per-ethertype sockets see a frame, so the VLAN ID is read from `PACKET_AUXDATA`.
- Replies must arrive on the VLAN the request was sent on. Send and receive errors surface as `PowerlineError`.

### Verified
- Against simulated adapters on an access port of a virtual trunk, with and without a host sub-interface for the VLAN, and in a temporary Home Assistant 2026.12 instance: setup, entities, rename, restart, options and unload.
- **Not yet verified on real adapters.**

## [1.0.0] - 2026-12-14

### Added
- `protocol.py`: raw-socket HomePlug AV client without Home Assistant dependencies. Broadcom message layouts come from `pla-util`, Qualcomm layouts from `open-plc-utils`.
- Config and options flows, polling coordinator with periodic rediscovery, and diagnostics.
- Sensors (average and per-peer TX/RX rates, peers, role, last restart, maximum PHY rate, coordinator, link), a connectivity binary sensor, a restart button and an adapter name text entity.
- Parser unit tests and a simulator of three Broadcom adapters that answers real frames on an interface.
