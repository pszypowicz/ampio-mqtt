# Object classification

The `data/devices` payload returns one row per logical object. The library
classifies each object the door admits into exactly one kind (see
[`visibility.md`](visibility.md)). The kinds are `SensorKind` (sensor-side
platforms), `InputKind` (binary or boolean platforms), `OutputKind`
(controllable platforms), and `ThermostatKind` (the `reg` temperature
controllers, climate platform).
`classify(typ_komponentu, interpretacja, address)` in
`ampio_mqtt.classification` returns it. A component type is a measurement, a
boolean input, something controllable, or a thermostat, and never two of these.
The four kinds are thus alternatives, not optional slots on the object.

The tables themselves live in
[`src/ampio_mqtt/classification.py`](../src/ampio_mqtt/classification.py) and
are not repeated here. Each row of `TYPE_PROFILES` covers one known
`typ_komponentu`. It gives the kind and the raw-bridge channel prefix.
`_LIN_WEJ_BY_INTERP` maps a `lin_wej` object's `interpretacja` to its
measurement on the M-SENS leaf classes. The `OutputKind` flags say which command
verbs an output answers, and `InputKind.switchable` says the same for an input.
`pulsable` sits on both classes. It says whether a `setValue` time argument
reverts the object, and `AmpioObject.pulse_ms` gates on it. A type absent from
`TYPE_PROFILES` still classifies, as the generic value sensor. A `lin_wej` whose
number names no M-SENS measurement classifies as a `value_<n>` slot.

## Wire notes the tables cannot carry

- `reg` state is the running flag. The rich climate readback (measured and
  target temperature, mode, cooling) is `AmpioObject.thermostat`.
- `wej` is the per-channel physical-input object the Designer creates for a
  wired button. Its per-object payload is 255 pressed / 0 released. Its
  `interpretacja` mirrors `funkcja` (the channel number), so it refines nothing.
  It is read-only, so `switchable` is False (see [`commands.md`](commands.md)).
- `flaga` is the one input that answers the switch verbs, so `switchable` is
  True. A consumer can model a writable flag as a switch. See
  [`commands.md`](commands.md).
- `flaga_liniowa` and `flaga_liniowa16` are the analog flags, the module's own
  u8 and signed 16-bit variables. Both answer `setValue` and neither answers the
  switch verbs, so `switchable` is False and `value_range` carries the width: 0
  to 255, and -32768 to 32767. Respect the range. The M-SERV does not refuse an
  out-of-range write. It truncates the value to the field width, so a 300 on a
  u8 flag lands as 44 with no error. `AmpioClient.set_value` refuses such a
  value before the wire. Neither flag honors a `setValue` time argument. Both
  take the timed form, set the value and hold it, so `pulsable` is False and
  `AmpioClient.set_value` refuses a `pulse_ms` for them.
- If you set a cover's type to "blinds - slats" in the Ampio app, the app writes
  `roleta_lamelki`. The same cover reads back as `roleta_procenty` while it is
  set to "blinds - percentage". Only the slats variant reports a `lammel` angle
  in its state payload, exposed as `AmpioObject.lammel`. Both variants report a
  `block` lock, exposed as `AmpioObject.block`. A locked cover refuses commands
  in the blocked direction (see [`commands.md`](commands.md)). No cover type
  answers `setValue` in either form, so `cover` is also the predicate that makes
  `AmpioClient.set_value` refuse and name `set_roller_pos()`.
- `rgbw` is the one output that ignores the whole `turnOn`/`turnOff`/`switch`
  family. The replay pattern Ampio's own consumers use for on/off is in
  [`commands.md`](commands.md).
- `ledww` is a warm/cold white light, which Designer labels "LEDWW". Its state
  packs two axes into one 16-bit value, `power | coldness<<8`, read as
  `AmpioObject.cct`. It answers `switch` but ignores `turnOn`, `turnOff`, and
  the plain `setValue`. That is why `switchable` and `toggleable` are two flags:
  no single flag can say that one verb of the family works. A timed `setValue`
  is not ignored. It sets the power, writes 0 into the coldness axis and never
  reverts, so `pulsable` is False too. `coldness` is the raw byte the wire
  carries and not a temperature in kelvin. The reason is that a non-DALI
  object's `min` and `max` columns read 0 and 255. See
  [`commands.md`](commands.md).
