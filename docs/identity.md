# Identity, replacement, and visibility

The biggest trap for any consumer is the choice of id. The M-SERV exposes
several ids with very different stability properties. Replacement is the
relevant axis. When a module is physically swapped, which fields stay the same,
and which do not?

Authoritative sources: [`src/ampio_mqtt/models.py`](../src/ampio_mqtt/models.py)
owns the object and module models.
[`src/ampio_mqtt/_address.py`](../src/ampio_mqtt/_address.py) owns
`ModuleAddress`.

The rest of this area is on its own pages.

| Page                                               | Subject                                                                                                                    |
| -------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------- |
| [`visibility.md`](visibility.md)                   | Hidden rows and the door, the `params` bit enum, the read-only and bell markers, and deletion on the wire.                 |
| [`description-records.md`](description-records.md) | The description record in each module: the Matter tag, the location pointer, the list reply, the join rule, and the sweep. |

## Modules

| Field                     | Stable across module replacement?                                                  | Use it for                                                                                                                                                                                         |
| ------------------------- | ---------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `id` (DB autoincrement)   | **No** - assigned in `mac_global` order, reassigned when a module is replaced.     | The key of `AmpioAdminClient.modules` and the `module_id` argument of the module write methods, valid _within a single discovery snapshot_ only. Objects reach their module through `address.mac`. |
| `mac` (Designer override) | **Yes** - re-stamped onto the replacement unit so CAN logic elsewhere stays valid. | The replacement-stable per-module key. Also what the raw `ampio/from/<MAC>/...` topics are keyed by.                                                                                               |
| `mac_global` (factory id) | **No** - factory-burned, unique per physical unit, changes on swap.                | Display in diagnostics, never as identity.                                                                                                                                                         |

The M-SERV's default `mac` is `1`, which is not unique. Treat `mac` as unique
_within a single install_ (the user assigns the overrides), not globally.

A mac is a bus address, and Designer shows the field in hex. Every text this
library writes for a person therefore spells a mac in hex. `format_mac()`
returns that one form, for example `0xCB8F`. The diagnostics report, the
admission failure message, and the command-line tools all call it. A consumer
that composes its own text must call it too, so one install reads one way. The
model fields keep the integer, and `AmpioServerInfo.server_key` keeps its
decimal form.

`typ_urzadzenia` also derives two decoration fields on `AmpioModule`. `model` is
the product name from the vendored catalogue. `mounting` is the curated
form-factor class: `cabinet` (DIN rail), `wall` (panels, sensors, outdoor field
devices), or `flush` (in-box `-p` modules). It reads None for virtual,
bridge-only, handheld, and unknown codes. The classification follows Ampio's
naming convention, which no official source asserts, so it is a hand-curated
table (`device_types.MODULE_MOUNTING`). Both fields decorate the HA device info
only. The HA device topology must never branch on them.

## Objects

| Field                     | Stable across module replacement?                                                                                                                         | Notes                                                                                                 |
| ------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------- |
| `id`                      | **Yes**                                                                                                                                                   | The per-object unique id, exposed as `AmpioObject.object_key`.                                        |
| `funkcja` (channel index) | **Yes** - part of the reloaded Designer config. Not unique: if the same physical signal is exposed as several Designer objects, they share one `funkcja`. | On the admin tier, the raw report index keys on it together with `address.mac` and the report prefix. |
| `typ_komponentu`          | **Yes** - the type vocabulary (`temp`, `lin_wej`, `flaga`, ...).                                                                                          |
| `address`                 | **Yes**. `ModuleAddress(mac, channel, sf_id, sub_sf_id)`, parsed from the leaf. `mac` is the module's override mac.                                       | The module key on every tier, and the raw write address (mac, channel, and class).                    |
| `leaf_key`                | **Yes**. `leaf_<leafId>`, the physical output the object drives. Several views of one output share it.                                                    | Grouping the views of one output.                                                                     |

