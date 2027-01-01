# Description records

This page continues [`identity.md`](identity.md) with the record each module
holds for its outputs.

## The Matter device type tag (the `type` column)

The Designer "Description in device" panel lets the installer tag an output with
a Matter device type. Examples are "Lighting - On-off light" and "Plugs - Pump".
The tag lives in the module itself, as one per-output entry of the module's
description record: `{descType, outNo, outLoc, outType, desc}`. Designer writes
that record as base64, in the frame layout below, over
`device_api/to/<macHex>/descriptions_wr`. It also mirrors `outType` into the
object row's `type` column on both catalogues, as a decimal string (`"256"` =
0x0100). The library parses that mirror into `AmpioObject.matter_device_type`.
That field is a pure catalogue fact. The sweep never changes it.

Assignment and exposure are two independent facts. `type` is the device-type
assignment. `params` bit 37 is the Matter-bridge exposure opt-in, and a row can
carry a `type` with bit 37 clear. The tag is installer intent. It is the one
wire signal that separates a relay for a light from one for a plug or a pump. It
is also opt-in per output: untagged rows read `None`, so `kind` (from
`typ_komponentu`) stays the fallback classification.

The vocabulary is the standard Matter device type table, exactly as the Designer
bundle embeds it:

| Group                 | Device types                                                                                                                                            |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Lighting              | 0x0100 On-off light, 0x0101 Dimmable light, 0x010C Color temperature light, 0x010D Extended color light                                                 |
| Plugs                 | 0x010A On-off plug-in unit, 0x010B Dimmable plug-in unit, 0x0303 Pump                                                                                   |
| Switches and controls | 0x0103 On-off light switch, 0x0104 Dimmer switch, 0x0105 Color dimmer switch, 0x0304 Pump controller, 0x000F Generic switch                             |
| Sensors               | 0x0015 Contact, 0x0106 Light, 0x0107 Occupancy, 0x0302 Temperature, 0x0305 Pressure, 0x0306 Flow, 0x0307 Humidity, 0x0850 On-off, 0x0076 Smoke/CO alarm |
| Closures              | 0x000A Door lock, 0x000B Door lock controller, 0x0202 Window covering, 0x0203 Window covering controller                                                |
| HVAC                  | 0x0300 Heating/cooling unit, 0x0301 Thermostat, 0x002B Fan, 0x002D Air purifier, 0x002C Air quality sensor                                              |

The description record in the module is authoritative for the tag. The `type`
column mirror lags it. An output tagged 256 (0x0100) in the description record
can still show an empty `type` column. `AmpioAdminClient.resolve_records()`
reads the description record into `AmpioAdminClient.records`, one
`DesignerRecord` per object id. The tag lands in the entry's
`matter_device_type`, the location name in its `location`, and the entry's own
description string in its `desc`. The column mirror stays in
`AmpioObject.matter_device_type`. The consumer picks which one to trust.

## The Designer location (per-output `outLoc`)

The Designer "Lokalizacja" dropdown sits on an output's "Description in device"
panel. It writes a second pointer into the same per-output entry as the Matter
tag above. `outLoc` indexes the locations name table (request keyword
`locations` on the admin `config` surface, `{id, opis_menu, opis_rozwiniety}`
rows), and 0 means unassigned. A read-back needs the same description record the
Matter tag lives in, because Designer does not mirror `outLoc` to the object
catalogue. The DB row's `lokalizacja` column reads 0 for every object on the
baseline install. `outType` differs: the `type` column does mirror it, with the
lag noted above.

### The list request/reply pair

The request and reply topics, the reply shape, and the per-module `get_data`
pair are in [`protocol.md`](protocol.md). The reply's `descriptions` field is
base64 of the module's full description record, and `macUser` is the override
every leaf embeds. The library reads the list reply, which carries every
module's blob in one message.

The blob decodes into repeated little-endian frames:

```
[len:2][descType:2][outNo:2][outLoc:2][outType:2][utf8 desc]
```

`len` counts the whole frame, header included. A frame whose `len` is below the
10-byte header ends the walk, and so does a frame that runs past the end of the
blob. The remainder is unreadable either way.

