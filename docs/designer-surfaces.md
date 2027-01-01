# Designer surfaces

This page continues [`protocol.md`](protocol.md) with the legacy bridge
endpoints and the surfaces the Designer itself uses.

[`designer-logic.md`](designer-logic.md) covers the logic that the Designer
stores in the modules.

## Legacy CAN bridge surfaces

Two request/response endpoints predate the `fromDB` catalogues. The Node-RED
palette (`node-red-contrib-ampio`) is their public consumer. Both are
admin-gated like the rest of the `ampio/to` tree.

**Module discovery** - it still answers on the baseline install. Publish `1` to
`ampio/to/can/dev/list`. The reply arrives, not retained, on
`ampio/from/can/dev/list`:

```json
{"devices": [{"mac": "C0DE", "user_mac": "1", "typ": 10, "pcb": 7,
              "date_prod": ..., "protocol": 23, "soft_ver": ...,
              "name": "<base64>"}]}
```

Macs are uppercase hex strings, and `user_mac` is the override (the M-SERV
reports its factory mac with override `1`). `typ` is the same enumeration as
`typ_urzadzenia` - every code on the baseline install resolves in
`_devtypes.json`. Older firmware wrapped the list as `{"s": ..., "d": [...]}`
with per-module capability counts (`i`, `o`, `a`, `au`, `t`, `f`). Both are
gone. Its value: a module enumeration independent of the `fromDB` config
surface, usable as a resolver cross-check.

**Per-module descriptions** - the palette documents it as an empty publish to
`ampio/to/<MAC>/description`, answered on `ampio/from/<MAC>/description` with a
JSON object keyed `<descType>_<index>` (base64 names). The palette reads
descTypes 12, 13, 16, 17 for outputs, 6 for flags, and 21 for IR. It indexes
descTypes 11, 13, 15, 17 from 256. On the baseline install the surface is
**dead**: no reply and nothing retained, for either mac case, an empty payload,
and a wildcard reply subscription. Read names through the `device_api` record
instead (see [`description-records.md`](description-records.md)). The palette's
contract is recorded here for older bridge firmware only.

## The Designer's own surfaces

The Designer (served by the M-SERV, bundle at `/assets/index-*.js`) is an
ordinary MQTT client of the same broker. Everything it does is observable and
reproducible.

**Transport.** Plain MQTT over websocket via mqtt.js, one connection for
everything. Locally that is `ws://<host>:9001` (alongside TCP 1883). Through
Ampio's cloud it is
`wss://<device_id>-0.<cloud-domain>:6214/?_cloud_access_token=...`, plus a
support tunnel on `cloud3.ampio.com`. Connect options: MQTT 3.1.1,
`keepalive: 180`, `clean: true`, `reconnectPeriod: 2000`, no will, QoS 0
throughout. The publish wrapper drops messages while disconnected instead of a
queue.

**Surfaces.** The Designer never publishes to the `ampio/control/<user>/api`
command surface - the `/api/set` strings in the bundle are only the embedded
OpenAPI spec. It works on:

- Config reads and saves: `ampio/control/admin/config/...`, with replies on
  `ampio/fromDB/admin/config/#`. This includes the `save/leaves` table. The
  table maps a binary output leaf (class 257) to command function 48 = `0x30`,
  and an open-collector leaf (class 67) to `0x32`. These are the frames
  documented under Panel outputs in [`panel-writes.md`](panel-writes.md). When a
  Designer page loads, it saves the tables `devices` and `leaves` by itself.
- The `device_api` tree: `get_data`, `name_wr`, `descriptions_wr`,
  `conditions_wr`, `linked_conditions_wr`, `firmware_wr`, `mac_user_wr`,
  `ow_search`, plus the broadcast helpers (`list`, `discover`, `version`,
  `alive`, `devices_log`).