- `bit8`, `bit16`, `sbit16`, and `bit32` are the integer sensor slots an
  M-CON-485 lands a Modbus reading in. Designer names them `bit 8`, `bit 16`,
  `sbit 16[+/-]`, and `bit 32`. All four classify into the open
  `value_<interpretacja>` family. The kind carries no unit and no device class,
  because what a slot holds is the installer's choice. `AmpioObject.unit` and
  `AmpioObject.decimals` serve what Designer stores for the object (see below).
- `lin_wej` is a linear input. Designer writes one number into both `funkcja`
  and `interpretacja`. The number is the leaf channel plus one, plus an offset
  that the leaf class sets. The three M-SENS leaf classes set the offsets 0, 3
  and 6, so their channels read 1 to 7 and each number names a measurement.
  Class 73 holds humidity, absolute pressure and loudness. Class 74 holds
  illuminance, air quality and relative pressure. Class 75 holds CO2. The M-SENS
  map applies on these classes only. Designer also creates a `lin_wej` for a
  generic analog input (class 20), a 0-10 V input (class 285) and a bridge slot
  (class 1003). A gateway module such as an M-CON-485 lands a Modbus register in
  a bridge slot. These classes set no offset, so the number is the channel plus
  one. Thus such an object classifies into the open `value_<interpretacja>`
  family, the same as the integer slots. Its unit is the one Designer stores.
- `satel_alarm` is the armed and alarmed pair of an alarm partition. The prefix
  is not Satel-specific: a Jablotron behind an M-CON lands here too. The
  catalogue row cannot tell the two halves apart, because both carry the same
  `typ_komponentu`, `funkcja` and `interpretacja`. Only the leaf sub-function
  differs, 3 for armed and 4 for alarmed, so this is the one type that
  classifies on `AmpioObject.address.sub_sf_id`. Designer marks both halves
  read-only. The alarmed half also reads 1 through the panel's exit delay, so it
  is not a safety indicator on its own. A sub-function outside those two
  classifies as the base `alarm` kind. The `arm` and `disarm` verbs still reach
  the armed half (see [`commands.md`](commands.md)).
- Ampio's vocabulary also carries `rgb`, `rgbww`, `ac`, `radio`, and `ip_radio`
  - types absent from `TYPE_PROFILES` that classify as the generic value sensor.

## Units and display precision

The kind tables fix a unit for the known measurements only (`temp` and the
M-SENS `lin_wej` map). The open `value_<n>` family carries none. Designer stores
the installer's choice per object, and the library serves it on two columns and
two derived properties.

- `AmpioObject.url` is Designer's "Unit" field, verbatim. The Dictionary
  dialog's "Add unit to description" writes the same column. Designer writes a
  single space for "without unit". An object group carries null, because the
  editor offers no unit field, and the parse reads that null as empty.
- `AmpioObject.format` is Designer's "String format" field, verbatim. It is a
  printf conversion, and the dropdown appends the unit after it (`%.1f V`). A
  hand-typed format can hold the unit while the "Unit" field stays empty.
- `AmpioObject.unit` is the text after the last conversion in `format`, else the
  stripped `url`, else None. Designer's editor states that the format overwrites
  the unit. If the two disagree, the format tail wins.
- `AmpioObject.decimals` is the explicit precision of a fixed-point conversion
  (`%.3f` reads 3). Every other conversion reads None.

Both properties read None on every kind but a sensor. An output has no
measurement to label. Both columns reach the standard tier. `format` rides
`data/devices`, and `url` rides the unfiltered `data/params_devices` table.

The unit a kind fixes and the unit Designer stores are separate facts. On a
`lin_wej` air-quality object the kind says no unit, and Designer can say `IAQ`.
A consumer picks which one it shows.

Designer's "Divide by" checkbox lives in the Dictionary dialog, not on the main
form. It sets `params` bit 5 and stores the divider in the `max` column. The
M-SERV applies the divider to the published state. A slot that holds 37 with
"Divide by" 100 arrives as `"state": "0.370000"`. The library needs no scale
logic of its own, and it reads neither the bit nor the divider. Designer sets
"Divide by" 10 on a generic analog input, a bridge slot and a hand-added
`lin_wej`. It sets "Divide by" 100 on a 0-10 V input. An M-SENS `lin_wej` gets
no divider. The divider explains the float noise on the inputs that carry one.