A cleared entry stays in the record. Designer rewrites the frame in place with
`outLoc` 16383, `outType` 0, and the placeholder description `.`. The frame
count never changes. The library reads all three sentinel values as absent.

A module keeps the frames of one class together. If a write puts a new frame at
the end, a read gives it back after the other frames of its class. So a read can
give the frames in another order than the write, with the same content. The
order of the classes differs from module to module.

`descType` is the description class the frame belongs to (the Designer web
bundle's enum):

| Value | Name                                                                 |
| ----- | -------------------------------------------------------------------- |
| 1     | DEVICE_NAME                                                          |
| 3     | OW                                                                   |
| 6     | FLAG_BIN                                                             |
| 7     | FLAG_U8                                                              |
| 8     | FLAG_I16                                                             |
| 10    | INPUTS                                                               |
| 12    | OUTPUTS                                                              |
| 14    | IN_U8                                                                |
| 15    | MLED                                                                 |
| 16    | OUT_OC_U8                                                            |
| 17    | MRT                                                                  |
| 20    | SCREEN_NO                                                            |
| 22    | FLAG_BIN_SIMPLE                                                      |
| 23    | SatelZone                                                            |
| 24    | SatelInput                                                           |
| 25    | SatelOutput                                                          |
| 26    | ROLLER                                                               |
| 34    | (the RGBW output class - no symbolic name recovered from the bundle) |
| 81    | LED_WW_CNT                                                           |

### The module-level record (`AmpioAdminClient.module_records`)

The record's one DEVICE_NAME frame (descType 1) describes the module itself. Its
`desc` is the module name, and its `outLoc` is the module-level "Lokalizacja" -
where the module is mounted, not where its loads are. `resolve_records()` reads
it from the same reply into `AmpioAdminClient.module_records`, one
`ModuleRecord` per mac. The entry's `location` is the mounting location and its
`desc` the module name from the description record. Every module that answered
has an entry. A record without the frame gives an entry whose fields read None,
and an `outLoc` of 0 reads unassigned. The module answered, so None is
authoritative. A pointer with no name in the location table also reads None. On
the baseline install the installer tagged the wall devices this way, and left
the cabinet modules untagged. An M-SENS and three M-DOT panels carry room names.

### Module capabilities (`AmpioAdminClient.capabilities`)

The same reply carries `supportedFunctions`, a base64 blob of 2-byte pairs. Each
pair is a function id and the number of channels the module has of that
function. `resolve_records()` decodes it into `AmpioAdminClient.capabilities`,
one `{function id: channel count}` map per mac.

The mapping is keyed by the raw function id. The `ModuleFunction` enum names the
ids that a module on the baseline install advertises. An id without a member
still reads through under its number, so a module with a function this library
does not name loses nothing.

The value is a channel count, not a flag. On a touch panel the `BACKLIGHT_RGBW`
count is the number of touch fields:

| Module         | `BACKLIGHT_RGBW` count |
| -------------- | ---------------------- |
| 18-field M-DOT | 18                     |
| 9-field M-DOT  | 9                      |
| 4-field M-DOT  | 4                      |
| 2-field M-DOT  | 2                      |

On the baseline install the count matches the model name on all 12 panels. The
two facts are independent: the model name comes from the device type table, and
the count comes from the module itself.

A blob that is absent, not base64, or of odd length gives an empty map, and the
module keeps its description record. Capabilities are additive, so an unreadable
capability blob must not cost the descriptions. An empty map decoded from a
readable blob is authoritative. That module advertises nothing.

### Panel settings (`AmpioAdminClient.panel_settings`)

A module's record also carries `params`, a base64 blob of its stored settings.
On a touch panel the blob opens with the settings the Designer groups under
"Touch fields and statuses". The rest of the blob holds power-on defaults for
the module's outputs and flags, which the library does not read.

`resolve_records()` decodes the panel section into
`AmpioAdminClient.panel_settings`, one `PanelSettings` per mac. These are the
panel's configured defaults. They are what it returns to after a restart.

The section is laid out by the touch field count, which the library takes from
the module's own `BACKLIGHT_RGBW` capability. For a panel with N fields and a
mask width M of `ceil(N / 8)` bytes:

| Offset     | Size | Setting                                             |
| ---------- | ---- | --------------------------------------------------- |
| 0          | 4    | Touch field color, red, green, blue, white          |
| 4          | 3    | Status color, red, green, blue                      |
| 7          | N    | Light signal, one byte per field                    |
| 7 + N      | 1    | Beep time                                           |
| 8 + N      | M    | Sound signal, one bit per field                     |
| 8 + N + M  | M    | Backlight activity, one bit per field               |
| 8 + N + 2M | M    | Multitouch lock, one bit per field                  |
| 8 + N + 3M | 1    | Whether the panel reports simultaneous touch counts |
| 9 + N + 3M | 2    | Seconds before dimming, then the dimmed brightness  |

Every mask reads least significant bit first, so bit 0 is field 1. Backlight
activity decides whether a field's icon is backlit at all. If the bit is clear,
the icon stays dark. The status indicator still reacts to a touch and the buzzer
still sounds, because those ride their own masks. `PanelLightSignal` names the
light signal values.

The Designer labels the beep column milliseconds, but the panel's own buzzer
frames count 10 ms ticks, so the unit is not proven. The library passes the
stored value through verbatim.

Only a board whose layout is live-proven resolves. The Designer keys the layout
by `(typ_urzadzenia, wersja_pcb)`, and other boards differ. An older revision
puts the touch field color at offset 1 as three bytes with no white channel, and
it shifts the masks. Reading one of those with this layout produces confident
wrong values, so an unlisted board gets no entry. The proven boards are the
M-DOT-2, M-DOT-4, M-DOT-9, and M-DOT-18.

### Cover parameters (`AmpioAdminClient.cover_parameters`)

A module's record carries `params`, a base64 blob of its stored settings. Part
of that blob holds the travel configuration of every roller channel the module
drives. `resolve_records()` decodes it into `AmpioAdminClient.cover_parameters`,
one `CoverParameters` per cover object id. These are the values the Designer
shows under "Roller blinds parameters".

The section holds one group of fields per channel, interleaved by field rather
than by channel. The Index column counts from the start of the section. For a
board with `N` channels, and for channel `t` counted from zero:

| Index     | Size | Setting                                          |
| --------- | ---- | ------------------------------------------------ |
| `t`       | 1    | Work mode: 0 plain, 1 slats                      |
| `N + 2t`  | 2    | Opening time, in seconds                         |
| `3N + 2t` | 2    | Closing time, in seconds                         |
| `5N + t`  | 1    | Additional calibration in percent, 0 to 50       |
| `6N + 2t` | 2    | Slat movement time, in 10 ms ticks               |
| `8N + t`  | 1    | Reversal lag, in 10 ms ticks                     |
| `10N + t` | 1    | Motor start lag, same direction, in 10 ms ticks  |
| `11N + t` | 1    | Motor start lag, other direction, in 10 ms ticks |

Every two-byte field reads least significant byte first. The library multiplies
the tick fields by 10 and names them in milliseconds. Travel time keeps seconds,
because the module stores whole seconds. Calibration stores the percent value as
the Designer displays it, from 0 to 50. Its effect on travel is not proven.

A board holds either 12 or 10 bytes per channel. A 10-byte stride ends the
section after the reversal lag, so both motor start lags read None there and the
Designer hides them. The byte range `9N` to `10N - 1` has no label on either
board, and the library does not read it.

An object joins its channel the same way it joins its description record. The
key is `address.channel`. Either cover kind joins the same way, so a cover
carries the same values whichever type the app has it set to.

Only the two roller kinds carry these values. If the app changes an object to
another kind, the library drops its entry. The object keeps no entry until a
later sweep joins it again.

Only a board whose layout is live-proven resolves. The Designer keys the layout
by `(typ_urzadzenia, wersja_pcb)`, and the boards differ in the offset, the
channel count, and the stride. Reading one with another's layout produces
confident wrong values, so an unlisted board resolves nothing. The proven boards
are the M-ROL-4s and the M-REL-2.

The channel count comes from the layout and not from the module. The M-ROL-4s
reports no roller capability at all, so its own report cannot supply the count.
Where a module does report one and it disagrees with the layout, the module
resolves nothing rather than guessing.

`AmpioObject.block` is a different fact. It is the live roller lock the module
pushes, and it reports which directions the lock blocks. The fields here hold
the configuration, and the two never describe each other.

### The join rule

An object joins its entry through
`(DESC_TYPE_BY_KIND[typ_komponentu], address.channel)` within the record of
`address.mac`. `address.channel` is the last `leafId` segment, and it is the
Designer's own channel key. `DESC_TYPE_BY_KIND` ships only these pairs:

- `przekaznik` -> 12 (OUTPUTS)
- `roleta_procenty` and `roleta_lamelki` -> 26 (ROLLER)
- `led` -> 16 (OUT_OC_U8)
- `rgbw` -> 34
- `ledww` -> 81 (LED_WW_CNT)
- `flaga` -> 6 (FLAG_BIN)

A channel index repeats across classes by design, so a frame at the right index
in another class proves nothing on its own. The object name is the proof. Every
leafed flag on the baseline install has a class-6 frame at its channel. That
frame carries the object's own name wherever a name is set. A kind outside the
table (`bit32`, `lin_wej`, `satel_alarm`, `temp` among them) resolves no
location, because no class was proven for it. The join keys on `address.mac`
against the reply's `macUser`, and it needs no module catalogue row.

### Coverage

One rule reads every dataset. Present means the module answered a sweep and
carries the entry. Absent with the mac in `last_sweep.answered_macs` means the
module answered and carries no such entry, for a kind the join table lists. That
answer covers the objects the catalogue lists when the sweep runs. It stays true
until the next sweep, or until the catalogue moves the object to another leaf.
If the catalogue admits an object after the sweep, that object needs another
sweep before absence answers for it. Absent with the mac not answered means not
known. Absence in `cover_parameters` or `panel_settings` can also mean the
library has not proven that board's layout. A sweep replaces every entry of
every mac it answered, and `RecordSweepCompleted` fires once per sweep with the
`RecordSweep` the call returned. `answered_macs` names every module the list
reply listed with a readable entry. A listed device is left out of
`answered_macs` when its `macUser` or `macProd` does not parse. An absent, null
or empty `descriptions` field counts as an empty answer. Any other
`descriptions` value that is not a readable base64 string also leaves the device
out. If such a module is catalogued, it lands in `silent_macs`, together with
the catalogued modules the reply left out. The M-SERV's own row is a device like
any other in both sets.

An entry leaves with the row it belongs to. An object that leaves the catalogue
drops its `records` and `cover_parameters` entry. An object whose leaf moves to
another address drops the same two entries until the next sweep. A module that
leaves the list drops its `module_records`, `capabilities` and `panel_settings`
entry.

A sweep changes no model field. It dispatches no `ObjectUpdated` and no
`ModuleUpdated`, so a consumer that reads a dataset refreshes on
`RecordSweepCompleted`.

Two module rows on one override mac have no usable module identity. The admin
door admits neither row (see [`discovery-flow.md`](discovery-flow.md)). A sweep
reads each module's own reply, so `records`, `module_records` and `capabilities`
can still carry entries on the shared mac. `cover_parameters` and
`panel_settings` need the catalogue row for the board layout, so they carry
nothing. The installer gives each module its own mac in Designer, and a consumer
fixes the install rather than reading around the gap.

One request returns every record. The `timeout` argument bounds each of the two
replies, the name table and the list, so the call ends within twice that. A
reply that never arrives raises `AmpioTimeoutError`.

### Tier gate

The whole `device_api` tree is admin-only, exactly like the raw tree. A standard
account gets silence on both the subscribe and the request. `resolve_records()`
is a member of `AmpioAdminClient` alone, so a standard client cannot call it.