- The JSON-RPC pair
  `rpc/v1/ctx/admin/{call,response}/com.ampio.mserv.rpc.mqtt.restricted` (and a
  `.system.restricted` twin). Its methods include `device_raw_api`,
  `config_get`/`config_set`/`config_reload`, `sf_get`, and `params_set`, with
  [`devices_status`](protocol.md#module-state-devices_status) notifications.
- Raw CAN writes: `ampio/to/<machex>/raw` and `rawf`, hex-encoded frames. The
  live-control vocabulary is the generic output write
  `[0x30, 0xF9, value, channel]`, DALI set `[57, 0xF9, ch, val]`, and the module
  identify pair `[0x7E, 1|0]`. The identify pair is behind the Devices tab's
  "Identify device" button (Module identify in
  [`panel-writes.md`](panel-writes.md)). MLED-capable panels add an MLED family
  `[54, 0xDF, 1|2|3, ...]`, and flash config transfer is
  `[dst, 0xFB|0xFC, blockLo, blockHi, ...]`. The Designer also sends raw CAN
  frames to `hw/out` (first byte the send-with-id opcode, then `0x80|len`, a
  32-bit CAN id, and the data). The module restart is one of these frames
  (Module restart in [`panel-writes.md`](panel-writes.md)).
- Flag writes carry their own function, `0x16`. An `/api` flag write makes the
  M-SERV emit six `hw/out` frames to the module that owns the flag. They are
  parts 0 to 5 of `[0x16, part, b, b]`. The parts reassemble to a header, a
  32-bit flag mask, and one value byte (`FF` on, `00` off). The mask bit is the
  0-based flag index, one below the 1-based raw `f` channel, the same rule
  outputs follow (see Panel outputs in [`panel-writes.md`](panel-writes.md)). A
  verbatim replay of those frames drives the flag, but only through `hw/out`,
  because `ampio/to/<machex>/raw` and `rawf` drop function `0x16` while they
  accept `0x30`. The replay is also slower than `/api`, with six publishes
  against one and a median state echo of 68 ms against 40 ms. The library
  therefore keeps `/api` for flags.
- Raw feeds: `fc` / `fcocb`, `ampio/from/+/raw`, and the same `ampio/from` state
  tree this library consumes. The `raw` leaf feeds the Designer CAN packet
  monitor. Designer decodes two of its frames: the family-9 subtype-1 frame that
  carries a module's IPv4 address, and the MLED events (family 54, second byte
  `0xDF`). The leaf itself is described in
  [`raw-channel-bridge.md`](raw-channel-bridge.md).

## How the Designer saves the logic

A module holds its rules in the condition container, and the linked states of
the rules in the link table. It holds the names of its channels and flags in the
description list. The M-SERV holds the name of each rule in its `data` table.
This section gives the messages of a save, as seen for a relay module with
protocol 23.

A save of a new rule with one link sends these messages, in this order:

| Order | Topic                                      | Payload                                           |
| ----- | ------------------------------------------ | ------------------------------------------------- |
| 1     | `ampio/control/admin/config/save/data`     | `{"List": [...]}` with the changed `data` rows.   |
| 2     | `device_api/to/<mac>/conditions_wr`        | The whole condition container, in base64.         |
| 3     | `device_api/to/<mac>/linked_conditions_wr` | The link table, in base64, directly after step 2. |

`<mac>` is the factory mac of the module in lower-case hex. The condition
container is all records of the module, then one `0xFF` byte as the terminator.
The link table has no terminator. Designer does not wait for the status of the
container before it sends the link table.

A save that only names a flag sends one message, and it starts no rule. Designer
sends the whole description list of the module to
`device_api/to/<mac>/descriptions_wr`, in base64 and without a terminator.

**The data row.** A row is `{id, type: null, value, key, modifiedOrNew: 1}`.
`key` is the [description key](designer-logic.md#what-the-library-reads) of the
rule. `value` is base64 JSON with the key `created`, a time in milliseconds. For
a rule with a name, the key `description` holds the name. A new row takes the
highest `id` plus one. The M-SERV answers `0` on
`ampio/fromDB/admin/config/statusSave/9`.

When somebody changes a rule, its description key changes too. Designer moves
the row of the rule to the new key and keeps the `id`. The old key then has no
row.

**The status of a module write.** It comes on
`device_api/from/<MAC>/status/<name>/0`. `<MAC>` is the factory mac in
upper-case hex, and `<name>` is the last part of the write topic. Designer
ignores the last part, `/0`. The payload is JSON such as `{"p":100,"s":0}` with
a newline. `p` is the progress in percent, and `s` is the status. A write
succeeded when `p` is 100 and `s` is 0 or more. A negative `s` means that the
write failed, also when `p` is less than 100. A write can send one message at
`p` 0 and one at `p` 100, or the last message only. The M-SERV does not retain
these messages.

Some seconds after the answer on `statusSave/9`, Designer publishes `refresh` to
`ampio/control/admin/data`.

**The answer of an open page.** After each message on
`device_api/from/<MAC>/info`, an open Designer page publishes to
`ampio/control/admin/config/save/device/<mac>/<group>`. This takes some
milliseconds. `<mac>` is the factory mac in decimal here. No other client is
known to publish on this topic. So a client that reads a module with `get_data`
can see that a Designer page is open.

[`LogicWriter`](account-tiers.md#what-ampioadminclient-adds) differs from
Designer on purpose. It writes the names of new flags before any rule. It sends
the link table before the rules. If a run stops between these two writes, the
module has its old rules and some unused links. It has one write open at a time.
After each module write, it waits for the last status and then asks the module
with `get_data` what it holds. The device list cannot show this, because it is a
[copy of what was sent](protocol.md#module-description-records-device_api). It
compares the names of the channels without their order, because a module gives
them back in
[an order of its own](description-records.md#the-list-requestreply-pair). It
does not start to write while a Designer page is open. It saves the rule names
after the modules. It does not send `refresh`, because that makes the M-SERV
publish the data of every account again.