## Platform shapes

This table gives the consumer-side platform shape for each `OutputKind.key`. It
is guidance only, and the library does not encode it.

| `OutputKind.key` | Platform shape                              |
| ---------------- | ------------------------------------------- |
| `relay`          | switch                                      |
| `dimmer`         | light with brightness                       |
| `rgbw`           | light with RGBW color                       |
| `cct`            | light with brightness and color temperature |
| `cover`          | cover, open/close/stop only                 |
| `cover_position` | cover with position                         |
| `cover_tilt`     | cover with position and slat tilt           |

`AmpioObject` carries these read helpers for the platform shapes above. `is_on`
reads `state` as a boolean for inputs and outputs. It is off for None, an empty
string, or `"0"`, and on otherwise. `numeric_value` reads `state` as a float for
sensors. It is None for a missing, unparseable, or non-finite value. `position`
is the travel percent of a position-capable cover, 0 closed to 100 open. It is
None for any other kind, and for a value that is not an integer in 0-100.
`supports_tilt` says whether the object has a slat axis. `updated_at` is the
epoch time of the report `state` came from. It is the M-SERV's own `on` stamp,
or the local receive time for a raw edge, which carries no stamp. It is None
until a stamped report arrives. A snapshot row without a stamp can set `state`
and leave `updated_at` None.

## The kind-key vocabulary

`SENSOR_KIND_KEYS`, `INPUT_KIND_KEYS`, `OUTPUT_KIND_KEYS`, and
`THERMOSTAT_KIND_KEYS` export every static `kind.key` the library can emit. They
derive from `TYPE_PROFILES` and the `lin_wej` map at import time, so they cannot
drift. One key family embeds `interpretacja` and stays open.
`SENSOR_KIND_KEY_PREFIXES` (`value_`) names it. A consumer maps `kind.key` to
its own entity descriptions. Its CI must assert that every exported key is
either mapped or deliberately excluded. Each open prefix counts as one decision.
Then a library upgrade that adds a kind fails a test instead of a silent drop of
entities. The M-SERV's own Matter bridge omits an object whose type it does not
map.

## What classification keys on (and what it ignores)

Classification uses exactly four wire fields:

- `typ_komponentu` is the object type and the primary discriminator. It alone
  decides the kind class: sensor, input, output or thermostat.
- `interpretacja` is a refinement. For a `lin_wej` on an M-SENS leaf class, it
  selects the measurement that the map holds for its number. For every other
  `lin_wej`, and for `bit8`, `bit16`, `sbit16`, and `bit32`, it names the
  `value_<n>` key.
- `sub_sf_id` is a refinement for `satel_alarm` only, read from
  `address.sub_sf_id`. It names the armed half or the alarmed half.
- `sf_id` is a refinement for `lin_wej` only, read from `address.sf_id`. The
  M-SENS classes 73, 74 and 75 select the M-SENS map. Any other class makes the
  object a `value_<n>` measurement.

It does not use:

- `name`, the `opis_menu` column, which is for display only. A consumer uses it
  as the entity's friendly name, and it never affects the kind. A renamed
  channel does not change what it is.
- `funkcja`, the physical channel index within the module. It routes raw channel
  events to the object, and it never affects the kind. It is not part of the
  object identity key. Use `object_key` for identity (see
  [`identity.md`](identity.md)).

`typ_komponentu` must be the primary discriminator. On an M-SENS the
**temperature** object and the **humidity** object both carry `interpretacja=1`.
Only `typ_komponentu` tells them apart (`temp` is a fixed temperature kind,
`lin_wej` with `interpretacja=1` is humidity). A lookup on `interpretacja` alone
mislabels temperature as humidity.

## Why classification is split from visibility

Classification answers "what kind of thing is this row". Visibility (see
[`visibility.md`](visibility.md)) answers "surface it or not". The door drops
hidden rows before classification runs, so every object in `objects` is one to
surface. `classify()` still yields a kind for a hidden row a diagnostics report
reads from the wire.

```python
platform = obj.kind  # ObjectKind = SensorKind | InputKind | OutputKind | ThermostatKind
```

The two checks stay separate so that a consumer can use one without the other.