## Unique id: the object id (`AmpioObject.object_key`)

The recommended per-object unique id is the database object id, exposed as
`AmpioObject.object_key` (`obj_<id>`). It is unique within one M-SERV. A
consumer that holds one M-SERV uses it as it is. A consumer that holds several
M-SERVs adds a prefix of its own:

```
{prefix}_obj_{id}
```

`prefix` is an id from the consumer's own records for that M-SERV, for example
the id of its configuration entry. Do not use `AmpioServerInfo.server_key` as
the prefix. That key changes when the M-SERV unit is replaced, and the object
ids do not (see
[The M-SERV after a replacement](#the-m-serv-after-a-replacement)).

Three properties make the object id the right source:

- **Unique, always.** One id belongs to one catalogue row. The door already
  admits only unhidden, leafed rows, so no filter and no fallback are needed.
- **Available on both account tiers.** The id is the key of every catalogue
  surface. A standard account and an administrator account agree on it.
- **Stable.** Designer soft-deletes on the `config` catalogue. The `params`
  hidden bit marks a removed object, and the row stays. The autoincrement
  therefore never has to renumber. Every id stayed unchanged across years of
  configuration uploads, module replacements, and deletions.

## The leaf

A new object carries a leaf. Designer clears it when the Matter box is checked
and then unchecked. A re-check writes it back. The library does not admit a row
without one, and [`discovery-flow.md`](discovery-flow.md) describes the door.

`AmpioObject.leaf_key` (`leaf_<leafId>`) names the physical output an object
drives. It is not an identity for the object row, and it must not be used as
one.

Several Designer objects can drive one output. One view can act as a plain
relay. Another view of the same output can carry the bell marker and a pulse
time. Every such view carries the same `leafId`. A consumer keyed on `leaf_key`
therefore sees one key for several objects and loses all but one of them.

`leaf_key` answers three questions:

- **Which entities drive one output.** Two objects with equal `leaf_key` share a
  relay, a dimmer, or a roller.
- **The parse source.** `address` is read out of it.
- **The join anchor.** The description-record join matches on `address.mac` and
  `address.channel`.

## Module identity on every tier: `AmpioObject.address.mac`

The leaf embeds the owning module's override mac. `address.mac` equals
`AmpioModule.mac`, the M-SERV's override `1` included. A consumer therefore
groups entities by physical module even on the standard tier, which never
receives the module catalogue. An entry created with a standard account and
later switched to an administrator keeps its entity-to-device mapping and only
gains metadata.

Three helpers close the loop for a consumer that builds devices on
`address.mac`. `AmpioObject.is_server_owned` reads `address.mac` and marks the
objects that belong to the M-SERV itself. They anchor to the hub device
identically on both tiers. `AmpioAdminClient.mserv` returns the M-SERV's own
module row - name, model, versions. It is the row on the override mac `1`, the
mac `is_server_owned` reads. It reads None when no row is on that mac, or when
two rows share it.

`AmpioAdminClient.module_for(obj)` is one lookup on `address.mac`. It reads None
when the list carries no row on that mac, or when two rows share it.

Both are members of `AmpioAdminClient`.

## The M-SERV after a replacement

An installer replaces an M-SERV unit and restores its backup onto the new unit.
The backup carries the application database, so every object id stays the same.
The M-SERV's override mac stays `1`.

Two values change, because they name the hardware:

- `AmpioServerInfo.mac` is the factory id of the M-SERV unit. It is not the
  override mac. The new unit reports its own factory id.
- `AmpioServerInfo.server_key` is the decimal form of that mac, so it changes
  with it.

The client requests the server info again on every reconnect. After a
replacement, `server_info` holds the new key, and no event reports the change.

The key alone cannot tell a replaced unit from a different M-SERV at the same
address. A consumer that stores `server_key` decides what a new key means.
`AmpioAdminClient.mserv` and `AmpioObject.is_server_owned` read the override
mac, so they find the M-SERV on the new unit too.

## The address fields (`0_<macHex>_<sfId>_<subSfId>_<ioNo>`)

The Designer names all five segments. Its bundle builds the token, and it parses
the token back into `macGroup`, `mac`, `sfId`, `subSfId`, and `ioNo`.

`parse_module_address()` is the public form of the leaf parse. It returns a
`ModuleAddress`. It raises `AmpioProtocolError` for a token that does not have
this shape, and for an empty token. The door leaves a catalogue row with such a
leaf out of `objects` and reports it (see
[`discovery-flow.md`](discovery-flow.md#the-door)).

The library parses the mac, the `sfId`, the `subSfId`, and the trailing `ioNo`
into `AmpioObject.address`. `address.channel` reads the last segment. It covers
inputs as well as outputs. `address.sf_id` and `address.sub_sf_id` read the
third and fourth segments. A `subSfId` has meaning only inside its `sfId`.

**`sfId` is a per-leaf special-function id, not the module type.** `sfId` never
equals the module's `typ_urzadzenia` on the baseline install. Virtual cover
objects hosted on a relay module carry the roller code, so the code follows the
configured leaf class, not the host product. The low codes match the Designer
bundle's IO type enum exactly where both are known:

| `sfId`    | Leaf class                                                                          |
| --------- | ----------------------------------------------------------------------------------- |
| 3         | binary flag (`flaga`)                                                               |
| 5         | roller (`roleta_*`)                                                                 |
| 13        | heating regulator (`reg`)                                                           |
| 20        | analog input (`lin_wej`)                                                            |
| 30        | `rgbw`                                                                              |
| 67        | open-collector output (`led`/`przekaznik` on M-INOC)                                |
| 73        | M-SENS humidity, absolute pressure and loudness (`lin_wej`)                         |
| 74        | M-SENS illuminance, air quality and relative pressure (`lin_wej`)                   |
| 75        | M-SENS CO2 (`lin_wej`)                                                              |
| 76        | M-SENS temperature (`temp`)                                                         |
| 257       | binary I/O                                                                          |
| 285       | 0-10 V input (`lin_wej`)                                                            |
| 296       | `satel_alarm`                                                                       |
| 1001-1005 | bridge slots: 1001 `temp`, 1002 `bit8`, 1003 `lin_wej`, 1004 `sbit16`, 1005 `bit32` |

**`subSfId` selects a sub-function inside its `sfId`**, not a bank index. The
Designer nests the sub-functions under each special function, so a value has
meaning only in that scope. No global sub-function enum exists. The values
follow the same pattern the bundle uses:

| `sfId` | `subSfId` | Role                  |
| ------ | --------- | --------------------- |
| 257    | 1         | input (`wej`)         |
| 257    | 2         | output (`przekaznik`) |
| 296    | 3         | alarm armed           |
| 296    | 4         | alarm alarmed         |

Every single-role class uses 0. The bundle's own alarm special function names
sub-function 1 as input, 2 as output, 3 as armed, and 4 as alarmed. The rows
above show the same pattern.

`sfId` thus carries a tier-independent function-class signal (it rides the
app-sync catalogue the standard tier receives), but it cannot replace the module
type code. Both tables are coverage, not a specification, so an unlisted code
proves nothing. `kind` reads `typ_komponentu`, `interpretacja` for `lin_wej` and
the numeric value types, and `address.sub_sf_id` for `satel_alarm`.
`address.sf_id` enters `kind` for `lin_wej` only. The M-SENS classes 73, 74 and
75 select the M-SENS map. Any other class makes it a `value_<n>` slot (see
[`classification.md`](classification.md)). The raw bridge reads `address.sf_id`
for `przekaznik` objects only. A leaf of class 67 reports on the `a` prefix. Any
other class reports on `o`. [`panel-writes.md`](panel-writes.md) describes which
writes ride the raw frame and which stay on `/api`. See also
[`raw-channel-bridge.md`](raw-channel-bridge.md).
