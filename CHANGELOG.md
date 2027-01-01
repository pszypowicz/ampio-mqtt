# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project
adheres to [Semantic Versioning](https://semver.org/) with one important caveat
documented in the [README](README.md): everything below `1.0.0` is beta. Any
0.x.x bump is free to break consumers without a migration path and without
backwards-compatibility shims. `1.0.0` is reserved for the release that
accompanies the `home-assistant/core` integration PR being accepted upstream.

The prior 1.x.x stream (`1.0.0` through `1.7.0`) was a development series cut
while the HA integration was taking shape; it has been retired in favour of the
explicit beta posture above and is no longer the supported upgrade path.

## 0.85.1

This release corrects values that a consumer could take as current. A client
could read as disconnected on a working connection, a module that still sends
could read as offline, and a moved object could show the state of its old
channel. No API changes.

### Fixed

- **A canceled `connect()` no longer breaks the next one.** If a `connect()` on
  a running client was canceled while the old session still closed, the next
  `connect()` came up but read as disconnected. Messages arrived, and every
  command failed with `AmpioConnectionError` until the next reconnect. The next
  `connect()` or `disconnect()` now waits for the old connection loop to finish
  (#382).
- **A module that still sends no longer stays offline in `AmpioModule.online`.**
  A module that 12 state messages in a row leave out read False, also if its
  values kept arriving. If a live message arrives after the first of them, the
  next state message now gives None, because the M-SERV gives no verdict on the
  module. A module that sends rarely can still read False until then. An
  explicit offline state from the M-SERV gives False as before (#383).
- **A moved object no longer shows the state of its old channel.** If a Designer
  save moved an object to another channel, the object kept its old state until
  the next report. On `AmpioAdminClient`, an object that the library reads from
  the raw channels now takes the last value of its new channel. In all other
  cases, its state is None until the next report. If the library finds the move
  in a refresh, for example after a reconnect, that refresh also gives the state
  (#379).
- **An object no longer gets an empty state when the broker drops its channel.**
  It keeps its value, and the next report or state snapshot can change it again.
  The same holds if the value was dropped while the connection was down (#379).

## 0.85.0

This release tells if a bus module runs. A dead module keeps its last values on
the M-SERV, so until now a consumer showed them as current. The M-SERV reports a
module that stopped answering within about a minute, and the administrator
client passes that on.

Nothing that worked in 0.84 breaks.

### Added

- **`AmpioModule.online` tells if a module runs.** A consumer can mark the
  entities of a module unavailable while the value is False. The value is None
  when the library has no verdict, so do not read None as offline. This is so
  before the first message, and after 35 seconds without one on a live
  connection. It is also so for the M-SERV's own row and for a row outside CAN
  group 0. Only `AmpioAdminClient` gets the value, and `diagnostics_snapshot()`
  shows it on each module row. Each change of `online` sends `ModuleUpdated`.

## 0.84.0

This release needs Python 3.14.2 or later, as Home Assistant does. It also gives
the name of the room that a scene is in. Before a module restarts, the command
line now shows each on/off output and flag that is on, also one without an
object in the app.

Nothing else that worked in 0.83 breaks.

### Added

- **`fetch_groups()` gives the name of a scene's room (#293).**
  `AmpioScene.group_id` is an id of the app's room tree, but no public call
  turned it into a name. The new method returns `{group_id: name}` on both
  account types.
- **`module restart` lists channels without an object (#361).** The list now
  shows an on/off output or flag that is on also when it has no object in the
  app, for example `output 3 (channel only)`. Before, the text only said that
  such outputs and flags are missing. For a consumer,
  `AmpioAdminClient.unclaimed_channels(mac)` returns the state of each such
  channel, on or off.

### Changed

- **Breaking: the library needs Python 3.14.2 or later.** Home Assistant 2026.3
  and later need the same version. On Python 3.13, 3.14.0 and 3.14.1, pip
  installs 0.83.3.
- **The docs name the request that raises bus event 254 (#350).** Of the read
  requests that the library sends, only `states` raises it, and `connect()`
  sends one. An enabled rule that hears the event can run then. The docs also
  say which commands send that request.

### Fixed

- **A new object no longer gets a channel value from before an outage.** The
  administrator client held the last value of a channel without an object. If
  the broker dropped that value during an outage, an object that came to the
  channel later still showed it.

## 0.83.3

This release lets `ampio-mqtt logic apply` finish a change that names new flags.
Before, the run could stop with exit code `6` after it wrote the names and
before it wrote a rule. If a module really holds something else after a write,
the message now says what differs. No API changes.

### Fixed

- **`logic apply` no longer stops after it names a new flag (#368).** A module
  keeps its channel names grouped by class. If a flag has no entry yet, the
  write has its name at the end of the list, and the module gives it back after
  its other flag names. On a module with other names after those of its flags,
  the run took the new order for other data and stopped with exit code `6`
  before it wrote a rule. The check after a write no longer counts the order of
  the channels.
- **A run that stops reports each module that somebody else changed (#371).** If
  two other modules of a plan changed during a write and the second one no
  longer answered, the report gave its state as `unchanged` or `written`. The
  state is now `unknown`.

### Changed

- **A run that stops says what differs (#368).** The message read
  `holds other data`. It now names the rules, the links or the channel names.
  For the channel names it also gives each channel that is missing, that is not
  expected, or that has another text, location or type, for example
  `holds other channel names (flag slot 5: other text)`. The names themselves
  stay out. `logic restore` uses the same check and the same messages.

## 0.83.2

This release loads an install that has object groups in Ampio Designer. Before,
a group whose `url` is null stopped discovery, so `connect()` returned False.

### Fixed

- **A null `url` on a `params_devices` row no longer refuses the reply.** An
  object group in Designer has no unit field, so the M-SERV sends `url: null`.
  One such row refused the whole `data/params_devices` table. Discovery never
  finished, and every Ampio entity stayed unavailable. A null `url` now reads as
  empty, the same way a null `leafId` does. A value that is neither text nor
  null still refuses the reply. Ordinary objects with no unit still carry a
  single space (#363).
- **An object group is not reported as a leafless object.** A group only holds
  other objects, so no module output drives it and its `leafId` is empty. The
  library now leaves the group out, the way it leaves out the two system rows.
  Without this, `AmpioNotConfigured` and the `NotConfigured` event list every
  group under `leafless`, which asks the installer to repair a row that is not
  broken. The members of a group load as before.

## 0.83.1

This release makes the log line about a refused reply say which row caused it.
Before, the line named the column alone, so finding the row meant a capture of
the whole reply, which holds device names, room names and a street address. The
line is now safe to paste into a bug report as it stands. No API changes.

### Changed

- **The refusal of a row names the row and the JSON type it found (#364).** The
  log line and the `protocol_violations` entry of `diagnostics_snapshot()` read,
  for example,
  ``params_devices table row id 245: `url` is null, expected text``. A row whose
  id is unreadable is named by its index in the list. The value itself stays
  out.
- **The log lines about a dropped message mask the account name (#364).** They
  cover a refused reply and a message that failed processing. Both carry
  `ampio/fromDB/<account>/...`, the same form that `diagnostics_snapshot()`
  uses.

## 0.83.0

This release restarts one CAN module, from the library and from the command
line. A restart shows that a module keeps its rules after a change, and it
clears a stuck module without cutting its power.

A restart switches the outputs and the on/off flags of a relay module off, loses
the positions of its covers, and starts its rules again. So the command first
prints what is on, and it restarts the module only with `--confirm`. These
effects are measured on a relay module (type 4 with protocol 23). Every other
CAN module type is accepted too, but nobody measured a restart of one. Nothing
that worked in 0.82 breaks.

### Added

- **`AmpioAdminClient.restart()` (#356).** It restarts one CAN module. With
  `confirm=`, it returns only after the module reports an `uptime` that is not
  larger than the time since the frame. It refuses the M-SERV and a module
  outside the CAN group.
- **`ampio-mqtt module restart` (#356).** It prints the outputs and flags of a
  module that are on, and its covers. It restarts the module only with
  `--confirm`. A restarted relay module (type 4, protocol 23) starts its rules
  again.

## 0.82.0

This release writes the logic that an installer builds in Ampio Designer. You
describe a rule in a change file, read a preview of what the modules will do,
and write it with the id of that preview. A backup is saved first, and
`logic restore` puts the old rules back. `docs/logic-changes.md` describes the
change file and how a module runs its rules.

A plan can be written to relay modules (type 4 with protocol 23). For other
modules, `logic plan` prints the preview only.

### Added

- **`ampio-mqtt logic leaves` and `logic plan` (#338).** `logic leaves` lists
  every input, output, flag and value that a rule can name, with search flags.
  `logic plan` turns a change file into the exact bytes to write and prints a
  preview made from these bytes. A change file can add, edit and delete rules,
  and it can create named flags. The preview also shows the other rules on the
  same button and output, what a changed flag or event starts, and which rules
  the module runs by itself after the save. Both commands read only files.
- **`ampio-mqtt logic apply` and `logic restore` (#338).** `logic apply` writes
  a plan only with `--confirm` and the id that the preview printed. It checks
  that the installation still fits the plan, saves a backup, writes, and reads
  each module back after each write. If a write fails, it stops, reports what
  each module holds, and prints the command that undoes the run. `logic restore`
  makes a plan from a backup and writes it in the same way. Both commands refuse
  to write while they see an open Designer page.
- **Protection of the alarm and of door locks (#338).** The library refuses to
  write a rule that can start an alarm, a PIN, a key lock or a door lock action,
  directly or through events, flags, links, scenes and integrations. It also
  refuses each module that already holds such a rule, because a save starts all
  rules of a module again.
- **`LogicWriter` and the plan functions of `ampio_mqtt.logic` (#338).**
  `LogicWriter` is the session behind the two commands. It opens its own
  connection as the administrator account and returns a `WriteResult`.
  `make_plan()`, `make_restore_plan()`, `rebuild()` and `make_backup()` work
  offline, and `Plan`, `Backup` and `Change` have functions that load and dump
  them. `PlanError`, `CompileError` and `ChangeError` name what was refused.
- **Exit codes 5 and 6 (#338).** Code 5 means that the change was refused and
  nothing was written. Code 6 means that a write did not complete.

### Changed

- **The documentation says how a module runs its rules (#338).**
  `docs/logic-changes.md` states when a linked rule runs, what a second start
  does to a running time, and what a save starts. `docs/designer-surfaces.md`
  describes how Designer saves the logic.

### Fixed

- **A bundle download no longer ends in a traceback when the server sends a
  `Content-Length` that Python cannot convert.** Recent Python 3.14 releases
  raise `ValueError` for a length of more than 4300 digits. The download
  commands now report it as a failed download, with exit code `1`.

## 0.81.1

In this release, a `data/states` row without an `on` stamp no longer stops
discovery.

### Fixed

- **A states snapshot row without an `on` stamp no longer refuses the reply
  (#352).** One such row refused the whole reply. No snapshot value applied, and
  `wait_for_initial_discovery()` timed out. A row without `on` now fills an
  object that holds no value, and `AmpioObject.updated_at` stays None. The next
  stamped snapshot row or live push replaces that value. A row without `on` that
  carries `"fallback": true` applies no value. An `on` key that is null or not a
  number still refuses the reply, and a live push on `ob/<id>/state` still needs
  its stamp. If a row has no stamp after a reconnect, its object keeps the value
  it holds.

## 0.81.0

This release reads the logic that an installer builds in Ampio Designer, and it
checks that logic. The wheel now installs the `ampio-mqtt` command. Its `logic`
commands capture the logic as the administrator account, decode it into one JSON
graph and write the findings. `docs/designer-logic.md` describes these
documents.

`ampio-mqtt probe` replaces `tools/dump.py`, which this release removes.

### Added

- **The `ampio-mqtt` command, and `ampio-mqtt probe` (#336).** The wheel now
  installs a console script, so the tools run without a clone. `probe` takes
  over from `tools/dump.py`. It keeps the flags other than `--password`, the
  defaults and the line layout. The password comes from `AMPIO_PASSWORD` or
  `--password-stdin`. A broker error prints on stderr. A topic that is not valid
  MQTT, or an output file that cannot be opened, stops the run before it
  connects, with exit code 2. A payload always prints on one line, with its line
  breaks, tabs, backslashes, control characters and non-UTF-8 bytes escaped. A
  negative count or a duration of 0 or less exits with code 2. Ctrl-C ends the
  run with exit code 130. `docs/command-line.md` lists the commands and the rule
  that the command line changes only by addition.
- **`AmpioAdminClient.capture_logic()` and `ampio_mqtt.logic` (#336).** The call
  captures the logic an installer builds in Designer. It reads every module's
  conditions and link table from the device list, the Designer key-value table,
  the integrations table and the scene table. It returns them as a
  `LogicSnapshot`, with the objects the client holds and the server version. The
  replies stay as the M-SERV sent them, so a later release can decode an old
  snapshot again. A snapshot holds the integration secrets verbatim.
  `SnapshotObject` holds one object of a snapshot, and `BundleRef` names the
  bundle that the snapshot was captured under. `dump_snapshot()` and
  `load_snapshot()` write and read the `ampio-logic-snapshot/1` JSON form that
  `SNAPSHOT_FORMAT` names, and `load_snapshot()` raises `SnapshotError` for a
  file that breaks the format.
- **`ampio-mqtt logic catalogue` and `ampio-mqtt logic snapshot` (#336).**
  `logic catalogue` reads the Designer bundle from the M-SERV or from a file,
  extracts its function catalogue without running it, and keeps it in a cache
  keyed by the bundle's hash. A later run for the same bundle uses the cached
  catalogue, and `--refresh` extracts it again and replaces the cache entry. A
  bundle whose catalogue this release cannot read gives exit code 3, and an
  unusable `--bundle` file or cache entry gives exit code 4. `logic snapshot`
  captures the Designer logic from the live M-SERV as the administrator account,
  with a reference to the bundle it was captured under. The snapshot file holds
  integration secrets verbatim, so the command creates it readable by its owner
  only. `ampio_mqtt.logic` adds `extract_catalogue()`, `Catalogue`,
  `dump_catalogue()` and `load_catalogue()`, `CatalogueError`, and the cache
  helpers `cached_catalogue()`, `store_catalogue()` and `default_cache_dir()`.
  The records of a `Catalogue` are `SpecialFunction`, `SubFunction`,
  `FunctionEntry`, `ActionId`, `ActionFallback`, `BroadcastLayout` and
  `TableLayout`. A catalogue file records its `CATALOGUE_SCHEMA` and the
  `EXTRACTOR` version that read it. `capture_logic()` raises `SnapshotError` for
  a reply that UTF-8 cannot encode.
- **`ampio-mqtt logic decode`, `logic check` and `logic analyze` (#336).**
  `logic decode` reads a snapshot file and writes the logic graph, using the
  catalogue of the bundle that the snapshot names. It masks the values that can
  hold secrets or show when an installer edited the logic, and `--reveal` writes
  them verbatim. `logic check` reads a graph file and writes the findings. A
  finding does not change the exit code. `logic analyze` captures, decodes and
  checks in one run as the administrator account, and writes `snapshot.json`,
  `graph.json` and `findings.json` into `--out-dir`. A bundle whose catalogue
  this release cannot extract, or a catalogue without a name that the decoder
  uses, gives exit code 3. An input file that a command cannot use gives exit
  code 4. `docs/designer-logic.md` describes the snapshot, the graph, the
  masking and the findings.
- **The logic graph and its checks in `ampio_mqtt.logic` (#336).** `decode()`
  turns a `LogicSnapshot` and a `Catalogue` into a `LogicGraph`, which holds the
  `ampio-logic-graph/1` document. `check()` returns the `Finding` tuple of a
  graph, and `dump_findings()` writes it as the `ampio-logic-findings/1` JSON
  text. `dump_graph()` writes a graph as JSON text, and `load_graph()` reads it
  and raises `GraphError` for a document that is not a usable graph.
  `cached_bundle()` and `store_bundle()` read and write the bundle copy in the
  cache, keyed by its SHA-256 hash.

### Removed

- **`tools/dump.py` and its `--password` flag.** Use `ampio-mqtt probe`.

## 0.80.1

This release lets a tool that reads annotations at runtime resolve `classify()`.
The fix moves `ModuleAddress` to a module of its own.

### Fixed

- **`typing.get_type_hints(classify)` resolves the `address` annotation.** It
  raised `NameError`, because `classification` imported `ModuleAddress` for type
  checkers only. `ModuleAddress` now lives in a module of its own, which both
  `models` and `classification` import at runtime. Import it from `ampio_mqtt`.
  `ampio_mqtt.models` still holds the name at runtime, but a strict type checker
  no longer treats it as an export of that module. A pickled `ModuleAddress`
  names `ampio_mqtt._address`, so an older library version cannot load it.

## 0.80.0

This release reads the M-SENS measurement map on the M-SENS leaf classes only. A
`lin_wej` object on any other leaf, such as a bridged Modbus register, is a
`value_<n>` slot with the unit that Designer stores.

This is a breaking release for any consumer that calls `classify()` or lists the
`analog_` key prefix.

### Fixed

- **A `lin_wej` off the M-SENS leaf classes is a `value_<n>` slot** (#341).
  `classify()` read every `lin_wej` number through the M-SENS channel map. A
  bridged Modbus register on leaf class 1003 thus became humidity, illuminance
  or CO2, with the unit and device class of that sensor. Designer writes the
  leaf channel plus one, plus an offset that the leaf class sets, into both
  `funkcja` and `interpretacja`. Only the M-SENS classes 73, 74 and 75 number
  their channels 1 to 7, so the map applies on those classes alone. A `lin_wej`
  on a generic analog input (20), a 0-10 V input (285) or a bridge slot (1003)
  joins the `value_<interpretacja>` family. Its `kind` changes, for example from
  `humidity` to `value_1`, and `AmpioObject.unit` serves the unit that Designer
  stores.

### Changed

- **`classify()` takes the object's `ModuleAddress`** (#341). The third argument
  was an optional `sub_sf_id`. It is now a required `address`, and `classify()`
  reads the leaf class and the sub-function from it. `AmpioObject.kind` passes
  the object's own address, so a consumer that reads `kind` needs no change.

### Removed

- **The `analog_<n>` key family** (#341). It covered a `lin_wej` whose number
  the M-SENS map does not hold. Designer can write only the numbers 1 to 7 on an
  M-SENS leaf, and a number outside that range comes from a hand edit. Such an
  object is now a `value_<n>` slot. `SENSOR_KIND_KEY_PREFIXES` is `("value_",)`,
  so a consumer that lists `analog_` in an exhaustiveness check must remove it.

## 0.79.0

This release makes `connect()` report a connection that stops for good during
discovery. A consumer no longer needs a listener of its own before `connect()`
to see a rejected reconnect or a crashed loop.

### Changed

- **`connect()` raises when the connection stops for good during discovery.**
  The session could come up and then stop on a rejected reconnect or a crashed
  loop before the discovery replies landed. `connect()` then waited out its
  discovery timeout and returned False. The terminal event reached only a
  listener that subscribed before `connect()`. The discovery wait now ends at
  once and raises `AmpioAuthError` or `AmpioConnectionError`. Every later
  `wait_for_initial_discovery()` call raises the same error, and the
  `AuthFailed` and `ConnectionDied` events still fire. `connect()` leaves the
  client disconnected in this case, so no periodic refresh outlives the run.

## 0.78.0

This release keeps one unreadable leaf from emptying the catalogue. A row whose
`leafId` does not parse stays out alone, and the diagnostics report lists it
with the columns that a fix needs. `AmpioAdminClient.mserv` also finds the
M-SERV row after a hardware replacement.

### Fixed

- **A leaf that does not parse refuses only its own row** (#325). The first
  catalogue row whose `leafId` did not parse refused the whole `data/devices`
  reply, so no object loaded and `connect()` returned False. An install with
  Ampio LoRa devices, whose leaves start with `1_`, hit this. The door now
  leaves such a row out and admits every other row, as it does for an empty
  leaf. The parse stays strict, so no row loads with a part of its address read.
  `AmpioNotConfigured` and the `NotConfigured` event report the row in a new
  `unrecognized` side.

### Changed

- **`NotConfigured` and `AmpioNotConfigured` name the leafless side `leafless`**
  (#325). The field was `objects`. Each now carries three sides: `leafless`,
  `unrecognized`, and `collisions`. The installer fixes a leafless row in
  Designer, and a library version that reads the leaf shape admits an
  unrecognized row. `AmpioNotConfigured` takes the three sides as keyword
  arguments only.
- **`diagnostics_snapshot()` lists the leafless rows under `leafless`** (#325).
  The key was `not_configured`. The `ampio_mqtt.testing` store attribute follows
  it, so `store.not_configured` is `store.leafless`.
- **`AmpioModule` requires `mac_group` and `parent`** (#325). A consumer that
  builds an `AmpioModule` by hand passes both.
- **`AmpioAdminClient.mserv` is the module row on the override mac `1`.** It
  matched a row against the mac in the server info. That mac is the factory id
  of the M-SERV unit, so the property read None after a replacement that kept
  the old row. It now reads the mac that `AmpioObject.is_server_owned` reads,
  and it no longer waits for the server info.

### Added

- **`diagnostics_snapshot()` reports each unrecognized row** (#325). The new
  `unrecognized` entry lists the row's `id`, its `leafId` as served, and its
  `typ_komponentu`, `interpretacja`, `funkcja`, `type`, and `format` columns.
  The Designer name stays out. A leaf is bus addressing inside the install, so
  the report carries it, and a refused leaf no longer reads as a protocol
  violation.
- **`AmpioModule.mac_group` and `AmpioModule.parent`** (#325) carry the
  `macGroup` and `parent` columns of the module list, as served. The
  administrator report adds both to each `modules` entry. Modules stay keyed on
  `mac` alone.
- **`store.unrecognized` on the `ampio_mqtt.testing` seam** holds the
  `(id, name)` pairs of the unrecognized rows.

### Documentation

- **`server_key` names the M-SERV hardware.** A replaced unit restored from its
  backup keeps every object id, and it reports a new `server_key`. The docs no
  longer recommend `server_key` as a prefix for unique ids, or
  `AmpioServerInfo.mac` as the key of a hub device. `docs/identity.md` describes
  the replacement.

## 0.77.0

This release closes a second gap in the diagnostics report. The `server_info`
entry now keeps a version field only in the dotted-number form.

### Fixed

- **`server_info` keeps a version field only in the dotted-number form** (#311).
  `parse_server_info` accepted any scalar text in `serverVersion`,
  `serverRevision` and `mqttVersion`. A host name in one of these fields then
  reached `server_info` in the diagnostics report, but the retained info reply
  masked it. A version field in any other form now reads as None on
  `AmpioServerInfo`. The retained info reply takes its version fields from the
  parser, so both forms keep only the versions that the parser accepts. The
  retained reply writes `**REDACTED**` for a rejected version that is present.

## 0.76.0

This release closes a gap in the diagnostics report. The retained info reply now
holds only the values that the parser accepts.

### Fixed

- **The retained info reply keeps only the values that the parser accepts**
  (#308). The diagnostics copy of the info reply kept any string under a safe
  key, even when `server_info` refused the reply. A value such as a host name
  under `mac` then reached `last_payloads`. The copy now holds the parsed `mac`
  and `userId`, and each version field in the dotted-number form. A version
  field in any other form reads `**REDACTED**`. `Status` is left out. If the
  parser refuses the reply, the whole entry reads `**REDACTED**`.

## 0.75.0

This release finishes two rules that 0.74.0 started. A plain `setValue` now goes
out only to a kind that takes a value write, and the diagnostics report keeps
text from the install out. A retype in a refresh cycle also takes the new
snapshot in either reply order.

### Changed

- **A plain `setValue` refuses every kind that takes no value write** (#299).
  `set_value()` without `pulse_ms` refused the RGBW lights, the CCT lights and
  the covers, and it sent the verb to every other kind. It now also raises
  `AmpioUnsupported` for a `wej`, a sensor, a thermostat, an alarm half and an
  unclassified type, because the M-SERV drops the write with no reply. The
  relay, the dimmer, the flag and both analog flags take it as before.
- **The diagnostics report stops passing text from the install through** (#297).
  `auth_failure`, the `AuthFailed` event and the `AmpioAuthError` message name
  the broker's reason code alone. A refused `leafId` names its row, without the
  value. `not_configured` lists the object ids, and the `NotConfigured` event
  keeps the names. The retained info reply leaves out every key outside its safe
  set, and a safe key whose value is not a scalar reads `**REDACTED**`. A
  version field of the info reply that is not a scalar reads as None in
  `server_info`. The error text of the MQTT stack in `connection.last_error`
  stays, with the account and the host masked.

### Fixed

- **A retype out of a bridged kind takes the new snapshot in a refresh cycle**
  (#301). The snapshot row of a raw-owned object is skipped, and the ownership
  lifts only in the index rebuild. When the new snapshot landed before the
  retyping catalogue reply, the object kept its raw value. The rebuild now
  applies the current seed to each object it releases, under the same supersede
  rule as any other seed.

## 0.74.1

This patch fixes three small faults. An out-of-range number from the wire no
longer drops a whole message, an object that the params table drops reads its
config defaults, and the analog flags lose two raw prefixes that nothing fed.

### Fixed

- **An infinite or oversized number from the wire reads as None** (#291).
  `json.loads` reads `Infinity` as a float, and a number with hundreds of digits
  does not fit a float. Either one raised `OverflowError` in the parser, which
  dropped the whole message, for example a thermostat push, instead of the one
  field. A module diagnostics frame or a color-temperature frame now also reads
  a byte outside 0-255 as unreadable, instead of raising or packing a wrong
  state.
- **An object that the params table drops reads every config flag as unset**
  (#290). It kept the `params`, `czas` and `url` of the last table, so a dropped
  row could leave a stale `read_only` flag in place. It now reads the defaults,
  as the `params_gap` entry of the diagnostics report already said.

### Removed

- **The raw prefixes of the two analog flags** (#292). `flaga_liniowa` and
  `flaga_liniowa16` carried the prefixes `afu8` and `afi16`, but no subscription
  feeds those topics, so the entries did nothing. The analog flags update on the
  per-object topic, as before.

## 0.74.0

This release refuses the commands that the M-SERV drops with no reply. It also
closes a privacy gap in the diagnostics report and fixes two faults in a refresh
cycle. The docs pages and the docstrings were checked against the code and
corrected in the same batch.

### Changed

- **The switch verbs and the pulse refuse every kind that does not answer them**
  (#286). `turn_on()` raised for the `rgbw` and `ledww` lights alone, `switch()`
  for the `rgbw` light alone, and `turn_off()` never raised. All three now raise
  `AmpioUnsupported` for a `wej`, an analog flag, a sensor, a thermostat and an
  unclassified type, because the M-SERV drops the verb with no reply.
  `set_value(pulse_ms=...)` goes out for the relay, the flag and the dimmer
  alone. `command()` still sends any verb to any object. The `set_value()`
  refusal for a cover without a position axis names `open()` or `close()`.

### Fixed

- **A retained raw value no longer outlives a newer live frame** (#287). After a
  reconnect, the replay of a channel that no object used waited in the store,
  and a live frame for that channel dropped. A later Designer save that added an
  object on the channel gave it the old value. A live frame now replaces a value
  held for its channel, and the held value keeps the time it arrived.
- **A refresh no longer applies the previous snapshot over a newer value**
  (#288). `begin_refresh()` kept the seeds of the previous snapshot. A catalogue
  reply that landed before the new snapshot applied them again, over a newer
  value from the raw tree. A seed from before the refresh now starts only an
  object that holds no value yet, such as a row the catalogue adds later.
- **`diagnostics_snapshot()` no longer carries the account name, the broker host
  or the host identifiers of the M-SERV** (#289). A publish timeout named the
  account's own control topic in `connection.last_error`. That field now masks
  the account segment of each topic it names, and it masks the broker host. The
  `server_info` entry masks `local_ip` and `device_id`, the two fields that
  identify the host the M-SERV runs on. `mac` stays, because `server_key` is
  built from it. `AmpioClient.server_info` keeps the full values, and the debug
  log keeps the full error text.

## 0.73.0

This release writes every mac the library shows a person in one form. The
diagnostics report spelled a module address in decimal, and Designer, the leaf
token and a consumer's own diagnostics block all spell it in hex.

### Added

- **`format_mac(mac)`** returns the one written form of a mac: `0x` and
  upper-case hex digits, so `52111` reads `0xCB8F` (#281). Every place this
  library writes a mac for a person calls it. A consumer that composes its own
  text can import it instead of keeping a copy, so one install reads one way
  throughout.

### Changed

- **`diagnostics_snapshot()` writes a module mac as an address**, the string
  `"0xCB8F"` (#281). Both admin entries carry it. The `mac` of every `modules`
  row and the mac of every `mac_collisions` pair write the string. Before, the
  report wrote the decimal `52111`. Designer shows that field in hex, and the
  leaf token spells it in hex. A consumer's own diagnostics block writes
  `0xCB8F` in the same file, so one download carried two bases for one address.
  A consumer that reads `modules[].mac` as a number must read a string now.
  `AmpioModule.mac` keeps the integer. The mac in `server_info` keeps it too.
  That entry is the `AmpioServerInfo` dataclass as it stands, and the decimal
  form of that number is the `server_key` a consumer holds as its registry id.
- **Three other texts a person reads take the same form** (#281). The
  `AmpioNotConfigured` message writes `mac 0xBE82` where it wrote `mac be82`.
  The three `tools/` scripts write `mac collision: 0xBE82` where they wrote
  `mac collision: be82`. The warning for a catalogue module absent from the
  device list writes `Ampio modules 0xBEEF` where it wrote
  `Ampio modules [48879]`.

## 0.72.0

This release makes a recovery at the admission door observable, and blesses the
seam a consumer's fixtures build a catalogue through.

### Changed

- `NotConfigured` reports every change of the door's refused rows, a change to
  empty included, and each event carries both sides (#276). An event with an
  empty `objects` and an empty `collisions` means the door refuses nothing now.
  Before, the event fired only when a set became non-empty. A row that gains a
  leaf recovered through its own `ObjectAdded`, but a row the installer deletes
  dispatched nothing at all: the door never admitted it, so no removal follows
  it either. A standard account is served no module events that prompt another
  look at the door, so a notice raised on the fault stood until an unrelated
  catalogue change. Any consumer that treats the event as a fault alone must
  read both sides now.
- The event-ordering guarantee says which updates it covers (#279). A removal
  follows the updates the same catalogue reply produced. A held retained value
  that the reply makes routable is not one of those, and it lands after the
  removals of its batch, never for a removed id. No dispatch order changed.

### Added

- `ampio_mqtt.testing`, the seam for a consumer's test fixtures (#277).
  `build_store(client_class)` returns the store that client class builds, and
  `apply_reply(store, endpoint, payload)` applies one decoded table reply
  through the real admission door and returns the events it produced. A fixture
  built this way carries what the door admits and nothing else.
- `parse_module_address` and `StoreEvent` join the package root.
  `parse_module_address` derives the `ModuleAddress` of a `leafId` token, so a
  fixture no longer builds an address its own leaf does not parse to.

## 0.71.0

This release makes the account tier the client's type. `AmpioClient` serves any
account, and `AmpioAdminClient` extends it for the reserved administrator login,
so a session can hold only what its class declares. The catalogue door requires
a leaf on every drivable object and refuses two module rows that share one
override mac. The record sweep fills five datasets on the administrator client
instead of writing fields onto objects and modules. One resolver decides every
roller lock write. Each error class says who fixes the problem. The two system
rows the M-SERV creates for itself leave the object catalogue.

This is a breaking release for any consumer that reads an object or module
attribute the record sweep used to fill.

### Changed

- The administrator client reads the same object catalogue as a standard
  account, `data/devices` plus `data/params_devices`, and adds `config/devices`
  for the module rows. `params`, `czas` and `url` come from the params table on
  both tiers. A Designer save reaches both tiers through the pushed tables, and
  the retained `md5` digests re-request the module list alone. A purged object
  or an object outside every room leaves `objects` on an administrator login. It
  fires `ObjectRemoved`, where the config catalogue kept it as a hidden row.
- Every object carries `AmpioObject.address`, a
  `ModuleAddress(mac, channel, sf_id, sub_sf_id)` parsed from its leaf, and
  `AmpioObject.leaf_key`, on both tiers. The store admits a catalogue through
  one door. It waits for both `data/devices` and `data/params_devices`, drops
  hidden rows, and leaves out every row without a leaf (#264).
  `wait_for_initial_discovery()` raises `AmpioNotConfigured` naming those rows,
  and after connect the `NotConfigured` event reports them. A leaf that does not
  parse refuses the reply as `AmpioProtocolError`. `diagnostics_snapshot()`
  lists the rows under `not_configured`.
- The raw routing index keys on `address.mac` and routes one channel to every
  object that shares the leaf. `module_for()` looks the module up on
  `address.mac`. The record sweep, the cover parameters and the roller lock join
  on `address`. A write for an id the catalogue does not list raises
  `AmpioValueError`.
- The account tier is a type. `AmpioClient(host, username, password)` is the
  client every account gets. `AmpioAdminClient(host, password)` carries the
  reserved login and adds the module catalogue, the raw tree, the record sweep
  and the CAN writes. The base class never inspects the username, and neither
  class checks the account id the `info` reply reports. `docs/account-tiers.md`
  lists the members of each class, and a test pins the admin table to the code.
- On `AmpioAdminClient`, `turn_on()`, `turn_off()`, `switch()` and the untimed
  `set_value()` ride the raw CAN frame for a binary or open-collector output on
  a CAN module. The base class always publishes `/api`.
- `diagnostics_snapshot()` carries `mac_collisions` and `modules` on
  `AmpioAdminClient` only.
- The record sweep fills five datasets on `AmpioAdminClient`: `records` and
  `cover_parameters` by object id, `module_records`, `capabilities` and
  `panel_settings` by mac. One rule reads every dataset. Present means the
  module answered and carries the entry. Absent with the mac in
  `last_sweep.answered_macs` means the module carries no such entry. That answer
  covers the objects the catalogue lists when the sweep runs, so a catalogue
  change needs another sweep. Absent with the mac not answered means not known.
  An entry leaves with the row it belongs to. `RecordSweepCompleted` fires once
  per sweep.
- `lock_target()` is the one roller lock resolver. It returns a `LockTarget` or
  a `LockRefusal`, and the four lock methods raise from it: `AmpioValueError`
  when no sweep answered the module, `AmpioUnsupported` otherwise. A cover whose
  mac no admitted module row carries raises `AmpioNotConfigured`.
- Two module rows on one override mac fail the admin door as
  `AmpioNotConfigured`, and `NotConfigured` reports a collision after connect.
  The door admits no row on a shared mac. The M-SERV's default override mac is
  `1`. An install that leaves a second module on it must give that module its
  own mac.
- What the install cannot do raises `AmpioUnsupported`: a kind that does not
  answer the verb, a kind no timed write pulses, a module without the roller
  lock. A module id the list does not hold raises `AmpioValueError`.
- `AmpioObject.name` is the object's name from the `opis_menu` column.

### Removed

- `AmpioObject.is_system`, `is_system_type()`, and the `system` flag on
  `TypeProfile`.
- The `config/devicesDetails` request, its parser and its column set.
- `AmpioObject.leaf_id`, `id_urzadzenia`, `sibling_module_mac`, `hidden`,
  `visible`, `module_mac`, `sf_id`, `sub_sf_id` and `leaf_io_no` leave the
  object. `leaf_mac()` leaves the package. The `funkcja - 1` record join and the
  `/api` fallback for a relay without a leaf leave the client.
- `AmpioClient.access_tier`, the `RuntimeError` on an admin-only call from a
  standard account, the `info` reply tier check, `AmpioObject.raw_owned`, and
  the `access_tier` entry of `diagnostics_snapshot()`.
- `AmpioObject.record`, `cover_parameters`, `block_writable` and `opis_menu`
  leave the object. `AmpioModule.record`, `capabilities` and `panel_settings`
  leave the module. The plain `ValueError` on an install refusal leaves the
  error set. The module mac collision warning leaves the log.
- The two system rows the M-SERV creates, `detekcja` and `symulacja`. The
  library drops both rows as it reads the catalogue. A consumer on 0.70.x saw
  both as ordinary objects, so a consumer that listed every object sees two
  fewer (#265, #270). `INPUT_KIND_KEYS` loses `detekcja` and `symulacja`.
- `InputKind.device_class` and the `BinarySensorDeviceClass` literal. After the
  system rows left, no kind assigned the one value the literal allowed.

### Fixed

- A `data/states` snapshot with one malformed row is refused whole. Every object
  keeps its value and the held table stays unchanged (#269).
- The roller lock has one resolver, so the write and its capability answer
  cannot disagree (#256).
- An object leaf the library cannot read is reported against `data/devices`, the
  reply that carries it, whichever reply of the catalogue pair ran the door.

## 0.70.1

The four roller lock methods never checked the object's kind. A relay on a
module that advertises roller channels passed every gate when its channel index
was below the count. The frame then locked the roller channel that shares the
relay's index (#263).

### Fixed

- `block_opening()`, `unblock_opening()`, `block_closing()` and
  `unblock_closing()` raise `AmpioValueError` for an object that is not a cover,
  before any frame is built (#263).

### Documentation

- `visibility.md` records the wire form of the two system objects' linked
  devices, the app's three control surfaces, and the simulation switch column
  (#261).
- `untapped-surfaces.md` narrows the presence entry to what stays unverified:
  the detection state's timing and the simulation replay (#261).
- `protocol.md` gives the `powiazane` column's format on the `params_devices`
  table.
- `visibility.md` records that the detection state is a home-status code, that
  code 5 is "home empty", and that `is_on` misreads it (#265).
- `protocol.md` gives the shape of the `logging` table: one row per logged
  object, and `typ_logowania` is the interval in seconds, with 0 for "logged in
  turns".

## 0.70.0

The M-SERV creates two system objects of its own, one for presence detection and
one for presence simulation. The library bridged the detection object onto a raw
digital-input channel that belongs to the M-SERV's own inputs, and it reported
the `motion` device class for a whole-home "someone is home" boolean (#258,
#259).

### Changed

- `detekcja` bridges no raw channel. The row sits on the M-SERV's own module
  with a fixed channel number, and the M-SERV publishes its own digital inputs
  under the same mac, so the `i/1` route delivered the M-SERV's input 1 as a
  presence change. The object now updates through the per-object topic alone,
  like `symulacja` (#258).
- `detekcja` reports the `presence` device class, and the two system kinds are
  named "Presence detection" and "Presence simulation".
  `BinarySensorDeviceClass` drops `motion`, which no kind emits (#259).

### Added

- `tools/dump.py --max-payload N` prints up to N payload characters per line,
  and 0 prints the whole payload. The default stays at 200 (#260).

### Documentation

- `visibility.md` describes the two system objects: the M-SERV creates them, the
  Ampio app configures them, the unverified `powiazane` field, and `params` bits
  2048 and 4096 mark a sensor's role. It also gives the per-type labels of bit
  27 (#258, #259).
- `raw-channel-bridge.md` and `classification.md` list both system objects as
  unbridged (#258).
- `untapped-surfaces.md` records the unprobed presence simulation control
  surface (#261).

## 0.69.0

`set_value()` accepted a cover and sent a command the M-SERV drops. A consumer
that called it got a silent no-op (#253).

### Changed

- `set_value()` raises for every cover type and names `set_roller_pos()`, the
  way it already names `set_colors()` for an `rgbw`. The M-SERV drops `setValue`
  on a `roleta`, a `roleta_procenty` and a `roleta_lamelki`, with and without a
  time argument, with no effect and no reply. `setRollerPos` moves the same
  object from the same start, so the drop is the verb and not the object (#253).

### Documentation

- `commands.md` records that `setValue` is dropped on every cover type in both
  forms, and that `setRollerPos` is the only verb that moves a cover's position
  (#253).
- `classification.md` records that `cover` is the predicate behind the refusal
  (#253).

## 0.68.0

A consumer that changed only a CCT light's color temperature had to read the
current power out of `AmpioObject.cct` and pack it back into `set_ww()`. The
power can change between that read and the write, and the caller then reasserts
a stale value. The M-SERV has a verb for the temperature axis alone (#251).

### Added

- `AmpioClient.set_ww_coldness()` writes a CCT light's color-temperature axis
  alone, the way `set_ww_power()` already writes the power axis. The power byte
  holds, so the read disappears. `tools/set_object.py` gains the matching
  `--ww-coldness` flag (#251).

### Documentation

- `docs/commands.md` carries the `setWWColdness` row. The verb answers a
  standard account, as its two siblings do. A second argument in the `setValue`
  `time` style is dropped with no effect and no reply, so this axis is safe
  where `setWWPower` is not.

## 0.67.0

`AmpioObject.pulse_ms` reported a pulse length for objects that never pulse. The
analog flags take a timed `setValue`, set the value and hold it. A consumer that
honored the field on one of them got a permanent write where it asked for a
press (#248).

### Changed

- `pulse_ms` now reports the pulse length a timed write honors, and 0 everywhere
  else. It reads the new `InputKind.pulsable` / `OutputKind.pulsable` flag
  instead of Designer's editor list. The flag is true for the relay, the flag
  and the dimmer alone. `flaga_liniowa`, `flaga_liniowa16` and `ledww` now read
  0, and so do `flaga_l`, `flaga_p`, `rgb` and `rgbww`, which carry no
  classification row at all. `AmpioObject.czas` still serves the raw Designer
  column for a caller that wants it (#248).
- `set_value()` raises for a `pulse_ms` aimed at a kind that discards the time
  argument, the way it already refuses a switch verb an object does not answer.
  An object whose type no catalogue has established still passes through (#248).

### Documentation

- `commands.md` corrects the `setValue` row. The analog flags take the value and
  discard the time. A timed `setValue` on a `ledww` is not dropped. It sets the
  power and writes 0 into the coldness axis. The `setWWPower` row records that a
  second argument is accepted and overwrites the coldness axis with 143 or 144,
  which is unexplained (#248).
- `visibility.md` separates Designer's ten-type editor list, which `czas`
  serves, from the three kinds a timed write pulses (#248).
- `classification.md` documents `pulsable` and carries the corrected `ledww`
  claim. The plain `setValue` is ignored and the timed form is not (#248).

## 0.66.0

A consumer can ask whether a cover takes a roller lock before it writes one. The
write raises on the module generation that drops the lock, and a caller had no
way to tell in advance (#247).

### Added

- `AmpioObject.block_writable` says whether a lock write reaches one cover's
  module. `True` and `False` are both answers from the sweep, and `None` means
  that no sweep covered the module yet. A consumer that builds a lock control
  reads the field instead of calling and catching `AmpioValueError`, and it must
  not read `None` as `False`. The field and the four lock methods share one
  rule, so they cannot disagree (#247).

### Documentation

- `docs/panel-writes.md` records why a module that advertises no roller channel
  count drops the lock. Every combination of the three lock sub-functions, the
  two destination forms and the two mask widths leaves `block` unchanged on such
  a module, while an ordinary move sub-function on the same destination runs its
  motor. The destination is not the reason, and the lock sub-functions are
  absent from that firmware (#247).
- `docs/commands.md` and `docs/account-tiers.md` name the new field.

## 0.65.0

A `satel_alarm` object keeps its family through a Designer edit that clears the
leaf. Since 0.64.0 such an object left the input family and reached the consumer
as an untyped value sensor (#245).

### Changed

- A `satel_alarm` object with no proven leaf sub-function classifies as the new
  base `alarm` input kind instead of the generic value sensor. `leafId` is not
  durable, because Designer clears it on any object whose Matter box is
  unchecked. One edit with no relation to the alarm therefore moved a boolean
  input to an untyped value, and a consumer that picks its platform from
  `kind.key` lost the object. `typ_komponentu` alone now decides the family, and
  the leaf only refines the name. Sub-functions 3 and 4 keep `alarm_armed` and
  `alarm_alarmed`. The base kind takes no device class, for the reason the two
  halves take none (#245).
- `INPUT_KIND_KEYS` gains `alarm`. A consumer exhaustiveness test must map it.

### Documentation

- `docs/classification.md` describes the base kind. It also names `sub_sf_id` as
  the third wire field classification keys on.

## 0.64.0

Four component types the install carries classified as the generic value sensor,
because none had a profile. Two of them hold a value that shape cannot describe,
and two are booleans a value sensor misreads entirely (#239).

### Added

- `flaga_liniowa` and `flaga_liniowa16` classify as analog flags instead of
  falling back to the generic value sensor. `InputKind.value_range` carries the
  width each one holds, 0 to 255 and -32768 to 32767 (#239).
- `satel_alarm` classifies into `alarm_armed` and `alarm_alarmed`. The catalogue
  row cannot tell the halves apart, because both carry the same
  `typ_komponentu`, `funkcja` and `interpretacja`, so this is the one type that
  classifies on the leaf sub-function. A sub-function outside the proven two
  stays the generic value sensor (#239).

### Changed

- `set_value()` takes the range the object actually holds. It was fixed at 0 to
  255, which refused every negative value a `flaga_liniowa16` accepts. The
  M-SERV truncates an out-of-range write to the field width rather than refusing
  it, so a 300 landed as 44 with no error, which is why the check belongs in the
  library (#239).

### Documentation

- `docs/classification.md` describes both analog flags and both alarm halves,
  including why the alarmed half takes no device class.

## 0.63.0

A cover's roller lock is writable. `AmpioObject.block` has reported it since
0.57.0, and no command in the library could set or clear it, so a consumer could
see that a cover would refuse to move and could do nothing about it. Only one
module generation implements the lock, and the module's own capability map is
what tells the generations apart (#208).

### Added

- `AmpioClient.block_opening()`, `unblock_opening()`, `block_closing()` and
  `unblock_closing()` write a cover's roller lock on the administrator tier.
  `AmpioObject.block` read it since 0.57.0 and nothing could set it. The lock
  never expires, so a consumer that sets one owns releasing it (#208).
- The four methods raise `AmpioValueError` for a module that advertises no
  roller channel count. That module generation takes the ordinary roller moves
  on the same destination and discards a lock frame in silence, so a raise beats
  a publish that vanishes. The count is also what sizes the frame's channel
  mask, so `resolve_records()` must have run first (#208).

### Documentation

- `docs/panel-writes.md` gains the "Cover roller lock" section with the frame,
  the mask convention and the capability gate. The `block` section of
  `docs/commands.md` no longer says the flag is read-only to this library.

## 0.62.0

The M-SERV can push a notification to the install's mobile app, and the MQTT
bridge accepts the call from a standard account. The library reached nothing on
that surface. Alongside it, the dispatcher stops decoding every table reply
twice: the object catalogue and the state snapshot run to megabytes, and both
passes happened on the event loop (#241, #235).

### Added

- `AmpioClient.send_notification()` pushes a message to the install's mobile
  app. Both account tiers can send it, and the M-SERV answers on no topic, so
  the call reports the publish and never delivery. The message needs no
  escaping: a space, a UTF-8 character and a literal `%20` all arrive unchanged.
  A message containing `/` raises `AmpioValueError`, because the M-SERV reads a
  second path segment as a user name and drops the rest (#241).

### Changed

- A table reply is decoded once. The retained diagnostics summary, the fetch
  parser and the store handler now read one decoded envelope instead of each
  running `json.loads` over the same bytes. The largest replies run to megabytes
  and the work happens on the event loop, so the second pass cost a consumer on
  every connect, every reconnect and every digest refresh (#235).

### Documentation

- `docs/account-tiers.md` states that a standard account receives its own
  `ampio/fromDB/<user>/` namespace and nothing else. Any surface outside that
  namespace is unreachable from the tier a Home Assistant install runs.
- `docs/untapped-surfaces.md` names the server event log feed and its shape, and
  records that the M-SERV display lines cannot be verified without a panel that
  carries a display.

### Tools

- `tools/set_object.py` gains `--ww POWER,COLDNESS` and `--ww-power`, so
  reaching a color-temperature light no longer means packing the two axes by
  hand (#240).
- `tools/dump.py --outfile` writes and flushes per message. A capture in
  progress can be read from another shell, and an interrupted run keeps
  everything it saw.

## 0.61.0

A `ledww` light is a supported output. Its state packs a power axis and a color
temperature axis into one 16-bit value, and two `/api` verbs drive it from
either account tier. The type classified as the generic value sensor before, so
a CCT light read as a plain number and nothing could drive it (#237).

### Added

- `AmpioObject.cct` reports a CCT light's `(power, coldness)` axes, decoded from
  the packed state value. Both are the raw bytes the wire carries. `coldness` is
  not a temperature in kelvin, because a non-DALI object's `min` and `max`
  columns read 0 and 255 (#237).
- `AmpioClient.set_ww()` writes both axes and `set_ww_power()` writes the power
  axis alone. Holding the color temperature is what makes `set_ww_power(0)` a
  usable off (#237).
- `OutputKind.color_temp` marks the new kind, and `OutputKind.toggleable` splits
  the `switch` verb away from `turnOn` and `turnOff`. A CCT light answers
  `switch` and ignores the other two, which one flag cannot state (#237).
- The admin tier bridges the module's own color-temperature broadcast, so a CCT
  light updates from the raw tree as every other bridged channel does (#237).

### Changed

- `turn_off()` on a CCT light sends `setWWPower 0`, the way it already sends
  `setColors 0/0/0/0` for an RGBW light. `turn_on()` and `set_value()` raise for
  both types, because the M-SERV drops those verbs with no effect and no reply
  (#237).

### Documentation

- The `/api` surface covers CCT. The note that only the admin-only CAN write
  tree could express it was wrong: `setWW` and `setWWPower` answer a standard
  account, and neither verb appears in the M-SERV's own OpenAPI enum (#237).

## 0.60.1

A canceled setup leaves nothing behind. 0.60.0 stopped an attempt that was
canceled before the first connection, and a cancel arriving a moment later still
left the session up, the discovery requests going out, and the periodic refresh
running with no handle the caller could reach. `connect()` tears all three down
before the cancellation reaches the caller (#232).

### Fixed

- `connect()` canceled after the session comes up stops the session and the
  periodic refresh. A consumer whose setup times out and retries no longer
  leaves a second client publishing behind the first (#232).
- A message that fails processing logs its size rather than its first 200
  characters. A table reply opens on the device names and URLs that 0.60.0 took
  out of the diagnostics report, and a consumer attaches its log to the same bug
  report (#233).
- The broker integration suite holds its reserved port until the broker binds
  it, and the Mosquitto install rides out a transient archive error. Both sit on
  a required check (#234).

## 0.60.0

A diagnostics report no longer carries a table reply. Each entry in
`last_payloads` holds the row count of that reply and nothing else, and a
malformed reply is withheld whole. The old form kept the bytes verbatim, so a
device name or a street address reached every consumer that published the
report. Discovery and the `fetch_*` methods still read the full reply (#225).

### Added

- MQTT integration tests cover discovery, live updates, reconnection,
  authentication failures, and retained state through a local Mosquitto broker.
  CI runs them on each supported Python version (#226).

### Fixed

- `connect()` stops the connection attempt when canceled before the first
  connection, so the client cannot connect and publish discovery requests after
  cancellation (#224).
- Diagnostic reports summarize table replies by row count and withhold malformed
  replies, so device names and other private payload content stay out (#225).

### Documentation

- The roller lock gates the slat axis, and the `block` section of
  `docs/commands.md` now says so. A lock applies to a direction and not to an
  axis, so a cover with closing blocked also refuses a slat turn toward closed.
  The section carries a table for both axes and both directions, and
  `set_roller_pos()`, `set_roller_lamella()`, `blocks_closing` and
  `blocks_opening` state it in place. A consumer that disables one control per
  blocked direction needs the slat controls on the same bit (#223).
- The same section records that the eight other Designer roller actions leave
  the lock alone. "Close permanently" and "Open permanently" are ordinary moves
  that a lock refuses in its blocked direction (#223).

## 0.59.0

A diagnostics snapshot carries no account name any more. Two of its entries key
on the MQTT topic, and every topic on an account's own tree holds the username
in the middle. A consumer cannot redact a secret that is itself a key, so it had
to rewrite those keys before it published anything. The library masks the
account segment itself now (#221).

### Added

- **`MAX_PANEL_FIELD`** is the highest touch field a panel write can address. A
  consumer checks a field number against it before the call, instead of holding
  a copy of a private constant (#220).
- **`AmpioValueError`** names an argument the API does not accept. Every check a
  caller can make first raises it: a value outside the range the frame carries,
  a mis-typed argument, an unlisted heating mode. `ValueError` is a base, so a
  handler that catches the builtin keeps working. What the install refuses still
  raises a plain `ValueError`, which is a module id no catalogue carries, or an
  output whose kind does not answer the verb. A consumer that catches
  `AmpioValueError` first tells a bad field number from a module that is not
  there (#220).

### Changed

- **`diagnostics_snapshot()`** masks the account segment of every topic key in
  `subscribe_failures` and `protocol_violations`, as in
  `ampio/fromDB/<account>/ob/+/state`. The masked key names the surface just as
  well. The log lines keep the real topic for the operator, and the global
  `ampio/from` tree carries no account and is untouched.

### Fixed

- **`AmpioObject.cover_parameters`** no longer survives a change of the object's
  component kind. A cover is the only kind that can carry travel parameters. A
  catalogue re-seed used to fold the old value back onto a row that had left the
  roller class, which contradicted the field's own contract (#219).

## 0.58.0

A cover now reports how long it takes to travel. The module stores the opening
and closing time of every roller channel. The Designer has always shown them,
but the library never read them. Position estimation needs them, so a consumer
had to ask the user to measure by hand.

### Added

- **`AmpioObject.cover_parameters`** holds one cover channel's stored travel
  configuration. The fields are work mode, opening and closing time, additional
  calibration, slat movement time, reversal lag, and the two motor start lags.
  Admin sweep only, and None on a board whose roller layout the library has not
  proven. The proven boards are the M-ROL-4s and the M-REL-2.
- **`CoverParameters`** is the value type. Travel time reads in seconds, the
  sub-second fields in milliseconds, and calibration as a percent, 0 to 50,
  stored as the Designer shows it.

## 0.57.0

Every reading the broker already holds now arrives at `connect()`. The retained
raw tree lands before the catalogue can route it, so the library used to discard
it and rediscover a subset over the following minutes. On the reference install
that is 92 bridged objects and 27 module health readings, present at the moment
`connect()` returns rather than several minutes later (#204).

A cover can be locked. A Designer logic rule can block a cover's movement, and
the module then drops every command for the blocked direction, the API included.
The state push already carried the flag and the library dropped it, so a
consumer saw a normal cover that quietly refused to move (#202).

Every fact the library holds now has one source per account tier, and a reply
that lacks what its surface always serves is refused instead of read. The tier
is fixed before the first connect, so there was never a reason to resolve a fact
by trying one source and then another.

The model stops typing a served fact as optional, and the admin-only read
surface refuses a standard account instead of reading empty. Both were places
where a consumer could not tell "the server did not say" from "the account is
not served this".

### Added

- **`AmpioObject.block`** holds the module's roller lock, verbatim. The module
  keeps two bits per cover. Bit 0 blocks closing and bit 1 blocks opening, so
  the value runs 0 to 3. None on everything that is not a cover.
- **`AmpioObject.blocks_closing`** and **`AmpioObject.blocks_opening`** read one
  bit each. Both read False when no lock is reported.
- **`AmpioProtocolError`** is raised when a reply lacks a column its surface
  always serves, or is not the surface's own document shape. The client catches
  it, reports it, and keeps the connection up.
- **`diagnostics_snapshot()`** gains two entries. `connection`
  `protocol_violations` maps each topic whose reply was refused to the reason.
  `params_gap` lists the granted objects the `params_devices` table carries no
  row for.

### Fixed

- **The retained raw replay is no longer thrown away.** The broker replays its
  retained raw tree within a second of the subscribe, which is before any
  catalogue reply, so every replayed value used to hit an empty routing table
  and drop. On the reference install that discarded 2997 channel values and 27
  module health frames on every connect. The store now holds a replayed frame
  until the catalogue builds the routing, then folds it in. A live frame for a
  channel no object exposes still drops, because nothing will ever route it.

  What a consumer sees changes at connect. Before: no object bridged, no voltage
  or temperature, and both filling in over minutes as modules happened to
  broadcast again. After: 92 bridged objects and 27 voltage readings the moment
  `connect()` returns. The low-latency input path is live from the first connect
  rather than from the first press of each button (#204).

### Changed

- **One source per fact, per tier.** The administrator catalogue carries
  `params`, `czas`, and `url` on every row, and `data/params_devices` carries
  them for a standard account. The library reads whichever one its tier serves.
  It no longer tries the catalogue column, then the held table, then the
  previous value.
- **The `data/states` snapshot is the only initial-value source.** It answers
  both tiers, and it lists every object that holds a value, so the
  `config/devicesDetails` `stan_json` column is no longer read.
- **A malformed reply is refused, not tolerated.** Every catalogue, module list,
  config table, snapshot, and server-info reply must carry the columns the
  surface serves. The scene catalogue and the `locations` name table keep their
  row tolerance, because their row shapes are not pinned against live replies.
- **The held config table survives an eviction.** A re-granted object reads its
  Designer config flags at once, instead of reading them as unset until the next
  table reply.
- **The catalogue columns are no longer optional on the model.**
  `AmpioObject.id_urzadzenia`, `.typ_komponentu`, `.interpretacja` and
  `.funkcja` are required, as are `AmpioModule.mac`, `.mac_global`,
  `.typ_urzadzenia`, `.wersja_softu`, `.wersja_pcb`, and
  `AmpioServerInfo.user_id`. Every live row carries them, so a consumer drops
  its None checks. `AmpioServerInfo.access_tier` is an `AccessTier` rather than
  an optional one.
- **`modules`, `mserv` and `module_for()` raise on a standard account.** The
  M-SERV serves the module catalogue to the admin login alone, and an empty
  mapping reads the same as an install with no modules. `resolve_records()` and
  the raw writes already refused that account.
- **`mserv` no longer guesses.** It is the module row whose `mac_global` or
  `mac` is the server's self-reported mac. The former fallback to "the one
  hub-typed module" is gone, and with it `device_types.is_hub`.
- **An `info` reply that contradicts the session's tier is refused.** The
  username decides the tier and the reply's account id states it, so a
  disagreement means every subscription is aimed at the wrong surface.
- **The `locations` name table and the `stan_json` blob are strict too.** Every
  name-table row carries an id and a name, and every snapshot blob carries its
  `state` and its `on` stamp. The library refuses a reply that drops one, rather
  than skipping the row or seeding a value nothing can order. That retires the
  undated-seed path: a seed always carries the M-SERV stamp it was reported at.
- **The scene catalogue and the two room tables are strict too.** A scene row
  carries `id`, `parentId`, `sceneName`, `active` and an `Infos` annex, and
  every annex entry carries the object id its action targets. A `groups` row
  carries an id and a non-empty name, and a `group_devices` row both of its join
  keys. A row that drops one is refused, rather than read as a scene that
  touches nothing or an object with no room. `parse_rooms()` now takes the two
  parsed tables rather than raw rows.
- **`AmpioScene.parent_id` is now `AmpioScene.group_id`.** The wire's `parentId`
  names the room the Ampio app presents the scene in, an id of the `groups`
  table, and not another scene. The old name invited a scene tree the M-SERV
  does not keep. The choice places the scene for display. It does not scope what
  the scene can touch, because a scene's actions reach any object.
- **A per-object state push must carry its value and its `on` stamp.** The
  payload is a JSON object, and the library no longer reads a plain-text payload
  or stamps a push with its own clock. `StateUpdate.on_ms` is required, and the
  local-stamp bookkeeping now has one writer: a raw channel edge, the one report
  that carries no stamp at all.
- **A panel write always sends the full touch field mask.** The frame used to
  narrow to the panel's advertised field count once a record sweep had read it.
  A panel reads the width its own count needs and ignores the rest, so the two
  widths did the same thing, and only the narrow one could reject a field
  number. `set_panel_backlight()` and `set_panel_status_light()` now refuse a
  field above 24, the most a frame can carry, and a field the panel does not
  have is accepted and ignored by the panel.

### Notes

The bits are independent. A cover with `block` 2 refuses an opening command and
runs a closing one. Designer sets them through three roller actions it names
"Disable movement", "Disable closing" and "Disable opening", and a rule holds
the lock for as long as its trigger holds. A wind alarm can leave a cover
blocked for a long time.

No `/api` verb sets or clears the flag, so this is a read. Both the live push
and the bulk `data/states` snapshot carry it, and a push without the field keeps
the last value, the way `lammel` does.

The column sets come off the reference install: 194 catalogue rows, 39 module
rows, 151 config rows, and 141 snapshot rows, each carrying every column the
library reads. The snapshot covers exactly the objects whose catalogue row
carries a value, which is why dropping the catalogue seed loses nothing.

A refused reply costs that one message. It latches no discovery signal, so
`connect()` returns False exactly as it does for silence, and
`protocol_violations` is what tells the two apart. A consumer that reads
`AmpioObject.params` before `wait_for_initial_discovery()` returns True can
still see a standard account's config flags unset, because the two app-sync
replies arrive in no fixed order.

### Tools

- **`tools/modules.py`** prints the module inventory an admin account receives:
  one row per module with the model, the firmware version, the supply voltage,
  the temperature, and the size of the capability map. `--function BUZZER`
  narrows the list to the modules that carry one capability, `--module <row>`
  prints one module's whole map, and `--watch <seconds>` counts how many modules
  broadcast a reading while the connection stays open. The script needs the
  admin login, because the description sweep behind it reads the `device_api`
  tree. It sends no command to any module.

## 0.56.0

A touch panel's colours and its touch lock are settings you change in the
Designer and then live with. The same panel accepts a runtime frame for each,
and the library now sends them (#196). Nothing is written to the module's
configuration, so a panel restart returns its stored defaults.

Colour is addressable per touch field, not once per panel. A single field can go
red while the rest stay white, which is what makes the frame worth having over
the stored setting it overrides.

### Added

- **`set_panel_backlight()`** sets the resting colour of a panel's touch field
  icons, as red, green, blue, and white. `fields` names the 1-based fields to
  colour and defaults to every field the panel has.
- **`set_panel_status_light()`** sets the colour the status indicators show. The
  same shape without the white channel, which the indicator does not have.
- **`lock_panel()`** and **`unlock_panel()`** make a panel ignore every touch
  for a time, and release it early. A locked field broadcasts nothing at all,
  not even the press.

### Notes

The lock always expires. There is no indefinite form, a zero time is a lock of
zero length rather than a latch and is refused, and a single lock caps at 655.35
s. Holding a panel locked means re-arming before the current lock runs out.

No lock status exists. Nothing on the bus reports whether a panel is locked, and
a locked panel is indistinguishable from an idle one, so no consumer can read it
back.

Neither colour has a readback either. All four methods are admin only, like the
rest of the CAN write tree, and none of them needs a record sweep first.

## 0.55.0

A module's `device_api` record says more about the module than the library read
from it. The library dropped two of its fields, a capability blob and a settings
blob. This release reads both, in the sweep that already fetches the record, so
neither costs an extra request.

The capability blob pairs function ids with channel counts (#197). It answers
"can this module do X, and on how many channels" directly, rather than by
inferring it from the device type and the board revision.

The settings blob holds a touch panel's stored appearance and behaviour (#194).
It carries the colours, what each field does on a touch, and when the panel
dims. Its layout depends on the touch field count, and that count is one of the
capabilities, so the second read is built on the first instead of on a table of
board revisions.

### Added

- **`AmpioModule.capabilities`**, a mapping of function id to channel count,
  read from the same `resolve_records()` sweep that reads the module record. It
  costs no extra request. Empty on a standard account, and until a sweep covers
  the module.
- **`ModuleFunction`**, an `IntEnum` naming the function ids. Membership covers
  the ids a module on the baseline install advertises. The mapping stays keyed
  by the raw id, so a function this library does not name still reads through
  under its number.
- **`AmpioModule.panel_settings`**, a touch panel's stored appearance and
  behaviour settings, read from the `params` blob in the same sweep. It covers
  the touch field and status colours, the per-field light signal, sound, and
  backlight flags, the touch lock membership, and the dimming delay and
  brightness. None on anything that is not a panel whose layout is proven.
- **`PanelSettings`** and **`PanelLightSignal`** for the above.

### Changed

- A `resolve_records()` sweep now reports **one** `ModuleUpdated` event for a
  module whose record, capabilities, and panel settings change, instead of one
  event per fact.

## 0.54.1

Home Assistant runs a multi-entity service call as one task per entity. A scene
that commands many Ampio objects therefore fires that many publishes at once,
and each one waits for its PUBACK. aiomqtt logs a warning for every publish
above ten in flight. One "turn off every light" call therefore left a burst of
`There are 11 pending publish calls.` lines in the log (#192). The publishes all
completed.

### Fixed

- **A burst of concurrent commands logs no pending-calls warnings.** The session
  object turns the aiomqtt threshold off. Every publish already carries its own
  PUBACK deadline and raises `AmpioTimeoutError` when the broker does not
  answer, so the in-flight count adds no signal.

## 0.54.0

The Designer's Devices tab has an "Identify device" button that lights a
module's CAN LED steadily, so an installer can find the module in the cabinet
(#187). The library had no way to send it. The frame pair was proven live on a
M-ROL-4s and a M-DOT-9, and the client now wraps it on the admin tier.

### Added

- **`identify()` and `identify_stop()`** light and release a module's CAN LED,
  addressed by `AmpioModule.id`. The module holds identify until the stop, and
  the library schedules no stop by itself. No readback exists, so neither takes
  `confirm=`.

### Documentation

- `docs/panel-writes.md` gains "Module identify": the frames, the LED per module
  family (a M-DOT-9 lights the LED on its back and nothing on the front), and
  the no-readback rule. `docs/account-tiers.md` lists the write as admin-only.
  `docs/raw-channel-bridge.md` notes that the `from` tree spells the mac in
  uppercase hex and the `to` tree in lowercase.

### Tools

- `tools/dump.py` takes a client id unique per run, so two captures at once no
  longer kick each other off the broker.

## 0.53.0

`AmpioModule.last_seen` is the per-module liveness signal that 0.51.0 and 0.52.0
refined. `diagnostics_snapshot()` returned no module list, so a consumer's
diagnostics download could not show which module went quiet (#180).

### Added

- **`diagnostics_snapshot()` gains a `modules` list.** One row per known module,
  sorted by id, with `id`, `mac`, `typ_urzadzenia`, `model`, `last_seen`,
  `supply_voltage`, and `temperature`. The user-given module name stays out of
  the row. The snapshot stays credential-free.

## 0.52.0

`AmpioModule.last_seen` is documented as the local receive time of live
evidence: a state push or raw edge for one of the module's objects, or its own
diagnostics broadcast. The broker replays its retained store on every subscribe
with the retain flag set, and the store applied that replay through the same two
paths, so right after a connect every module with a retained raw value or
diagnostics frame read as seen now, alive or not (#174).

### Changed

- **A retained replay never stamps `last_seen`.** The connection loop passes the
  message's retain flag into the store. A replayed raw edge still sets the value
  and raw ownership, and a replayed `b/4F` frame still sets the voltage and the
  temperature and still emits `ModuleUpdated`. Neither counts as evidence that
  the module is alive, so after a connect `last_seen` stays None until a real
  push arrives, up to one broadcast period for a module with no object traffic.

## 0.51.0

The M-SERV broker replays retained values into a QoS 1 subscription through a
queue of 1000 messages per client and drops the surplus (#168). The admin raw
state tree holds more retained values than that on a full install, so every
prefix subscribed after the overflow point lost its replay on each connect. The
reconnect resync that the raw-bridge page promised was partial.

### Changed

- **The four raw state wildcards subscribe at QoS 0.** The broker delivers QoS 0
  without a queue slot, so the retained replay arrives whole. Live-proven on the
  reference install: the client receives every `f`, `i`, `o`, and `a` value
  within five seconds of a connect, where the QoS 1 subscription received part
  of `f` and nothing after it. Every other filter keeps QoS 1. A raw edge lost
  on a socket drop returns with the next replay, because every channel is
  retained.
- **The reconnect backoff caps at 15 s** instead of 60 s (#69). Designer
  reconnects on a flat 2 s loop, so the M-SERV tolerates far more. The cap
  bounds how long a consumer stays stale once the broker is back. The
  exponential shape and the jitter stay.
- **`tools/dump.py`** takes `--qos` and marks each message the broker replayed
  from its retained store with an `R`.

### Fixed

- **The raw-bridge page** said the `b/4F` diagnostics broadcasts are not
  retained. The broker retains the last frame per module, so the values are
  present from the subscribe replay. The page now also states that a replayed
  frame refreshes `last_seen`.

## 0.50.0

An M-CON-485 lands each Modbus reading in an integer sensor slot, and Designer
turns the slot into a `bit8`, `bit16`, `sbit16`, or `bit32` object (#169). The
library classified the 8-bit and 32-bit subtypes only, and nothing on
`AmpioObject` said what the number means, so a consumer could give the entity
neither a unit nor a device class. Designer carries both per object. The "Unit"
field is the `url` column, and the "String format" field is the `format` column,
a printf conversion the dropdown composes with the unit. Both reach the
restricted tier. The library now serves the columns and derives the unit and the
display precision from them.

### Added

- **`AmpioObject.url` and `AmpioObject.format`** - the two Designer columns,
  verbatim, on both tiers. `format` rides both catalogues. `url` rides
  `devicesDetails` and the unfiltered `data/params_devices` table, which
  supplies it where the app-sync catalogue omits it, the way `czas` is served.
- **`AmpioObject.unit`** - the literal text after the last printf conversion in
  `format`, else the stripped `url`, else None. Designer's editor states that
  the format overwrites the unit, so the format tail wins when the two disagree.
  The single space Designer writes for "without unit" reads as None. None on
  every kind but a sensor.
- **`AmpioObject.decimals`** - the explicit precision of a fixed-point
  conversion in `format` (`%.3f A` reads 3), else None. None on every kind but a
  sensor.

### Changed

- **`bit16` and `sbit16` classify as numeric measurements.** They join `bit8`
  and `bit32` in the open `value_<interpretacja>` family, so all four integer
  slots mint `value_<n>` keys. Before, the two 16-bit subtypes classified as the
  generic `value` sensor.

### Documentation

- `docs/classification.md` names the four-subtype family and the unit and
  precision sources. It states where Designer's "Divide by" lives and that the
  M-SERV applies the divider to the published state, so the library carries no
  scale logic.

## 0.49.0

An object added in Designer reached an admin session only on a reconnect, a
`refresh()` call, or a `refresh_interval` tick, while a standard account saw it
at once (#166). The M-SERV pushes the app-sync tables into every account
namespace a few seconds after a save, the admin one included, and the standard
tier parses that push as its catalogue. It never pushes the `config` catalogues
an admin session builds on. The admin client now watches the retained digests
the same push rewrites and re-requests its catalogues.

### Changed

- **The admin client subscribes to `md5/devices` and `md5/params_devices`.** The
  two filters lead the SUBSCRIBE packet: the broker replays retained values in
  filter order and caps its QoS 1 queue at 1000 messages, and the raw tree alone
  exceeds that on a full install, so a digest listed after it would never seed.
  The replay seeds the comparison. A digest that then differs re-requests
  `devicesDetails` and `devices`, and the reply's diff fires `ObjectAdded`,
  `ObjectUpdated`, `ObjectRemoved`, and the module events, so a Designer save
  surfaces on both tiers without a reconnect. The re-request opens no snapshot
  cycle, so a live value pushed since the last request keeps outranking the
  reply's `stan_json`. `refresh_interval` stays as the fallback for a change the
  M-SERV pushes no digest for.

### Documentation

- `discovery-flow.md` describes the Designer-save push per tier, and
  `protocol.md` records what the M-SERV publishes unasked on a save.

## 0.48.0

The M-DOT panels carry a piezo buzzer that the Designer drives through raw
condition-action frames (#164). It has no DB object, no `/api` verb, and no
state topic. The library had no way to reach it. Both frame forms were proven
live with microphone recordings, and the client now wraps them on the admin
tier.

### Added

- **`buzz()`, `buzz_pattern()`, and `buzz_stop()`** sound, pattern, and silence
  a panel's buzzer, addressed by `AmpioModule.id`. A beep takes a tone (1 to 31)
  and a length up to 2.55 s. A pattern takes two tones, their lengths, a cycle
  count where 0 repeats until stopped, and a delay. The stop sends the silent
  one-cycle sequence and then the simple OFF, which covers a running pattern and
  a plain beep. No readback exists, so none takes `confirm=`.

### Documentation

- `docs/protocol.md` gains "Panel buzzer": the frames, the tone formula (16576
  Hz / (tone + 1)), the loudness table, and the stop rules.
  `docs/account-tiers.md` lists the buzzer write as admin-only.

## 0.47.0

The admin-tier raw output write sent function `0x30` to every relay object on a
CAN module, and an open-collector output (leaf class 67, the M-INOC) drops that
byte (#160). The write returned without an error and nothing moved. The Designer
sends `0x32` to that class, live-proven on the reference install, and the output
echoes on the raw `a` prefix instead of `o`, never on its object topic.

### Changed

- **The raw output frame takes its function byte from the leaf class.** Class
  257 (relays, panel LEDs) keeps `0x30`, class 67 takes `0x32`. A relay object
  on any other class, or without a leaf, takes `/api`. Server-owned outputs and
  `pulse_ms` writes stay on `/api` as before.
- **The `a` prefix is bridged for open-collector relays.** Such an object reads
  the module's u8 report (`255` or `0`) as its state, `confirm=` resolves on
  that edge, and the admin tier subscribes to `ampio/from/+/state/a/+`.

### Documentation

- `docs/protocol.md` states the byte per class and the OC echo.
  `docs/raw-channel-bridge.md` marks `a` as bridged for class-67 relays.

## 0.46.0

`AmpioObject.pulse_ms` served the raw `czas` column on every component type,
while the Designer editor offers that field, "turn-on time", on a fixed list of
types only (#143). A camera reads the same column as a refresh time in
milliseconds, so a consumer that treated a positive `pulse_ms` as "this object
pulses" mislabeled it. `pulse_ms` now reads the column on Designer's own list
and 0 elsewhere, and the raw column is served as `czas`.

### Added

- **`AmpioObject.czas`** - the `czas` column as served, in 10 ms ticks, on both
  tiers. Its meaning follows the component type.

### Changed

- **`AmpioObject.pulse_ms` is a property gated by component type.** It reads
  `czas` times ten on the types whose Designer editor renders the turn-on time
  field (relays, flags, dimmers, the RGB kinds) and 0 on every other type, a
  camera and a cover included. Before, it was a field that carried the column
  for every type.

### Documentation

- `docs/identity.md` names Designer's type list as the gate and states the
  camera meaning of the column.

## 0.45.0

An object whose Matter box was checked and unchecked in Designer keeps its type,
its module id, its rooms, and its state, and loses its leaf. Since 0.43.0 it
stays visible, but it still had no module on the restricted tier and no Designer
record on any tier (#157, #158). Both now resolve from facts the catalogue
already carries.

### Added

- **`AmpioObject.sibling_module_mac`** - the override mac that leafed objects on
  the same `id_urzadzenia` embed, read out of each catalogue reply on both
  tiers. None without such a sibling in the catalogue this tier holds.
  `module_mac` stays the leaf-parsed fact, and no helper picks between the two.
- **`flaga` resolves a record.** The binary-flag description class joins a flag
  to its entry, so a flag reads its Designer location and Matter type like a
  relay does.

### Changed

- **`resolve_records()` joins a leafless object through `funkcja`.** The module
  comes from the object's `id_urzadzenia` row and the channel from `funkcja`
  minus one, the relation every leafed object of the resolvable kinds holds on
  the reference install. The leaf stays the key when present.

### Documentation

- `docs/identity.md` states the `funkcja` relation and its one exception, the
  M-SENS analog inputs, adds the flag class to the proven table, and describes
  `sibling_module_mac` next to `module_mac`.

## 0.44.0

`resolve_records()` asked each module for its record by the override mac, and
the `device_api` tree answers on the factory id only (#154). Every module with a
Designer override, the M-SERV's own row included, stayed silent on each pass,
and its objects never got a record. The list reply of the same tree carries
every module's record in one message, tagged with both ids. The pass now reads
that one reply.

### Changed

- **`resolve_records()` reads `device_api/to/list` once** instead of a
  per-module `get_data` pass. One reply in about a second replaces a serial pass
  of about forty seconds on the reference install. The M-SERV's own record is
  read like any other, so its virtual outputs resolve a location and a Matter
  type.
- **`RecordSweep.silent_macs`** now means a catalogued module missing from the
  list reply. `answered_macs` is the reply's mac set, and the M-SERV's row
  appears in one of the two like any other module.
- **`timeout`** bounds each of the two replies, the name table and the list. A
  list that never arrives raises `AmpioTimeoutError`, as a missing name table
  already did. Before, silence produced an all-silent sweep.

### Fixed

- Modules with a Designer override mac resolve their records. The per-module
  path keyed by the override never answered for them.

### Documentation

- `docs/identity.md` and `docs/protocol.md` describe the list pair, the
  factory-id keying of `get_data`, and the new coverage semantics.

## 0.43.0

`AmpioObject.visible` read `leafId` as the visibility marker, and Designer
clears that field when an object's Matter box is unchecked (#152). One click
turned a real object, with its type, its module, its rooms, and its state, into
an invisible row for every consumer, and `AmpioClient.module_for()` lost its
module too. The `params` DELETED bit is the one wire-side visibility signal. A
live join of the config catalogue against the app-sync catalogue shows that
every row app-sync omits carries the bit, and that the unfiltered params table
serves the bit for the hidden rows app-sync still lists. So `visible` now reads
the bit alone.

### Changed

- **`AmpioObject.visible`** is `not hidden`. A row with an empty `leafId` and a
  clear DELETED bit is visible. Before, such a row was invisible unless it was a
  system object. `is_system` stays a public property but no longer enters the
  predicate. A hidden system object reads exactly as before.
- **`AmpioClient.module_for()`** gates on mac agreement only when the object
  carries a leaf mac. A leafless object resolves to its `id_urzadzenia` row as
  is. Before, it always returned None.

### Documentation

- `docs/identity.md` rewrites the visibility section around the DELETED bit,
  records what Designer's Matter uncheck clears and what a leafless object still
  carries, and states the app-sync membership rule observed live.

## 0.42.0

`resolve_records()` lost the tail of every install it could not sweep inside one
`timeout` (#149). The M-SERV answers the description requests one module at a
time. On the reference install the mean gap between replies is 0.75 seconds, so
the 10 second default covered about 13 modules of 39. Every module that answered
later had its reply discarded, and its objects read `record` None exactly as a
module with no record written does. The sweep now bounds the silence between
replies rather than the whole pass, and it reports which modules answered.

### Added

- **`RecordSweep`** - what `resolve_records()` returns. `records` holds the
  `{object_id: DesignerRecord}` map. `answered_macs` and `silent_macs` say which
  modules the pass read. A bare record map folds two cases together: an object
  reads `record` None because its module answered and wrote no entry, or because
  its module was never read. The two sets separate them.

### Changed

- **`resolve_records()` returns a `RecordSweep`.** The call used to return the
  record map directly. A caller that wants only the map reads `.records`.
- **`timeout` is now the sweep's idle window.** The sweep publishes every
  request, then ends once no further reply arrives for `timeout` seconds. It
  used to end `timeout` seconds after it started, with whatever had answered by
  then. The call therefore runs as long as the M-SERV needs, and the old
  guarantee that it takes at most twice `timeout` no longer holds. A caller with
  a deadline applies its own ceiling.
- **The sweep no longer requests the M-SERV's own catalogue row.** That row
  carries a mac but is not a CAN module. It answers no `get_data` request, so it
  used to land in the silent set on every pass.
- **`tools/dump.py` accepts `--request` more than once** and stamps each printed
  message with the seconds elapsed since the first request. This is what made
  the serial reply pattern visible.

## 0.41.0

The public API named one concept several ways across classes, and a few names
described how a value had been produced rather than what it holds.
`AmpioObject.raw_proven` said what had been proven rather than what the object
carries. `device_id` named an `int` module row id on `AmpioObject` and a `str`
host identifier on `AmpioServerInfo`. `AmpioObject.leaf_out_no` called itself an
output number even though the live catalogue returns it for `wej` (input)
objects too. This release renames 33 public names against five ordered rules, so
each name matches the surface it is read from or the wire verb it sends.

A lower-numbered rule wins wherever two could apply. R1 gives a field the name
of the database column or Designer key it is read from. R2 keeps an English name
only where the value itself was converted, not merely parsed or filtered. R3
names a command method after the wire verb it sends. R4 keeps a qualified
English name where the column name is a Python builtin or collides inside its
own class. R5 names a derived value for the thing it is, never for how it was
proven, how stable it is, or how unique it is.

### Added

- **`AmpioObject.sf_id` and `AmpioObject.sub_sf_id`** - the third and fourth
  `leaf_id` segments, the Designer's own special-function id and its
  sub-function id. Both parse the way `module_mac` and `leaf_io_no` already do,
  through a strict regex, and read None when `leaf_id` is empty or malformed. A
  `sub_sf_id` has meaning only inside its `sf_id`.

### Changed

- **Nothing changed behavior.** Every value, type, and wire payload a consumer
  reads is exactly what it was before this release. Only names moved, to the
  table below. `AmpioClient.diagnostics_snapshot()` is the one exception,
  because its `server_info` entry is built from the dataclass with `asdict()`,
  so that entry's keys follow the rename too, and `key` now reads as
  `server_key`.

| Where               | Old name                   | New name                   |
| ------------------- | -------------------------- | -------------------------- |
| `AmpioObject`       | `device_id`                | `id_urzadzenia`            |
| `AmpioObject`       | `name`                     | `opis_menu`                |
| `AmpioObject`       | `value`                    | `state`                    |
| `AmpioObject`       | `tilt_position`            | `lammel`                   |
| `AmpioObject`       | `raw_proven`               | `raw_owned`                |
| `AmpioObject`       | `leaf_out_no`              | `leaf_io_no`               |
| `AmpioObject`       | `stable_key`               | `leaf_key`                 |
| `AmpioObject`       | `unique_key`               | `object_key`               |
| `AmpioModule`       | `name`                     | `nazwa_urzadzenia`         |
| `AmpioModule`       | `type`                     | `typ_urzadzenia`           |
| `AmpioModule`       | `sw_version`               | `wersja_softu`             |
| `AmpioModule`       | `hw_version`               | `wersja_pcb`               |
| `AmpioServerInfo`   | `key`                      | `server_key`               |
| `AmpioScene`        | `name`                     | `scene_name`               |
| `ThermostatState`   | `measured_temperature`     | `measure_temp`             |
| `ThermostatState`   | `target_temperature`       | `set_temperature`          |
| `DesignerRecord`    | `name`                     | `desc`                     |
| `ModuleRecord`      | `name`                     | `desc`                     |
| `AmpioClient`       | `start`                    | `connect`                  |
| `AmpioClient`       | `stop`                     | `disconnect`               |
| `AmpioClient`       | `toggle`                   | `switch`                   |
| `AmpioClient`       | `set_color`                | `set_colors`               |
| `AmpioClient`       | `open_cover`               | `open`                     |
| `AmpioClient`       | `close_cover`              | `close`                    |
| `AmpioClient`       | `stop_cover`               | `stop`                     |
| `AmpioClient`       | `set_cover_position`       | `set_roller_pos`           |
| `AmpioClient`       | `set_cover_tilt`           | `set_roller_lamella`       |
| `AmpioClient`       | `turn_scene_off`           | `off_scene`                |
| `AmpioClient`       | `send_event`               | `set_event`                |
| `AmpioClient`       | `test_connection`          | `check_connection`         |
| `events.py`         | `BusEvent`                 | `BusEventRaised`           |
| `events.py`         | `BusEvent.number`          | `event_number`             |
| `classification.py` | `OPEN_SENSOR_KEY_PREFIXES` | `SENSOR_KIND_KEY_PREFIXES` |

`AmpioClient.stop_cover` becomes `AmpioClient.stop`, freed by `disconnect`
taking over the lifecycle sense of `stop`. A test or a consumer that keyed on
the word `stop` for shutdown now means the cover command instead.

- **`tools/smoke_test.py`** - repaired. It called `obj.is_sensor`, a property
  removed in 0.29.0, so the tool had raised `AttributeError` on every run since.

## 0.40.0

Two Ampio Designer objects can drive one physical output. Both carry the same
`leafId`, so `AmpioObject.stable_key` returns one key for both. A consumer keyed
on it keeps only one of the objects. `AmpioObject.unique_key` is the identity
that separates them.

### Added

- **`AmpioObject.unique_key`** - the per-object identity token (`obj_<id>`). It
  is unique among every object in one discovery snapshot, served on both account
  tiers, and never None. Use it as the per-object unique id, scoped per server
  with `AmpioServerInfo.key`. The physical output an object drives stays on
  `stable_key`, which several Designer views of one output share by design. The
  full model lives in [`docs/identity.md`](docs/identity.md).

### Changed

- **`AmpioObject.stable_key`** - unchanged in behavior, and now documented as
  what it actually names, the physical output an object drives. Several Designer
  views of one output share one `leafId`, so it cannot separate them.
- **`docs/identity.md`** - names `unique_key` as the identity a consumer keys
  on, and corrects the object table's claim about the database object id. An
  object delete is soft on the `config` catalogue, so the autoincrement never
  renumbers and the id is stable in practice. `device_id` keeps its warning,
  because it mirrors the module row. Adopting `unique_key` re-keys every entity
  a consumer built on `stable_key`.

## 0.39.0

Designer's per-object "time" surfaces as `AmpioObject.pulse_ms` (#141). The
value pairs with the timed write the client has carried since 0.8.0:
`set_value(pulse_ms=...)` is the only path that pulses, because the M-SERV never
applies the configured time server-side.

### Added

- **`AmpioObject.pulse_ms`** - Designer's `czas` column in milliseconds (the
  wire unit is 10 ms ticks), 0 when not configured. Live probes pinned the
  semantics: a plain `turnOn` or `setValue` latches the object even when the
  time is configured, and an explicit time argument is authoritative in both
  directions - the configured value neither stretches nor caps it. The timed
  form works on every switchable output type probed (relay, flag, dimmer),
  independent of the bell marker, so the field is the app's default pulse
  length: pass it to `set_value(pulse_ms=...)` to honor it. Served on both
  tiers - `devicesDetails` carries the column, and the unfiltered
  `data/params_devices` supplies it where the app-sync catalogue omits it. The
  full semantics live in [`docs/identity.md`](docs/identity.md).

## 0.38.0

Designer's "Bell object" checkbox surfaces as `AmpioObject.bell` (#139). The
checkbox marks an object that is meant for a single press: the Ampio app renders
it as a press-only button instead of a toggle. A consumer can now model such an
object as a press-only entity instead of a switch.

### Added

- **`AmpioObject.bell`** - True when the object is a `przekaznik` or `flaga` and
  `params` bit 15 (`OPTION1`) is set. The bit is a generic per-type option
  slot - on other component types it carries an unrelated meaning (slider
  layout, lamella step), so the property gates on the component type. The marker
  is readable on both account tiers, because `data/params_devices` serves
  `params` unfiltered. It is display intent: whether the output auto-releases is
  the module's own configuration. The per-type `OPTION1` labels are documented
  in [`docs/identity.md`](docs/identity.md).

## 0.37.0

The diagnostics snapshot no longer leaks location and identity facts through the
raw server-info payload (#137). The `info` reply carries the account's street
address, GPS coordinates, the per-server cloud endpoint, and the server's public
key. The parsed `server_info` excludes them by construction, but
`last_payloads["info"]` kept the reply verbatim. A consumer's key-based
redaction cannot reach inside one string, so the values passed through to
attached bug reports.

### Changed

- **`last_payloads["info"]` is retained in redacted form** - every value outside
  the safe-key set (`mac`, `userId`, `serverVersion`, `serverRevision`,
  `mqttVersion`, `Status`) is masked with `**REDACTED**`. Keys stay visible, so
  the reply's shape still reads in a report. The allowlist also covers private
  fields a future firmware adds.
- **An unparseable info reply is withheld outright** - a truncated JSON string
  can carry the private fields in clear text, so the info entry never keeps bad
  bytes. Every other endpoint keeps its bad bytes for diagnostics.

## 0.36.1

A cleared Designer entry never leaves the CAN record (#135). A live probe showed
that a clear rewrites the frame in place with sentinel values: `outLoc` 16383,
`outType` 0, and the placeholder description `.`. The absent-entry state #135
assumed does not occur on the Designer path, so the keep-previous-record rule
stands. The record parsers now read the sentinels as absent values.

### Fixed

- **`record.name` no longer surfaces the `.` placeholder** - a cleared
  description reads None on both the object and the module side.
- **`outLoc` 16383 reads unassigned by rule** - previously it read as unassigned
  only through a names-table miss.

## 0.36.0

One field, one fact (#133). The record sweep no longer mutates the shared
catalogue fields, so a consumer can build identical entities on both account
tiers at any time, sweep or no sweep. Everything the CAN description record
proves now lives in a nested, explicitly admin-guarded `record` bundle, and the
record's own description string surfaces for the first time.

### Breaking

- **`AmpioObject.location` and `AmpioModule.location` removed** - the facts
  moved to `record.location` on both classes.
- **`resolve_locations()` renamed to `resolve_records()`** - it returns
  `{object_id: DesignerRecord}` now, the full bundle instead of the location
  names alone.
- **The sweep never touches `matter_device_type`** - the field is the catalogue
  `type` column, identical on both tiers; the record's authoritative tag is
  `record.matter_device_type`. Consumers that relied on the in-place refinement
  read the record field instead.
- **A sweep entry replaces the whole bundle** - the old refine-never-clear rule
  for the Matter tag is gone; what the module answered is what the bundle holds,
  None fields included.

### Added

- **`AmpioObject.record`** (`DesignerRecord`) - `location`,
  `matter_device_type`, and `name` from the object's CAN description entry.
  `None` on the restricted tier and before a sweep.
- **`AmpioModule.record`** (`ModuleRecord`) - the DEVICE_NAME entry:
  module-level `location` and the CAN-resident module `name`.
- **Record names** - the per-output and per-module `desc` strings were parsed
  and discarded before; they now surface as `record.name`.

### Fixed

- **Held object records survive catalogue re-seeds across partial sweeps** - the
  held table accumulates per joined object instead of being replaced wholesale
  per sweep, so a refresh no longer drops what an earlier partial sweep proved.

## 0.35.0

The Designer read-only checkbox becomes a readable fact (#130). A live probe on
a flag marked read-only established what the checkbox does on the wire. The
M-SERV drops every `/api` write to such an object before the CAN bus, on both
account tiers, with no echo and no error. The only announcement is bit 6 of the
object `params` bitfield, which the Designer bundle names `READ_ONLY`. The
catalogue serves that field to both tiers, so any consumer can detect it.

### Added

- **`AmpioObject.read_only`** - True when Designer marks the object read-only
  (`params` bit 6). The M-SERV enforces the marker server-side, so a write to
  such an object is a guaranteed silent drop. A consumer keeps the entity's
  platform and rejects writes while the flag is set. The checkbox can change at
  any time, and a platform swap would break the consumer's entity identity on
  every change.

### Documentation

- `docs/identity.md` records the full Designer `params` bit enum from the web
  bundle, and a new section on the read-only marker: server-side enforcement,
  detection on the restricted tier, and the fact that the owning module never
  learns the marker.
- `docs/protocol.md` lists the read-only drop next to the grant-scoped drop, and
  adds it to the silent-drop list that bounds `confirm=` timeouts.
- The README warns that Ampio does not guarantee the stability of the wire
  surfaces across server and module firmware updates, links a prior
  integration's abandonment over exactly that, and recommends a full backup -
  ideally a microSD card image - before any update.

## 0.34.0

Flags become a promised target of the switch verbs (#125). The pass-through
already worked, because a flag's kind is an `InputKind` and no output gate
applies to it. What was missing was the contract, so a consumer could not build
on it. The Home Assistant integration wants to model a writable flag as a switch
entity, and this release makes that safe to do.

The same probe settled the read-only half. A `wej` object answers no write at
all. `turnOn`, `turnOff`, and `setValue` were all sent live to two `wej` objects
on both account tiers, and every call produced no effect and no reply.

A second probe closed the per-command fade question (#126). No such primitive
exists, and the Matter bridge's apparent support for one is phantom.

### Added

- **`InputKind.switchable`** - the `turnOn` / `turnOff` / `switch` verb family,
  carrying the same claim it does on `OutputKind`. A consumer can now partition
  writable inputs from read-only ones with one predicate across both classes,
  instead of hardcoding the `flaga` type key. True for `flaga` alone. `wej` is
  False on live proof. `detekcja` and `symulacja` are False because neither has
  been driven.

### Documentation

- **No per-command fade exists, and the apparent gap was phantom** (#126). The
  M-SERV Matter bridge advertises a transition on its dimmable outputs and
  ignores the value. Driving one dimmable output through the bridge with
  transition times of 0, 5, and 20 seconds produced an identical CAN frame
  sequence every time, and the output reached its new level in about 0.3 seconds
  on all three runs with no intermediate steps. `docs/protocol.md` now records
  that ramps are device-side `fadeTime` configuration only, so a consumer
  rightly omits a transition on a light service call.
- The switch verbs name flags as supported targets, in the client docstrings and
  in `docs/protocol.md`. A flag rides `/api` on both account tiers and never
  takes the raw CAN write path.
- `docs/protocol.md` records that a `wej` answers no write on either tier, and
  warns against aiming the raw output frame at a flag channel or an input
  channel. Each leaf class numbers its channels in its own space, so that frame
  drives the binary output holding that number, which is a different device on
  the same module.

## 0.33.0

Touch-panel status LEDs become first-class outputs (#119, part of #60). The
M-DOT panels expose one binary output per touch field - the status LED - but
those outputs ignore the whole `/api` command surface and the per-channel
`ampio/to/<mac>/o/<ch>/cmd` form, an Ampio limitation that leaves a standard
account no path to them at all. The write that works is the raw CAN frame the
Designer SPA itself sends, captured and replicated live on a baseline install,
on a panel LED and a relay output alike.

### Changed

- **Admin binary-output writes ride the raw CAN frame** - on the admin tier
  `turn_on()`, `turn_off()`, `toggle()`, and `set_value()` publish
  `30f9<value><channel>` to `ampio/to/<machex>/raw` for every `przekaznik` on a
  CAN module, addressed purely by the object's own leaf (mac plus the 0-based
  `AmpioObject.leaf_out_no`) - deliberately dumb routing, with no module-type
  table to maintain. `confirm=` works unchanged: the raw `state/o` edge echoes
  in ~30-50 ms and the per-object push in ~150 ms. Two writes stay on `/api`:
  the M-SERV's own virtual outputs (DB residents, not CAN modules) and every
  `pulse_ms` write (the raw frame has no timed form - a panel output therefore
  cannot pulse, surfaced by `confirm=`). `toggle()` on the raw path inverts the
  state the store holds. The restricted tier keeps the `/api` form everywhere,
  which a panel output silently ignores. Writes to a condition-bound LED apply
  and are then re-asserted by the module's own logic within seconds - durable
  control needs an output left out of Designer logic (docs/protocol.md, "Panel
  outputs").

### Added

- **`o` raw-channel bridge** (#119) - the admin session now subscribes
  `ampio/from/+/state/o/+` and bridges binary-output channels to their
  `przekaznik` objects, exactly as the `f`/`i` input bridge works: retained
  resync, raw-first latency, `raw_proven` ownership. A panel's LEDs gain their
  only state surface; a relay's outputs gain the same raw-first path, so their
  value reads the raw `"1"`/`"0"` form once an edge arrives - the form `is_on`
  already documents.

## 0.32.0

The device-metadata batch behind the HA topology contract pinned on issue #114:
the partition of objects into devices must build identically on both account
tiers, so everything here is either a tier-independent classification or
admin-only decoration that never moves an entity between devices.

### Added

- **`wej` classifies as `InputKind`** (#117) - the per-channel physical-input
  object the Designer creates for a wired button, a generic boolean like
  `flaga`. Its raw mirror rides the existing digital-input wildcard
  (`state/i/<funkcja>`), so an admin session gets the low-latency edge exactly
  as flags do; the per-object 255/0 form serves both tiers. `INPUT_KIND_KEYS`
  grows by `"wej"`, which trips a consumer's exhaustiveness test by design.
- **`AmpioModule.location`** (#114) - the module-level Designer "Lokalizacja"
  (where the box is mounted, not where its loads are), read from the DEVICE_NAME
  entry of the same `get_data` record `resolve_locations()` already fetches.
  None is authoritative for an answering module; an unswept module keeps its
  value, and the held table re-applies it across catalogue refreshes and
  evictions. `ModuleUpdated` dispatches on change. Admin tier only, like the
  rest of the `device_api` surface.
- **`AmpioModule.mounting`** (#115) - curated form-factor class per type code:
  `cabinet` (DIN rail), `wall` (panels, sensors, outdoor field devices), `flush`
  (in-box `-p` modules), None for virtual, bridge-only, handheld, and unknown
  codes. Derived like `model`; the table is `device_types.MODULE_MOUNTING`.
  Decoration for device info only - the topology contract forbids branching on
  it.

## 0.31.0

The dynamic catalogue. A running client already learned about additions and
evictions the account's catalogue reported at reconnect; this release makes an
addition a distinctly typed event and gives a long-running client a way to
notice one without waiting for a reconnect, plus the LAN discovery facts a Home
Assistant config flow needs to plan its own discovery path.

### Added

- **`ObjectAdded`** (#79) - an object's first event: dispatched instead of
  `ObjectUpdated` on initial discovery, a later catalogue addition, and the
  re-creation that follows an eviction. A subclass of `ObjectUpdated`, so an
  existing `of=ObjectUpdated` subscription keeps receiving these unchanged; a
  listener that wants only appearances subscribes with `of=ObjectAdded` instead.
  A consumer that asserts exact event types on a first appearance now needs to
  expect `ObjectAdded` rather than `ObjectUpdated`. Two other spots break the
  same way. Dataclass equality is class-exact, so
  `ObjectUpdated(obj) == ObjectAdded(obj)` is `False` even for the same object.
  And in a `match` statement, a `case ObjectUpdated():` arm placed before
  `case ObjectAdded():` shadows it, since case patterns test top to bottom.
- **`AmpioClient(..., refresh_interval=...)`** (#80) - opts into a periodic
  `refresh()` while the connection is up; `None` (the default) leaves the
  cadence to the consumer. Each cycle re-publishes the initial-discovery
  requests, so Designer additions and evictions surface as `ObjectAdded` /
  `ObjectRemoved` without a reconnect. An offline tick skips silently, and
  `stop()` cancels the task.
- **`docs/lan-discovery.md`** (#85) - what a live mDNS and DHCP/ARP probe found
  on the M-SERV's LAN presence: no service type or TXT record is Ampio-specific
  (a co-located Matter process shares the address but carries only generic
  Matter TXT data), so a Home Assistant manifest `zeroconf` matcher has nothing
  reliable to match; the DHCP-matcher facts (the Raspberry Pi OUI, shared by
  every Pi on the LAN, and the hostname) and why the config flow's unique id
  comes from probing the broker (`test_connection()`, `AmpioServerInfo.key`)
  instead.

## 0.30.0

The per-output location. Designer's "Lokalizacja" dropdown writes a location
pointer into the same CAN-resident description record as the Matter device type
tag, and the object catalogue never mirrors it - reading it back needs the same
`device_api` tree the Matter tag also lives on. `resolve_locations()` sweeps
that tree and joins each object to its entry, so `AmpioObject.location` carries
the Designer location name and `matter_device_type` gains a second, more current
source.

### Added

- **`AmpioObject.location`** (#25) - the Designer per-output location name,
  resolved by `AmpioClient.resolve_locations()`. None until a resolve has run,
  and for objects it could not match.
- **`AmpioObject.leaf_out_no`** - the last `leafId` segment, parsed as an int;
  the join key that pairs an object with its CAN description entry. None for an
  empty, malformed, or non-numeric segment.
- **`AmpioClient.resolve_locations()`** (#25, #110) - sweeps every catalogued
  module over the admin-only `device_api` tree, joins each object to its
  description entry through `(descType, leaf_out_no)`, and folds the result into
  the store: `AmpioObject.location` and a refined `matter_device_type` follow,
  each change dispatched as `ObjectUpdated`. A module that never answers is
  skipped rather than failing the whole sweep, so the returned map can be
  partial. Raises `RuntimeError` naming the tier on a non-admin account.
- **`AmpioClient.fetch_locations()`** restored (#25) - the `{location_id: name}`
  table behind Designer's "Lokalizacja" dropdown, admin tier only. Removed in
  0.19.0 pending the per-output pointer's route; `resolve_locations()` is that
  route.

### Changed

- **`matter_device_type` is refined from the CAN description record during a
  resolve** (#110). The object catalogue's `type` column mirror lags the CAN
  record - an output tagged 256 on the CAN record can carry an empty `type`
  column - so `resolve_locations()` reads the record directly and updates the
  field. A record without a tag leaves the column's value standing; the CAN
  record only ever adds information, never clears it.
- **`_fetch` raises `RuntimeError` naming the tier for a non-served endpoint**,
  rather than the `KeyError` a missing dict key produced.

## 0.29.0

The review release. A clean-slate review of the whole codebase produced nine
verified findings and an API-surface map; this release closes the findings,
folds three diagnostics fragments into one method, and cuts the API surface
nothing uses, ahead of the freeze discussion in #86.

### Added

- **`diagnostics_snapshot()`** (#84) - one credential-free dict for bug reports
  and a consumer diagnostics platform: account tier, availability, auth-failure
  reason, server info, connection counters, SUBACK rejections, override-mac
  collisions, and each endpoint's verbatim last reply.
- **Override-mac collision detection.** The raw routing tables are keyed by mac,
  so two modules sharing an override mac cannot have their raw edges and
  diagnostics attributed reliably. The store now warns once per change of the
  colliding set and surfaces it as `mac_collisions`.

### Fixed

- **The freshness rule no longer compares clocks across domains.** An undated
  live push stamps the local clock while snapshot seeds carry the M-SERV's `on`
  clock; comparing the two let RTC skew replace a fresh live value with a stale
  snapshot seed, or let a buffered push lose to an older `stan_json` seed. The
  snapshot request is now the ordering boundary: a live value received after the
  latest request outranks every seed, one received before it loses to the seed
  that request produced, and only server stamps are compared numerically.
  `refresh()` resets the boundary, which keeps the reconnect resync working.
- **`subscribe(of=())` raises `ValueError`** instead of registering a listener
  no event can ever match.
- **`rgbw` rejects values below `INT32_MIN`.** The signed wraparound ran before
  the range check, so values with no 32-bit encoding decoded to a color.
- **Plain-text per-object state payloads are stripped**, matching the raw
  channel form, so a trailing newline cannot flip `is_on`.
- **`reconnect_interval` must be positive.** Zero hot-spun the reconnect loop
  against a down broker.
- **`fetch_scenes()` returns a fresh list per caller.** Concurrent callers
  shared one mutable list.
- **Clearing `raw_proven` dispatches `ObjectUpdated`** with the final state; the
  flip back to per-object updates was silent.
- **A fetch over a store-gated endpoint fails loudly.** Its reply channel used
  to resolve waiters with a bare `True`; `_fetch` now rejects the name, and
  store-gated replies only latch discovery.

### Removed

- **`client.stats`, `client.last_payloads`, `client.auth_failure`, and the
  `ConnectionStats` export** - all folded into `diagnostics_snapshot()`. The
  auth reason still arrives through the `AuthFailed` event.
- **`AmpioObject.is_sensor` / `is_input` / `is_output` / `is_thermostat`** -
  both consumers narrow with `isinstance(obj.kind, XKind)`; the properties were
  a second spelling of the same fact.
- **The three-class `subscribe` overload.** Beyond two classes, type the
  listener as `Callable[[ClientEvent], None]`; the two-class arity forms stay
  because mypy still joins tuple members up to the TypeVar bound.

### Changed

- **Docstrings and comments trimmed to contracts and wire facts** across the
  source; the correctness arguments and history narration are gone.
- **The router accepts only the wire's `b/4F` frame-type spelling.** MQTT topic
  filters are case-sensitive, so the `b/4F` subscription can never deliver a
  lowercase variant.

## 0.28.0

The mode write, typed. Exercising `setHeatingMode` live overturned the
documented one-way constraint: all four claimed letters write and echo, so a
climate entity can offer full mode control and the wrapper for it is now
wire-proven end to end.

### Added

- **`set_heating_mode()` and the `HEATING_MODES` vocabulary** - a typed wrapper
  for `setHeatingMode`, validating the letter against the live-proven `A,S,M,H`
  set (`ValueError` on anything else; `command()` stays the escape hatch for
  experimenting). The echo carries the letter back through
  `ThermostatState.mode`. Live-verified with a confirmed `S -> M -> S` round
  trip on a real regulator.

### Changed

- **The mode vocabulary docs no longer grade the letters.** A live round trip
  drove every claimed letter through `setHeatingMode` (`S -> A -> H -> M -> S`),
  each echoed in the state push; the earlier observation that `S` was silently
  ignored does not reproduce on the baseline server. `docs/protocol.md` and the
  `ThermostatState` docstring now state the proven, symmetric vocabulary.

## 0.27.0

The climate readback. A regulator pushes its full picture - measured and target
temperature, mode, cooling - and the library kept only the running flag, leaving
a climate consumer to parse the push itself. The readback is now a typed value
object on the object model.

### Added

- **`AmpioObject.thermostat`: the reg climate readback** (#73). A frozen
  `ThermostatState` with `measured_temperature`, `target_temperature`, `mode`,
  and `cooling`, parsed from the rich state shape only `reg` objects push (every
  field a string on the wire). Populated from both the live push and the
  `stan_json` seed; a later report without the shape keeps the last readback,
  exactly as `tilt_position` does, and a dated snapshot that moves only the
  readback still dispatches `ObjectUpdated` - a climate consumer must see the
  temperature tick. The mode letter passes through verbatim: of the spec's
  `A,S,M,H`, `S` and `M` are live-proven by an observed transition, `A` was
  observed in a live snapshot, and `H` remains spec-only. Live-verified on a
  real regulator: discovery seeds the readback on the restricted tier, and a
  confirmed `set_temperature` echo carries the new target through it.

## 0.26.1

A one-paragraph release: the delivery-context guarantee consumers were already
relying on is now written down and pinned. No behavior changed.

### Added

- **The `subscribe()` docstring states the delivery-context guarantee** (#81).
  Listeners are invoked synchronously on the asyncio event loop that ran
  `start()`, never from another thread - the library owns no threads. Home
  Assistant's callback model depends on exactly this, and the docstring is where
  a core reviewer looks for it. A transport-driven test pins the contract: a
  scripted broker message and the connect-time availability event both reach a
  listener on the start loop's main thread.

## 0.26.0

One filter for the fan-out question. A consumer with one listener per object -
the Home Assistant integration's exact shape - paid a full listener walk on
every object update, because `subscribe` narrowed by event class alone.
`object_id` moves that narrowing into the client, where it costs one dict lookup
instead.

### Added

- **`subscribe(..., object_id=)` for O(1) per-object dispatch** (#99).
  ID-filtered listeners live in per-object buckets keyed by `event.object.id`;
  an object-bearing event walks the class-filtered registry and then only its
  own id's bucket. Verified against a live broker: 5000 per-object listeners
  cost 0.43 ms of callback walk per update through class filters and 0.001 ms
  through `object_id`, flat as the count grows. The filter applies only to the
  classes that carry `.object` (`ObjectUpdated`, `ObjectRemoved`, alone or as a
  tuple); any other `of` - or none - raises `ValueError` at registration time,
  and the overloads reject it statically the same way. Unsubscribe keeps its
  contract on the new path: it removes exactly its own registration, stays
  idempotent, and the last removal for an id drops the bucket, so entity churn
  cannot grow the index. Each listener still sees its events in production
  order.

## 0.25.0

One column for the light question. The object catalogue's `type` column carries
the Matter device type ID that the Designer "Description in device" tag assigns
to an output. It is the one wire signal that separates a relay driving a light
from one driving a plug or a pump. The library parses it and hands it to
consumers unchanged.

### Added

- **`AmpioObject.matter_device_type`** (#97). Both object catalogues
  (`config/devicesDetails` and the app-sync `data/devices`) carry a `type`
  column with the Matter device type ID as a decimal string (`"256"` = 0x0100
  On/Off Light). Designer mirrors it from the module-resident description record
  when the installer tags an output. The column parses into
  `ObjectMetadata.matter_device_type` and rides the catalogue merge onto
  `AmpioObject`. Untagged rows (empty or null) read `None`. Classification is
  unchanged: `kind` still derives from `typ_komponentu` alone, and a consumer
  maps the tag to a platform itself. The vocabulary and the storage path are
  documented in `docs/identity.md`.

## 0.24.0

A consumer-driven batch raised by the Home Assistant integration work and landed
one issue at a time, each verified at runtime against a broker before merge.
Commands gain an opt-in confirmation that awaits the state echo, objects resolve
to their mac-validated module row through one library-owned rule, the derived
model fields can no longer disagree with their inputs, and the tuple `subscribe`
overload types precisely under both strict mypy and Pyright.

### Added

- **Opt-in command confirmation awaiting the state echo** (#67). The `/api`
  surface has no reply topic, so the only observable confirmation is the
  object's next state push. `command()` and every typed object command
  (`turn_on`, `set_value`, `set_color`, the cover and thermostat methods) take
  `confirm=<seconds>`: the waiter arms before the publish, the call returns the
  echoing `ObjectUpdated` snapshot, and expiry raises the retryable
  `AmpioTimeoutError`. A timeout is how every silent drop surfaces - an ignored
  verb, an out-of-grant object on the standard tier, or a command whose effect
  changed nothing - so a consumer can report real success and failure instead of
  assuming state. The default stays fire-and-forget. On the admin tier the raw
  edge satisfies the wait for bridged inputs, whose per-object echo the store
  drops.
- **`module_for(obj)`: the mac-validated object-to-module resolver** (#93).
  Joins `device_id` to the module list and returns the row only when its
  effective bus mac agrees with the object's leaf-derived `module_mac`, so the
  volatile DB join can never pair an object with a replaced module's stale row -
  the identity rule every consumer previously re-encoded by hand. The join keys
  the lookup rather than the mac because override macs may collide across rows.
  None on the restricted tier, which never receives the module catalogue.

### Changed

- **The tuple `of=` overload of `subscribe()` is generic** (#92).
  `subscribe(handler, of=(A, B))` types the listener as
  `Callable[[A | B], None]`, so a precisely typed handler registers once instead
  of once per event class - and the dispatch loop scans one registration where
  it scanned several. Two- and three-class tuples get the precise union under
  both strict mypy and Pyright (whose generic solvers each need their own
  overload spelling); longer tuples keep the `ClientEvent`-wide listener type.
- **`AmpioObject.kind` and `AmpioModule.model` are derived fields** (#94). Both
  are computed from their inputs (`typ_komponentu` + `interpretacja`, `type`) on
  every construction, `dataclasses.replace` included, and can no longer be
  passed - so a consumer-seeded fixture cannot hold a `kind` that disagrees with
  its metadata, a state the real store never produces, and the derivation rules
  live in the model alone. Breaking for code that passed either field: drop the
  argument, the value is now always right. `kind` is also non-optional now - an
  object with unknown or absent metadata reads as the generic value-only sensor,
  which is what the store already published for such rows.

## 0.23.0

A second review round executed task by task like 0.22, with every
runtime-verifiable defect reproduced against a broker before its fix and the
contract re-verified after. Five lifecycle and state bugs are fixed, message
routing is tier-scoped, and more mechanisms that guarded cases the wire never
produces are gone under the beta posture.

### Fixed

- **`test_connection` no longer returns an identity-less info reply.** A reply
  without the server mac is unparseable like any other corrupt shape and raises
  the retryable `AmpioTimeoutError`, so a returned `AmpioServerInfo` always
  carries the populated `key` a config flow needs for its unique id.
  `AmpioServerInfo.mac` is now a required int and `key` is always a string. An
  identity-less reply arriving before the identified one can also no longer
  pre-seat the version and suppress the below-baseline warning.
- **The unsubscribe returned by `subscribe()` is idempotent.** A second call
  used to raise `ValueError`, and with the same listener registered twice the
  repeat call removed the other registration. Removal is now by registration
  identity, so each unsubscribe drops exactly its own.
- **`start()`/`stop()` interleavings are safe.** Overlapping `start()` calls
  serialize instead of tearing down each other's session - the first caller's
  connect-timeout cleanup could kill the session the second had just opened and
  return success on a dead connection - and `stop()` during an in-flight
  `start()` aborts the connect promptly (the aborted `start()` raises
  `AmpioConnectionError`) instead of letting it wait out its full timeout.
- **A live push for an id no catalogue established creates nothing.** It used to
  create a generic-sensor object that the next catalogue reply evicted:
  `ObjectUpdated` then `ObjectRemoved` churn for an object no catalogue ever
  listed, recreated on the next push. The push now waits in a per-id buffer and
  surfaces with the catalogue row, replayed under the same dated-supersedes rule
  the snapshot uses, and a complete reply prunes buffered pushes for ids it does
  not list.
- **`ConnectionStats.started_at` and `reconnect_count` cover the current run.**
  A deliberate stop/start restarts them, so a diagnostics blob no longer reads a
  consumer-initiated restart as a flapping connection; `last_error` and
  `last_message_at` keep rolling across runs.

### Changed

- **Message routing is tier-scoped and owned by the dispatcher.** The router
  covers exactly the endpoints the account tier is served - the same set that
  shapes the subscriptions, reply channels, and initial-discovery list - so a
  reply topic outside the tier's set is unroutable and the store consumes typed
  messages with no tier knowledge of its own.
- **Pure request/response replies are parsed exactly once.** The dispatcher runs
  the endpoint's own parser and fetch futures resolve with the parsed value;
  `Endpoint.parses` set to None marks a handler-gated endpoint, and a store
  handler table that disagrees with the endpoint table fails at construction
  instead of surfacing as a silent discovery hang.
- **An empty catalogue reply evicts like any other.** It is a complete reply
  listing nothing - a full grant revocation empties the app-sync view - and the
  refusal guard protected a store the wire could never empty.
- **`zeroconf` moved to the optional `discovery` extra.** `import ampio_mqtt`
  works without it; touching `discover` / `DiscoveryResult` without the extra
  raises an `ImportError` naming `ampio-mqtt[discovery]`. Home Assistant
  provides `zeroconf` itself, so the integration needs no extra.
- **One home per contract in the prose.** Wire mechanics live under `docs/`, API
  contracts on the docstrings, each pointing at the other; the classification
  truth tables are pointers to the code tables, and the cross-class
  event-ordering guarantee lives on the `ampio_mqtt.events` module docstring.

### Removed

- The remaining guards for never-observed wire shapes: the empty-reply eviction
  refusals (see Changed), the connection teardown's admittedly unreachable
  exception arm, and the type check on the vendored `_devtypes.json` that ships
  inside the wheel.

## 0.22.0

A whole-codebase review executed task by task, with every claim and its fix
verified at runtime against the live baseline install. Three correctness bugs
are fixed, the mechanisms that guarded cases the wire never produces are gone,
and the public API was reshaped on merit alone under the beta posture.

### Fixed

- **A corrupt info reply can no longer take the server identity away.**
  `parse_server_info` returns None for a payload without the `Results` shape,
  the store refuses to let a parse failure or an identity-less reply replace a
  held identity, and the spurious below-baseline warning that fired off the
  wiped version is gone. A True `wait_for_initial_discovery()` keeps implying a
  populated `server_info.key` on every later read. `test_connection` maps an
  unparseable reply to the same retryable `AmpioTimeoutError` as silence, and
  the info string fields are coerced so a numeric wire value cannot crash the
  baseline comparison.
- **The states snapshot no longer creates phantom objects.** Only the catalogues
  decide which objects exist; a snapshot row for an id no catalogue established
  used to plant an invisible placeholder that the next catalogue reply evicted,
  dispatching `ObjectRemoved` for an object no consumer was ever told about.
  Snapshot values now wait in a per-id buffer (the shape `params_devices`
  already used), so reply order still never decides whether an object starts
  with its state, and snapshot-before-catalogue discovery dispatches one
  `ObjectUpdated` carrying metadata and value together instead of first
  announcing a nameless placeholder.
- **`fetch_scenes` stays inside its error contract for malformed rows.** A scene
  row with a non-list `Infos` used to escape as a bare `TypeError`; malformed
  row fields now degrade (empty `object_ids`, an empty name for a non-string
  `sceneName`) because the scene itself is real and runnable.

### Changed

- **`AmpioClient(host, username, password=None, *, port=1883, ...)`.**
  `username` is required and positional - the old signature typed it optional
  and rejected its absence only at runtime - and `port` is keyword-only.
  `test_connection(host, username, password, *, port=1883, ...)` follows the
  same shape.
- **`discover()` returns `DiscoveryResult | None`** with a non-optional
  `address`. The result was provably always empty-or-single and the address
  never None, so the list shape and the Optional field only forced an unpacking
  dance on every consumer.
- **`mserv_id` is now `mserv`**, returning the M-SERV's own `AmpioModule` row,
  or None on ambiguity and on the restricted tier. The only known use of the id
  was reading the row for the hub device name. (#89)
- **`AmpioServerInfo.access_tier` returns `AccessTier | None`.** None replaces
  the removed `UNKNOWN` member for a reply carrying no `userId`, which no
  baseline server produces.

### Added

- **`AmpioObject.is_server_owned`** - True when `leafId` embeds the M-SERV's
  override mac, so server-owned objects anchor to the hub device identically on
  both account tiers and the mac rule lives in the library instead of in every
  consumer. `docs/identity.md` carries the device-grouping guidance. (#89)

### Removed

- **The colliding-mac subsystem.** The live baseline install reports zero
  duplicate macs across all modules and no consumer read the surface; the
  machinery guarded a case the wire does not produce.
- **`Capability`, `AmpioModule.capabilities`, and `module_capabilities`.** The
  consumer branches on none of it; `module_model` and the internal hub detection
  behind `mserv` stay, and a flag returns when a consumer concretely needs it.

### Internal

- Each pure request/response endpoint's fetch gate is its own reply parser, the
  endpoint table and the parsers live in one protocol module (`AccessTier` moved
  to `ampio_mqtt.models`; the package-root import is unchanged), and the reply
  channels are tier-scoped. Verified behavior-preserving by the unit suite, the
  runtime contract scripts, and a live two-tier comparison.
- The test suite gained transport realism (the fake broker's message stream
  behaves like aiomqtt's), mutation-proofed expectations, and boundary and
  immutability coverage for the contracts the integration leans on.

## 0.21.0

The M-SERV ignores the whole `turnOn` / `turnOff` / `switch` verb family for
`rgbw` objects - no effect, no reply, from either state (live-verified on the
baseline install; every other output type answers all three). The library now
encodes that fact instead of overpromising it away.

### Added

- **`AmpioServerInfo.key`** - the canonical scoping string for per-server
  registries (the decimal form of `mac`, matching what consumers already derived
  by hand), and a hardened contract behind it: an info reply without a server
  mac no longer completes initial discovery, so a True `start()` /
  `wait_for_initial_discovery()` now guarantees `server_info` is populated with
  a non-None `mac` and `key`. No baseline server answers without an identity;
  one that does leaves discovery incomplete with a warning naming why. (#78)
- **The kind-key vocabulary is exported** - `SENSOR_KIND_KEYS`,
  `INPUT_KIND_KEYS`, `OUTPUT_KIND_KEYS`, `THERMOSTAT_KIND_KEYS`, derived from
  the classification tables at import time, plus `OPEN_SENSOR_KEY_PREFIXES` for
  the two `interpretacja`-embedding families that cannot be enumerated. A
  consumer CI-asserts every key is mapped or deliberately excluded, so a library
  upgrade that adds a kind fails a test instead of silently dropping entities.
  (#83)
- **`AmpioObject.rgbw` and `AmpioObject.position`** - typed state accessors, so
  consumers never parse `value` or do bit math. `rgbw` decodes the packed color
  word (`R | G<<8 | B<<16 | W<<24`, live-verified against the module's raw
  channel echo; the signed 32-bit form the Matter bridge emits decodes
  identically) and `position` reads the cover travel percent, the counterpart of
  `tilt_position`. Both are gated on the object's kind - a dimmer's level never
  masquerades as a color, a relay's state never as a position. (#82)
- **`AmpioObject.module_mac`** - the owning module's replacement-stable bus mac,
  parsed from the `leafId` second segment. Identical on both discovery surfaces,
  so a restricted account - which never receives the module catalogue - can
  still group entities by physical module, and a later switch to an
  administrator account only adds metadata. Live-verified: every parseable
  object in the reference catalogue matches `AmpioModule.mac`, including the
  M-SERV, whose override diverges from its factory id. Parsed strictly - any
  unexpected shape reads as None, like the empty `leafId` of system objects.
  (#77)

### Changed

- **Bridged inputs are raw-owned, and the clock domains are gone.** The raw
  `f`/`i` tree turned out to be retained: the broker holds every channel's last
  value and replays the complete input state on each subscribe, making the raw
  path self-resyncing across reconnects. A raw-proven object now ignores its
  per-object echo entirely and is skipped by the bulk snapshot; on a first
  connect the snapshot seeds initial values and raw ownership begins with the
  first raw message. With the echo-anchoring gone,
  `AmpioObject.updated_at_clock` is removed: every dated report on the baseline
  wire carries the M-SERV's own clock, so `updated_at` is simply the report's
  `on` timestamp, or the receive time for the undated raw tree.
- **`classify`, `module_model`, and `module_capabilities` left the top-level
  API.** All three are pre-digested by the models - `obj.kind`, `module.model`,
  `module.capabilities` - and the kind-key vocabulary exports cover the
  exhaustiveness-testing case; they stay importable from their submodules.
- **The account tier is the authenticated username.** The broker verifies the
  login at CONNACK and the app cannot create another `admin`, so
  `username == "admin"` decides the tier at construction:
  `AmpioClient.access_tier` is a constant, `UNKNOWN` leaves the client (it
  survives only on `AmpioServerInfo.access_tier`, the wire's own confirmation
  for config flows), the subscription set and discovery requests are tier-shaped
  from the first connect (four requests either way, no request-everything
  round), the discovery wait is one gather, and the store's eviction rule reads
  the username instead of the info reply. A standard client never subscribes to
  the raw tree, so every SUBACK rejection is a genuine fault again and warns -
  no rejection reaches a correctly configured install's log on either tier.
- **A message-processing bug costs one message, not the connection.** The client
  guards each inbound message: a payload whose processing raises is dropped with
  a logged traceback (once per topic; repeats at debug) while the connection
  stays up. Previously any such exception took the terminal `ConnectionDied`
  path, so a retained poison payload would kill the client seconds after every
  restart. Bugs in the connection loop itself remain terminal.
- **The read surface is immutable.** `AmpioObject`, `AmpioModule`, `AmpioScene`,
  and `AmpioServerInfo` are frozen dataclasses, and `client.objects` /
  `client.modules` return read-only views (typed `Mapping`). Consumer code can
  no longer corrupt the store through the documented read API - a deleted entry
  used to dangle the raw-channel index and kill the connection on the next raw
  edge - and events carry the same immutable instances, so the snapshot
  guarantee from 0.20.0 holds by construction instead of by per-event copying.
- **`OutputKind.switchable`** (default `True`, `False` for `rgbw`) says whether
  an object answers the switch-verb family, so a consumer picks its wiring from
  the kind instead of discovering a silent no-op.
- **`turn_on()` and `toggle()` raise `ValueError`** for a known non-switchable
  output rather than publishing a command the M-SERV silently drops. Turning a
  color light on means choosing a color, which is the consumer's call via
  `set_color()`.

### Fixed

- **A fetch's `timeout` bounds the whole call.** `fetch_rooms` / `fetch_scenes`
  published their requests before starting the timeout window, and each publish
  awaits its PUBACK under the connection's own 5 s deadline - so a broker slow
  to acknowledge could stretch a `timeout=5.0` rooms fetch to ~15 s. The
  publishes now sit inside the window, making the documented contract true.
- **`username` is required.** `AmpioClient` and `test_connection` raise
  `ValueError` without one instead of silently subscribing to the degenerate
  `ampio/fromDB//...` namespace no M-SERV serves, where the failure surfaced
  minutes later as discovery that never completes. Also: a server timestamp of
  `0` now lands in the server clock domain instead of being restamped with the
  local clock (`on` is epoch milliseconds; zero is a value, not absence).
- **A name cleared server-side now clears in the store.** The metadata merge
  kept an object's old name when a catalogue row arrived without one, so a
  Designer rename-to-empty stuck forever. Live evidence showed the guard
  protected nothing: empty names are a normal wire state (unnamed objects), and
  the two discovery surfaces never disagree on names. `name` now mirrors the
  catalogue unconditionally, like every other metadata field.
- **`turn_off()` works on rgbw objects.** A known color output that does not
  answer `turnOff` is turned off with `setColors 0/0/0/0` - off is unambiguous,
  so the library routes it. An object whose metadata has not arrived yet still
  gets the plain verb.

## 0.20.0

A cleanup release from a third clean-slate review, with every behavioural claim
reproduced at runtime against a local broker harness before the fix and
re-verified after it. The correctness fixes stop a repeated `start()` from
leaking a second connection loop, freeze dispatched events into snapshots, and
make the module list dispatch news the way the object catalogue always has.
Contracts tighten: `module_capabilities()` always returns a set, `refresh()` is
tier-aware in both directions, and the router refuses state topics outside the
account's namespace. Internally the store threads its `Applied` result through
handlers instead of mutating instance state, the below-baseline warning has one
home, and the design stories that had grown three or four tellings each were
consolidated to one home with pointers.

### Changed

- **Events are snapshots.** `ObjectUpdated` and `ModuleUpdated` carry the state
  as the change was applied instead of a live reference into the store, so a
  listener that defers processing still sees what the event announced. Read
  current state from `AmpioClient.objects` / `modules` when that is what you
  want; identity comparisons between an event's payload and the store no longer
  hold.
- **`ModuleUpdated` reports catalogue news.** A module the list adds or changes
  (a rename, a version bump) now dispatches the event, symmetric with the object
  catalogue; previously only the diagnostics broadcast did. It still never fires
  on a standard account, since both sources are administrator-only.
- **`module_capabilities()` always returns a `frozenset`.** An unknown type code
  reads as empty instead of `None`; `module_model()` returning `None` is the
  unknown-type signal. `AmpioModule.capabilities` could never carry the old
  distinction anyway - the one call site flattened it.
- **`refresh()` skips the other tier's catalogue pair.** Once the tier is known,
  an administrator account stops re-requesting the app-sync `data` pair on every
  reconnect (it only repeats what the `config` catalogue carries), exactly as a
  restricted account already skipped the `config` pair. First discovery, before
  the tier is known, still requests everything.
- The router drops per-object state topics outside the connecting account's
  namespace. The subscriptions already scoped delivery, but the topic shape is
  the router's to own, not the subscription list's.
- The ruff gate extends from the default rule set to import order, pyupgrade,
  bugbear, simplifications, ruff's own checks, and the asyncio rules, with
  `ASYNC109` excluded because timeout parameters are this library's deliberate
  public API shape.

### Fixed

- A `start()` on a running client closes the previous session before opening the
  new one. The second call used to leak a parallel connection loop that fought
  the first over the shared MQTT client id - reproduced against a real broker as
  tens of availability flaps per minute - and `stop()` reaped only one of them.

## 0.19.0

A restructuring release from a second clean-sheet review. Event delivery, topic
classification, endpoint reply correlation, and per-object bookkeeping each get
one home: a typed event stream with a terminal crash signal, a protocol-layer
router, a reply channel per endpoint row, and facts carried on the object
itself. Every publish is acknowledged by the broker at QoS 1 and every failure
surfaces as the library's own error types. The cover and regulator surfaces grew
`stop_cover()`, `set_temperature()`, and the `reg`/`bit8` classifications, each
confirmed on a live install before shipping. The test suite runs through an
injectable transport seam with a shared kit, marginal API was removed, and the
docs now treat verified-on-the-baseline as the default, with open claims
carrying their tracking issue.

### Added

- `reg` and `bit8` classify (#61): `reg` as the new `ThermostatKind` (with
  `AmpioObject.is_thermostat`) - a thermostat is genuinely none of the
  sensor/input/output kinds - and `bit8` as a numeric measurement like its
  `bit32` sibling. `set_temperature()` drives the regulator's setpoint, guarding
  the bool and non-finite traps; the mode verb stays unwrapped deliberately,
  since `setHeatingMode` is one-way over MQTT (`M` works, `S` back is silently
  ignored) and a one-way toggle is a broken control. Surfacing the regulator's
  rich state (measureTemp/setTemperature/mode/cooling) is #73.
- `stop_cover()`: halts a cover wherever it is, on either axis (#62). Confirmed
  on a tilt-capable blind: mid-travel the position freezes at the halt point and
  the commanded target is never reached, a slat rotation is caught mid-turn the
  same way, a stop during the pre-travel slat phase also cancels the pending
  move, and a stop on a stationary cover is a silent no-op. This is what lets a
  consumer offer Home Assistant's cover stop button.
- A transport seam: `AmpioClient` and `test_connection` accept a keyword-only
  `mqtt_client_factory` (a zero-argument callable returning the MQTT session
  object for one connect attempt), defaulting to the real aiomqtt client exactly
  as before. The suite now injects an instance-based fake broker through it
  instead of patching aiomqtt and poking `client._connection._client` - the old
  pattern manufactured a session state production code cannot produce (never
  opened, unavailable, yet publishing successfully) and forced the broker fake
  into class-level state with an autouse reset. The private `_feed_message` test
  hook is gone from the client, and a shared `tests/conftest.py` replaces eight
  per-file fake classes and seven copies of the shared constants.

### Removed

- `fetch_locations()`, its parser, its endpoint row (one less subscription per
  connect), and its tests. The method returned only the id-to-name table behind
  Designer's "Lokalizacja" dropdown while the per-output pointer that would make
  it resolvable is not reachable over MQTT; it returns with the #25 RPC route
  once that pointer is.
- The `sensors` property (asymmetric - no inputs/outputs twins ever existed -
  and consumers filter on `kind`) and the generic `request()` escape hatch
  (undocumented, `KeyError` on unknown names, and covered better by `refresh()`,
  the `fetch_*` methods, and the probe tool).
- Dead branches: the unreachable `or []` in `fetch_scenes` is now an assert
  naming the parsed-gate invariant, and the payload decoder's `str`/`None`
  handling is gone - aiomqtt 2.5 (the pyproject floor) guarantees `bytes`.

### Changed

- `refresh()` skips the admin-only `config` requests once the info reply has
  identified a RESTRICTED account - the M-SERV never answers them for that tier
  and the login's admin bit cannot change mid-session. An UNKNOWN tier still
  requests everything, which is what makes first discovery work.
- The package version is single-sourced: hatchling reads it from `__version__`,
  so a release bumps one line.
- The duplicated below-baseline warning (validation path and store info handler)
  collapsed into one `_protocol` helper; both call sites keep their behavior and
  their tests.
- The test suite was deduplicated and strengthened (net -213 lines, 439 to 443
  tests): sixteen tests proving behaviors twice across layers were deleted
  against verified twins or moved to the store level, the pure model tests moved
  to their own module, and nine behaviors previously untested gained coverage -
  the below-baseline warning on the validation path, `auth_failure` clearing on
  a fresh `start()`, the UNKNOWN-tier discovery fallback, concurrent
  same-endpoint fetches sharing one reply, backoff growth/cap/jitter bounds, the
  exact initial-request set at QoS 1, the last uncovered parser branches
  (`_protocol` now at 100%), and the client-level `colliding_macs` read. Three
  tests asserting a weaker exception type than the source raises were tightened,
  and the M-SERV-resolution test was renamed to match the capability-based rule
  it actually exercises.
- One typed event stream replaces the seven `add_*_listener` registrations.
  `subscribe(listener, of=...)` delivers frozen event dataclasses -
  `ObjectUpdated`, `ObjectRemoved`, `ModuleUpdated`, `ModuleRemoved`,
  `BusEvent`, `AvailabilityChanged`, `AuthFailed`, `ConnectionDied` - in the
  order they were produced, with `of` narrowing to one class (typing the
  callback parameter precisely) or a tuple. The tier-gating knowledge from the
  old registration docstrings now lives on the event classes in
  `ampio_mqtt.events`; ordering across kinds is a real guarantee (availability
  drops precede the terminal events, removals follow the updates of the reply
  that caused them); a raising listener is still logged and isolated.
  `AmpioEvent` is absorbed into `BusEvent` - the event class is the model.
- The per-object clock domain and raw-proven flag moved from store-side dicts
  onto `AmpioObject` itself as documented public fields (`updated_at_clock`,
  `raw_proven`), making `updated_at` self-describing and eviction structurally
  leak-free: the old shape required every removal site to pop three side
  structures in lockstep, and one forgotten line silently froze a re-added
  object's state updates (demonstrated at the store level before the change).
  `AmpioState` is deleted - a three-field wrapper with a single construction
  site and 27 reach-throughs, forwarded twice on the way to the consumer - and
  the store owns `objects`/`modules`/`server_info` directly.
- Topic classification has one home: a protocol-layer `Router` turns each
  inbound message into a typed message (`EndpointReply`, `StateUpdate`,
  `RawChannelEdge`, `DiagnosticsReport`, `BusEvent`) exactly once, and the store
  pattern-matches on the result instead of substring-filtering topics and
  re-validating them in every parser. The dispatcher's loose pre-filters and the
  parsers' duplicate shape guards - several of which a coverage run proved
  unreachable behind the pre-filter - are gone, `parse_state_message` /
  `parse_raw_channel_topic` / `parse_diagnostics_mac` / `parse_event` dissolve
  into the router, and the store finally matches its own "pure state" docstring.
  Behavior verified byte-identical against the scripted broker and live against
  the M-SERV on all four push surfaces.
- Endpoint reply correlation is consolidated into one per-endpoint channel
  (discovery latch, verbatim last payload, fetch waiters together), so adding an
  endpoint is one row in the endpoint table and no new client plumbing. Behavior
  is unchanged - verified byte-identical against a scripted broker across
  discovery latching, concurrent fetches, malformed-reply timeouts, stale-waiter
  cleanup, and reconnect. One visible nuance: `last_payloads` now returns a
  fresh snapshot dict per access rather than a live internal dict.
- A crash in the connection loop is now reported instead of silent. An exception
  the loop does not recognize as transport or credential failure is terminal
  (nothing retries): after a successful `start()` it dispatches `ConnectionDied`
  with the availability drop preceding it and the reason in `stats.last_error`;
  during `start()` it makes `start()` raise `AmpioConnectionError` promptly.
  Previously the runner task died holding its exception, `stats.last_error`
  stayed empty, and the dead loop was indistinguishable from an outage under
  retry (verified against a live broker: an injected store bug froze the client
  forever while the broker stayed healthy).

- Every publish now goes out at QoS 1, so an awaited publish completes on the
  broker's PUBACK: a returned `command()` (or scene/event publish, or discovery
  request) means the broker accepted it, where QoS 0 meant only that the payload
  left the socket (#68). This hardens the client-to-broker hop; it is not
  device-level confirmation - the M-SERV still applies commands asynchronously,
  and #67 tracks the opt-in state-echo API for that. Discovery requests are
  included deliberately: they share the one publish path, their replies already
  surface loss through timeouts, and the broker ack costs one packet.
- `start()` now returns the discovery outcome it always awaited: True when the
  initial discovery cycle completed within `discovery_timeout`, False when the
  timeout elapsed first. The result was previously discarded, so a
  `start()`-only caller could not tell whether `objects`/`server_info` were
  populated without a second call to `wait_for_initial_discovery()`. A False
  still leaves the connection up with discovery continuing opportunistically.

### Fixed

- The typed command helpers now reject `bool` arguments with a `ValueError`.
  `bool` is an int subclass, so `set_value(oid, True)` previously passed
  validation and published the literal `setValue/True` - a malformed command the
  M-SERV silently drops (live-verified), leaving no error, no effect, and
  nothing in any log. A caller passing `True` wants `turn_on()` or an explicit
  level, and now hears so at call time.
- A scene row without the `active` column now parses as enabled, matching
  `AmpioScene`'s declared default; it previously parsed as disabled, so a server
  that ever dropped the column would have silently deactivated the whole
  catalogue. The baseline server always sends the column (live-verified), so
  this covers shape drift only.
- Publish-path failures no longer leak `aiomqtt.MqttError` through the public
  API. `command()`, the typed command helpers, `send_event()`, the scene
  commands, and the `fetch_*` request publishes now raise `AmpioConnectionError`
  on a transport failure (the aiomqtt original preserved as `__cause__`) and
  `AmpioTimeoutError` when the broker accepts the session but the PUBACK does
  not arrive within 5 s - so an `except AmpioError` handler finally covers every
  failure a call can produce, and consumers never import aiomqtt. The PUBACK
  deadline is owned by the library because aiomqtt reports its own timeout as a
  bare `MqttError` distinguishable only by message text; a local deadline keeps
  the retryable-vs-transport classification structural. The connection loop
  treats the wrapped form like any transport drop, so a publish failure inside
  the on-connect refresh recycles the session instead of killing the reconnect
  loop.

## 0.18.0

A debt-payoff release from a clean-sheet review of the whole library, with every
fix reproduced and re-verified at runtime - locally against a scripted broker
and, where it mattered, against a live M-SERV. The correctness fixes close a
concurrent-fetch race, a clock-skew path that let stale snapshots overwrite
fresh input edges, and the store never forgetting deleted objects. The broker
conversation gets structured: auth failures classify by reason code,
subscriptions go out as one QoS 1 SUBSCRIBE whose SUBACK verdicts are read
(#65), and both dependency floors now reflect reality. Internal layout is
reshuffled so each concern has one home.

### Added

- `AmpioClient.add_object_removal_listener()` and
  `add_module_removal_listener()`: callbacks fired once per object/module the
  authoritative catalogue stopped listing, with the removed item's final state,
  after the store has dropped it. The signal for a consumer to remove the entity
  or device it built.

### Changed

- Every subscription now asks for QoS 1, both in the connection loop and in the
  config-flow probe. The M-SERV publishes everything at QoS 1 (verified against
  a live install: live pushes and retained replies alike), but the previous QoS
  0 subscriptions let the broker downgrade its delivery leg to at-most-once, and
  per-object state topics are not retained, so a state push lost in transit
  stayed lost until the next change. At QoS 1 the broker redelivers
  unacknowledged messages, keeping the at-least-once guarantee the server
  already provides (#65). Sessions stay clean, so this protects delivery only
  while the connection is up. Messages missed while disconnected are still
  recovered by the reconnect refresh.
- Auth-failure detection now reads the structured MQTT reason code
  (`MqttCodeError.rc`, 134 "bad user name or password" / 135 "not authorized")
  instead of substring-matching the error text, and walks the exception cause
  chain so a rejection that surfaces mid-iteration (a bare `MqttError` carrying
  the coded disconnect as `__cause__`) is classified too - a path the text
  markers could never see. Both misclassification directions close: a transport
  error whose text happened to contain a marker no longer kills the reconnect
  loop for good, and an auth rejection no longer depends on aiomqtt's message
  formatting. The aiomqtt floor rises from `>=2.0.0` to `>=2.5`: 2.2.0 is where
  aiomqtt adopted paho's VERSION2 callbacks (which normalize CONNACK rejections
  to the v5 codes on every wire protocol - older versions surface plain-int
  3.1.1 codes the check would miss), and 2.5.0 fixes `__aexit__` exception
  handling and the payload type contract.

- Internal layout: `const.py` split into `endpoints.py` (endpoint table, topics,
  command payloads, `AccessTier`, server baseline) and `classification.py` (the
  kind types, `TYPE_PROFILES`, `classify`); `rooms.py` folded into `_protocol`
  as `parse_rooms()`, joined by `parse_locations()`, so every payload parser
  lives in one module and the fetch helpers are publish-await-parse
  three-liners. The public package surface (`ampio_mqtt` top-level exports) is
  unchanged; imports of the removed module paths break, per the 0.x policy.

- All subscriptions go out in one SUBSCRIBE packet per (re)connect instead of
  fifteen sequential round trips, and the SUBACK verdicts are read instead of
  discarded: a filter the broker rejects logs a warning naming the topic and
  reason code and lands in the new `ConnectionStats.subscribe_failures` (topic
  to code, replaced on every connect), while the connection stays up - a
  standard account being denied the admin-only raw tree is expected and already
  degrades to the per-object path. Previously a rejected topic produced a
  "successful" connection that was silently deaf on it. Live-verified against
  the baseline server: a standard account receives reason code 128 for all four
  `ampio/from/...` filters (the Ampio broker rejects unauthorized filters in the
  SUBACK even over MQTT 3.1.1, where stock mosquitto grants silently), so
  `subscribe_failures` doubles as per-connect confirmation of the account's
  raw-tree access.

- `AmpioModule.last_seen` is now one clock: the local receive time of the last
  live message evidencing the module (a state push or raw edge for one of its
  objects, or its own diagnostics broadcast). It previously preferred the
  server's `on` date and fell back to the local clock, so on an M-SERV with a
  skewed RTC it could read hours off, and snapshot seeds could stamp it with
  dates for modules that had not actually spoken. Snapshot and catalogue seeds
  no longer touch it - they replay DB state that may be arbitrarily old, which
  says nothing about whether the module is alive - so it stays `None` until the
  first live message after `start()`.

### Fixed

- Objects and modules deleted in Designer (or revoked from a restricted
  account's grant) are now evicted when the next catalogue reply stops listing
  them, instead of surviving as zombies until process restart. Eviction
  authority follows completeness: the admin `config` catalogue and module list
  always evict (the M-SERV serves them to administrators only, so their arrival
  is the proof), while the app-sync `data/devices` catalogue evicts only on the
  restricted tier, where the grant bounds everything the store could hold. An
  empty reply against a populated store never evicts - it logs a warning
  instead, so a server hiccup can not tell a consumer to drop every entity it
  has. Evicted objects also release their raw-channel routing, params, and clock
  bookkeeping. Eviction lands on the next catalogue reply, whichever event
  triggers it: the refresh a reconnect issues, or an explicit `refresh()`
  (live-verified that a Designer module deletion can commit without restarting
  the M-SERV, where only a fresh catalogue request notices). How the baseline
  server deletes, observed live: a module deletion hard-removes the row from
  `devices` (evicted), but object deletions soft-delete on the `config`
  catalogue - the row stays with the `params` hidden bit set, flipping `visible`
  to False through the normal metadata merge - while hard-removing from the
  app-sync surfaces (so the restricted tier does evict). An admin-tier consumer
  therefore drops deleted objects via the `visible` filter, and eviction covers
  whatever hard-removes rows.
- A bulk-snapshot value can no longer regress a fresh raw-channel edge on an
  M-SERV whose clock disagrees with the local one. `updated_at` used to mix two
  clocks - the server's `on` date on snapshot and push paths, the local receive
  time on the undated raw path - and supersession compared them directly, so
  with the server clock ahead a reconnect snapshot carrying the pre-edge value
  could overwrite a fresh input edge (reproduced live: a 2-hour skew flipped a
  just-raised flag back off). The store now tracks which clock stamped each
  object and never compares across them: a server-dated report is rejected while
  an object is local-anchored, and the per-object echo that follows every raw
  edge by ~150 ms - dropped as a notification, as before - now donates its
  server `on` date to re-anchor the object, so post-outage resync keeps working
  through same-clock comparisons that cancel any RTC skew. A dated report now
  also beats an undated seeded value.
- The on-demand fetches (`fetch_rooms()`, `fetch_scenes()`, `fetch_locations()`)
  now correlate each caller with its reply through a per-call future instead of
  clearing shared latches and reading a shared payload dict back. Two defects
  close. Concurrent fetches no longer race: a second caller entering between a
  reply landing and the first caller's wakeup used to pop the first caller's
  payloads, handing it a silently empty result (reproduced live: two concurrent
  `fetch_rooms()` returned `{}` for one caller and the real map for the other).
  And a reply that does not parse no longer completes a fetch: the endpoints
  without a state-mutating handler previously latched on any payload, so a
  corrupt reply made `fetch_rooms()` return `{}` immediately; it now ends in the
  same retryable `AmpioTimeoutError` as no reply at all. `last_payloads` is
  append-only as a side effect - entries no longer vanish transiently while a
  fetch is in flight, and an unparseable reply is retained verbatim for
  diagnostics.
- Raised the `zeroconf` floor from `>=0.131` to `>=0.142`. The
  `AddressResolverIPv4` class that `discover()` is built on was added in
  python-zeroconf 0.142.0, so the declared range admitted versions on which
  importing the library raises `ImportError`. The gap was masked wherever pip
  resolved the latest zeroconf, but any environment pinning inside
  `[0.131, 0.142)` (Home Assistant 2025.1 ships 0.136.2) satisfied the old
  constraint and then failed at import.

## 0.17.0

Addresses feedback from the Home Assistant integration: the numeric half of
value interpretation (#57), module mac collisions being kept silently (#58), a
deliberate `stop()` being reported like an outage (#56), and the account tier
being unknowable at validation time (#59).

### Added

- `AmpioObject.numeric_value`: the reading as a float, or `None` when `value` is
  missing, unparseable, or non-finite. A bare `float()` accepts `"nan"`, `"inf"`
  and overflowing forms like `"1e999"`, which a sensor reading should never
  produce, so the guard lives here with the rest of the protocol-value
  interpretation. Reported from the Home Assistant integration, where a `nan`
  state push made the entity write raise and froze the entity at its previous
  value (#57).
- `AmpioClient.colliding_macs`: the effective bus macs the devices catalogue
  reports on more than one module, plus a warning naming the affected modules
  when a collision appears (one that resolves clears the set silently). Nothing
  on the wire enforces mac uniqueness, and a consumer keying devices on
  `AmpioModule.mac` - the recommended replacement-stable module key - would
  otherwise silently merge two modules into one (#58).
- `AmpioServerInfo.user_id` and `AmpioServerInfo.access_tier`: the asking
  account's id from the info reply (`-1` for the reserved `admin` login, the
  users-table row id for an app-created user) and the tier derived from it.
  Since `test_connection` returns this object, a config flow now learns the tier
  at validation time and can reject a restricted account up front instead of
  failing at setup when `mserv_id` turns out to be None (#59).

### Changed

- A colliding mac no longer routes raw-channel input events or diagnostics
  broadcasts: the sender is unknowable, and last-writer-wins attribution
  silently corrupted an arbitrary module's supply voltage, temperature, and
  input state. Affected inputs still update through the per-object state path,
  exactly as they do on the standard account tier (#58).
- A consumer-initiated `stop()` no longer invokes the availability listeners:
  the drop it causes is not news to the consumer, and reporting it made every
  orderly shutdown look like a lost connection. Outages and the fatal
  auth-failure stop keep reporting False, and `available` still reads False
  after a stop (#56).
- `AmpioClient.access_tier` is now read off the info reply's account id instead
  of inferred from which discovery surface answered, so it is exact the moment
  the info reply arrives. `wait_for_initial_discovery` waits linearly for the
  tier's own catalogue pair and drops the `admin_grace` parameter along with the
  surface race - config-surface silence no longer needs a grace window to be
  conclusive (#59). A server whose info reply carries no `userId` reads as
  `UNKNOWN` and completes discovery via the `data` pair, which answers for every
  account.
- A supported-versions baseline replaces open-ended compatibility with older
  M-SERV firmware. The library is developed and live-tested against
  `serverVersion` 1865 (`serverRevision` 409, `mqttVersion` 5.133.11); the info
  handler and `test_connection` log a warning when the server self-reports a
  lower or missing `serverVersion`, and the version-hedged code paths are gone:
  the MQTT 3.1.1 auth markers (the baseline broker speaks MQTT 5) and the
  tolerance for an info reply without the `Results` wrapper.

## 0.16.0

Surfaces two failure modes a consumer could not previously see: a credential
rejection after startup (#53) and a server-info request that times out (#54).
Both were reported from the Home Assistant integration, where the first blocks a
reauthentication flow and the second produced a misleading "check account
permissions" message for what is in practice always a slow broker.

### Added

- `AmpioTimeoutError`, raised when the broker is reachable but an expected reply
  never arrives. It subclasses `AmpioConnectionError`, so handlers that treat
  every connection problem alike keep working.
- `AmpioClient.add_auth_failure_listener(listener)`: invoked with the broker's
  reason string when a reconnect attempt is rejected as unauthorized after
  `start()` has succeeded. By the time it fires the availability listeners have
  reported False and the connection loop has stopped for good, so it is the
  signal to drive reauthentication. A rejection during `start()` still raises
  `AmpioAuthError` there and does not invoke the listener.
- `AmpioClient.auth_failure`: the rejection reason once the loop has stopped
  because the broker rejected the credentials, `None` otherwise (including
  through outages the client is still retrying).

### Changed

- `AmpioClient.test_connection` raises `AmpioTimeoutError` when no info reply
  arrives within `info_timeout` instead of returning an empty `AmpioServerInfo`.
  A reply that arrives without identity fields is still returned as-is; live
  checks show every account tier gets full identity, so a missing reply had been
  the only source of empty results in practice.
- The on-demand fetches (`fetch_rooms`, `fetch_scenes`, `fetch_locations`) raise
  `AmpioTimeoutError` rather than the bare `AmpioConnectionError` when a reply
  does not arrive in time.

## 0.15.0

Splits the client into the two things it was doing. No behaviour change - the
pre-split test suite and a live install produce the same objects, modules,
rooms, scenes and events as before.

### Changed

- `_connection.py` owns the MQTT session: the aiomqtt client, the subscribe set,
  reconnect with backoff, auth detection and availability. It knows nothing
  about what the messages mean.
- `_store.py` owns state: `AmpioStore.apply(topic, payload)` folds one message
  into the object, module and server state and returns an `Applied` describing
  what it touched - which endpoint replied, whether the payload parsed, and
  which objects, modules and events changed. No sockets, no tasks, no listeners,
  so every protocol behaviour is reachable from a plain function call.
- `client.py` keeps the public API and joins the two, turning what the store
  reports into listener callbacks and discovery latches.

The client drops from 1120 lines to 688. "Which objects changed" is now a return
value rather than something reconstructed from callbacks, and
`tests/test_store.py` exercises the protocol without a broker or an event loop.

## 0.14.0

Structural cleanup from a full review. No protocol behaviour changes; the model
gets smaller and the catalogue path stops doing the same work twice.

### Changed

- `classify()` returns one `ObjectKind` (`SensorKind | InputKind | OutputKind`)
  instead of a 3-tuple, and `AmpioObject.kind` holds it. A component type is a
  measurement, a boolean input, or something controllable, never two, so the
  three kinds are alternatives - the old shape could represent combinations that
  cannot occur, and three tests existed only to assert they never did.
  `is_sensor` / `is_input` / `is_output` / `supports_tilt` are now `isinstance`
  checks over the one field.
- The two catalogue handlers are one. Both discovery surfaces carry the same
  rows - the app-sync one simply omits `params` and `stan_json` - so a single
  merge covers them, replacing ~55 lines that expressed ~10 lines of difference.
- Catalogue merges only notify when something actually changed. Re-requesting
  both surfaces on every reconnect used to hand a consumer two full sets of
  updates saying nothing new; on a 50-object install that is 100 notifications
  down to 0, each one an `async_write_ha_state()` in Home Assistant.
- `AmpioObject.tilt_position` is `int | None`; a slat angle is always a percent.
- `mserv_id` resolves its fallback through `Capability.HUB` rather than a bare
  `typ_urzadzenia == 10` literal.
- Module diagnostics survive a catalogue refresh instead of being reset by it.

### Removed

- `AmpioObject.group_ids` and the `powiazane` parser. The column is empty on
  every observed firmware and the code said as much - room membership comes from
  `fetch_rooms()`. `visible` loses the clause it fed.
- `AmpioObject.matter_exposed`. Informational only, filtered on by nothing, and
  read by nothing; the bit stays documented in `docs/identity.md`.
- `AmpioState` from the public exports - the client's `objects` / `modules` /
  `server_info` / `sensors` properties are the read surface.
- An unreachable guard in the raw-channel handler, whose test had to delete an
  object by hand to reach it.

## 0.13.0

Keeps the connection alive through the things that used to end it silently. Each
fix below is a way the runner task could die, after which nothing reconnected,
every entity froze at its last value, and `stop()` re-raised the failure so a
consumer could not even tear the client down.

### Fixed

- A listener that raises no longer kills the connection. Listeners are consumer
  code; one failing is logged and the rest still run. Previously a single
  raising callback ended the client during the first discovery notify, before
  any value had been delivered.
- Replies of the wrong shape (`null`, a bare list, a non-list `List`, rows that
  are not objects) are rejected by the parsers instead of raising. The five
  catalogue parsers now share one guarded envelope helper, and the diagnostics
  frame validates its bytes - that one arrives off the CAN bus.
- `stop()` logs whatever the connection loop died of rather than re-raising it,
  so a consumer can always shut down, and it is safe to call twice.
- `start()` clears the connected latch, so restarting a stopped client waits for
  a real connection instead of returning immediately while offline.
- The reconnect backoff clamps its exponent. Attempts are unbounded and the
  float overflowed after ~1024 of them, killing the retry loop during a long
  outage.
- The bulk snapshot can now correct a value that changed while the connection
  was down. Per-object topics are not retained, so that snapshot is the only
  resync; it is compared against `AmpioObject.updated_at` rather than applied
  only when the value is unset, so it still loses to a newer live push.
- A catalogue reply carrying no `params` column no longer erases the flags
  `params_devices` supplied, which had exposed hidden phantom rows as entities.
  `ObjectMetadata.params` is `int | None` so an absent column is distinct from
  "no flags set".

### Added

- `AmpioObject.updated_at` - epoch seconds of the report a value came from.

## 0.12.0

Adds bus events, the logical 1-65535 signals Ampio's own logic raises and reacts
to, so a consumer can both drive Ampio scenarios and react to panel presses.

### Added

- `AmpioClient.send_event(number)` - raises an event via `/api/setEvent/<n>`.
- `AmpioClient.add_event_listener()` and `AmpioEvent(number, mac)` - the events
  the bus raises. The mac identifies the originator: the module's address for a
  panel press, the M-SERV's for an injected event.

### Notes

- The two directions are gated differently. Raising works on both tiers and is
  bounded by nothing: the per-event rights the Ampio app displays are not
  enforced on this surface, verified by a standard account raising an event it
  had no right to. Since the logic behind an event runs with full authority,
  this is how an account reaches objects it cannot command directly - the one
  hole in the otherwise grant-scoped standard tier. Receiving is
  administrator-only: it rides the raw tree, and a standard account holding the
  event's right still receives nothing anywhere.
- The M-SERV raises event 254 from its own mac whenever a client asks for a
  discovery refresh, so `start()` normally produces one. Filter on the
  originating mac to tell panel presses from the server's own signalling.

## 0.11.0

Exposes the Ampio app's scene catalogue and the three verbs that drive it,
closing #21.

### Added

- `AmpioClient.fetch_scenes() -> list[AmpioScene]` - the scene catalogue, with
  each scene's name, enabled flag, parent, and the objects its actions touch.
- `AmpioClient.run_scene()`, `turn_scene_off()`, and `undo_scene()`. The M-SERV
  replays the scene's own actions, so a consumer never sends them itself. `undo`
  restores the objects to the state they held before the scene ran, which is
  distinct from `off` driving them to zero - both verified live.
- `AmpioScene`, exported from the package.

### Notes

- Scene commands are grant-scoped like any other command: a scene touching
  objects outside a standard account's grant does nothing.
- The catalogue itself reaches both tiers.

## 0.10.0

Surfaces the health each module broadcasts about itself, for a per-module
diagnostics view in a consumer.

### Added

- `AmpioModule.supply_voltage` and `AmpioModule.temperature`, decoded from the
  module's `ampio/from/<MAC>/b/4F` broadcast. Voltage is the CAN bus supply;
  temperature is reported only by the modules that measure it and stays None
  elsewhere. Each frame also refreshes `last_seen`, so a module with no objects
  of its own still shows liveness.
- `AmpioClient.add_module_listener()` - fires when a module's own report updates
  it, mirroring `add_object_listener()`.

### Notes

- Administrator-only, like the rest of the raw tree: a standard account is not
  served these broadcasts and both fields stay None.
- The broadcasts are periodic rather than retained, so the fields fill in over
  the first minute of a session rather than at connect.

## 0.9.0

Classifies controllable objects, so a consumer no longer needs its own
`typ_komponentu` table to pick a platform, and corrects a wrong security claim
made in 0.8.0.

### Added

- `OutputKind` and `AmpioObject.output_kind` / `is_output` / `supports_tilt`.
  `classify()` now returns `(sensor_kind, input_kind, output_kind)` and covers
  `przekaznik`, `led`, `rgbw`, `roleta`, `roleta_procenty`, and
  `roleta_lamelki`. Each kind flags the verbs the object answers (dimmable,
  color, cover, position, tilt). `roleta_lamelki` previously fell through to the
  generic value sensor, so a slats blind surfaced as a text sensor.
- `AmpioObject.tilt_position` from the `lammel` state field, which only
  tilt-capable covers emit. It is also a runtime signal that an object has
  slats, independent of `typ_komponentu`.
- `set_cover_tilt(object_id, lamella)` - move a blind's slats without touching
  its position. Both axes take the `101` "leave it alone" sentinel, so a
  position move, a tilt move, or both at once is always a single command.

### Fixed

- **Corrected: commands are grant-scoped.** 0.8.0 documented the opposite, from
  a test against an object that turned out to be inside the account's grant.
  Re-verified against two non-granted objects of different types: the command is
  dropped with no effect, while the same command from an administrator succeeds.
  A dedicated standard account is a real privilege boundary for writes as well
  as reads, so the README caveat is withdrawn.

## 0.8.0

Adds the write path (#39). Commands go to `ampio/control/<user>/api` as
`/api/set/<id>/<verb>[/<arg>...]`; the verb vocabulary is the M-SERV's own HTTP
control API, whose OpenAPI spec ships inside the M-SERV web app bundle. Both
account tiers can command, so this completes the standard-user path.

### Added

- `AmpioClient.command(object_id, verb, *args)` - the generic, type-agnostic
  write. Any verb the M-SERV accepts works through it.
- Typed helpers for the verbs verified against live hardware: `turn_on`,
  `turn_off`, `toggle`, `set_value` (with an optional `pulse_ms` auto-revert),
  `set_color` (RGBW), `open_cover`, `close_cover`, `set_cover_position` (with an
  optional lamella angle).
- `tools/set_object.py` - command one object and watch the resulting state.
- Command documentation in `docs/protocol.md`: the verb table, which entries are
  live-verified, and the CAN-tree alternative in `docs/untapped-surfaces.md`.

### Notes

- **Commands are not grant-scoped.** The per-user grant filters reads only; a
  non-admin account can command any object in the installation, including ones
  absent from its catalogue. Verified live. The README states this where the
  account tiers are described - it is the main caveat of the standard-user path.
- `setValue`'s second argument is an auto-revert timer in 10 ms units (a timed
  pulse), not a transition/fade time. `set_value(..., pulse_ms=...)` takes
  milliseconds and converts.
- `setColors` accepts four channel arguments; object state reports the colour
  back as one packed integer, `R | G<<8 | B<<16 | W<<24`.
- The `ampio/to/<mac>/...` CAN write tree is admin-only (verified live), so the
  library uses the `/api` surface, which works on both tiers.

## 0.7.1

No library changes. The 0.7.0 tag never reached PyPI: its snapshot of the
release workflow pinned a publish action whose bundled twine rejects the
`Metadata-Version: 2.5` that current hatchling emits, and the tag is
deletion-protected, so the 0.7.0 content ships as 0.7.1 with the fixed workflow.

## 0.7.0

Makes non-admin accounts first-class. The M-SERV gates the `config` discovery
surface and the raw `ampio/from/#` channel tree on the account's administrator
bit; a standard user, whatever its app permissions, is served the app-sync
`data` surface instead, filtered to the objects the administrator granted it in
the app. The library now discovers through whichever surface answers, reports
which one did, and recommends a unique-id scheme that is identical on both
tiers. All wire behaviour was verified against a live M-SERV with an
administrator account and a fully-permissioned standard account side by side.

### Added

- `data_devices` / `params_devices` endpoints: the app-sync object catalogue
  (`data/devices` - the `devicesDetails` row shape minus `params` and
  `stan_json`, grant-filtered per account) and the full-catalogue `params` table
  (`data/params_devices` - not grant-filtered, which is what lets a standard
  account apply the hidden-flag visibility rule). Both join the
  initial-discovery set; on the admin tier they merge additively and never
  degrade the richer `devicesDetails` reply.
- `AmpioClient.access_tier` (`AccessTier.ADMIN` / `RESTRICTED` / `UNKNOWN`),
  detected from which surface answered. Settled by the time
  `wait_for_initial_discovery()` returns True; it can upgrade RESTRICTED ->
  ADMIN if a slow `config` reply lands later and never downgrades.
- `AmpioObject.stable_key` (`leaf_<leaf_id>`) - the recommended
  replacement-stable per-object unique id, identical on both tiers. The decision
  record, including why it replaces the module-mac composite, is in
  [docs/identity.md](docs/identity.md).

### Changed

- `wait_for_initial_discovery()` completes on the states snapshot and info plus
  either catalogue pair (`config` `devicesDetails`+`devices`, or `data`
  `devices`+`params_devices`) rather than requiring the `config` pair, so
  standard accounts now finish discovery instead of timing out. A new
  `admin_grace` parameter (default 2.0 s, spent from the same `timeout` budget)
  keeps waiting briefly for the `config` pair after the `data` pair completes,
  so `access_tier` is settled on return.
- README account requirements rewritten for the two tiers. The old text claimed
  a restricted account gets no server identity and no discovery; live
  verification shows it gets the full grant-filtered object catalogue, rooms,
  visibility flags, and `data/info` identity, and lacks the module list and the
  raw input topics.

## 0.6.0

Surfaces the `devicesDetails` `params` bitfield and uses its hidden flag as the
authoritative visibility marker, fixing the duplicated-Designer-channel case
where a phantom stub and a labelled object share one `leaf_id` (the downstream
unique-id collision tracked in #15, dup #32). The bit semantics are
reverse-engineered from the M-SERV's own Matter bridge; see
[docs/identity.md](docs/identity.md).

### Added

- `AmpioObject.params` - the raw `params` integer from `devicesDetails`.
- `AmpioObject.hidden` (`params` bit 4) - the M-SERV's "do not surface" marker,
  replacement-stable, set on phantom/stub rows and user-hidden objects.
- `AmpioObject.matter_exposed` (`params` bit 37) - the per-object Matter opt-in,
  informational only (never used for filtering).
- `docs/identity.md` - the reverse-engineered M-SERV Matter bridge: its `params`
  gate, `type`/`leafId` classification table, and gaps.

### Changed

- `AmpioObject.visible` now excludes `hidden` objects:
  `visible = not hidden and (bool(leaf_id) or bool(group_ids) or is_system)`.
  When `params` is absent (`0`) this degrades to the prior leaf_id heuristic.

## 0.5.0

A structural simplification with no behaviour change on the wire. The
request/response endpoints, formerly described in four parallel places
(per-endpoint topic builders, the subscribe block, the dispatch if/elif chain,
and a fan of per-endpoint events plus `last_*_payload` fields), are now one
`Endpoint` table that the client derives all four from. Object classification,
formerly five overlapping `typ_komponentu` sets plus two `classify_*` functions,
is now one `TYPE_PROFILES` table and one `classify()`. Public API changes below
are breaking - per the beta posture above, 0.x bumps break freely.

### Changed

- `classify_object()` and `classify_input()` are replaced by a single
  `classify(typ, interpretacja) -> tuple[SensorKind | None, InputKind | None]`
  returning both classifications in one pass. `SensorKind` / `InputKind` are
  unchanged.
- The six `AmpioClient.last_*_payload` properties are replaced by one
  `AmpioClient.last_payloads: dict[str, str]` keyed by endpoint name (`details`,
  `devices`, `states`, `info`, `groups`, `group_devices`, `locations`). The
  states snapshot is now retained too.
- The four `request_details()` / `request_devices()` / `request_states()` /
  `request_info()` methods are replaced by `refresh()` (re-request the full
  initial-discovery set) and the general `request(name)`.

### Why

The four representations had to be edited in lockstep to add or change an
endpoint, and the five classification sets overlapped on the same key. Folding
each into a single table removes the synchronisation burden and makes adding an
endpoint or component type a one-line change, without altering any topic,
payload, or classification result.

## 0.4.0

### Added

- `AmpioClient.wait_for_initial_discovery(*, timeout=8.0) -> bool` - an
  explicit, opt-in way to block until the initial discovery cycle has populated
  `modules`, `objects`, and `server_info` (the four messages devicesDetails,
  devices, the states snapshot, and info). Returns `True` when all four have
  arrived, `False` if `timeout` elapses first. It never raises on timeout:
  restricted accounts may never receive the full set, in which case discovery
  continues opportunistically. The signals latch on first completion, so the
  call is reconnect-safe and returns immediately once discovery has happened.

### Changed

- `start()` now expresses its discovery wait by delegating to
  `wait_for_initial_discovery(timeout=discovery_timeout)`. No behaviour change
  for existing callers - `start()` still blocks on the initial cycle and still
  never raises on discovery timeout.

### Why

A consumer that must read `modules`/`objects`/`server_info` before building on
top of the client (e.g. resolving `mserv_id` to pre-register the M-SERV device,
so other modules' `via_device` parents resolve) previously relied on an
undocumented side effect: that `start()` happens to block until discovery
completes. The library itself does not need that guarantee - its accessors
degrade gracefully when nothing is known. Exposing the wait as its own method
lets that consumer depend on the contract explicitly, and frees `start()` to
return earlier in a future revision without silently breaking the ordering.

## 0.3.0

### Added

- `AmpioClient.fetch_locations() -> dict[int, str]` returning the Designer
  "Location" marker name table: the integer id -> human label the per-output
  dropdown in Designer is populated from (e.g.
  `{1: "Salon", 2: "Kuchnia", ...}`). Triggered by publishing `locations` on
  `ampio/control/<user>/config`; the broker replies on
  `ampio/fromDB/<user>/config/locations` with `{"List":[{"id", "opis_menu"}]}`.
  The new topic is subscribed to on connect; the retained payload is exposed as
  `AmpioClient.last_locations_payload` alongside the other `last_*_payload`
  attributes.
- `LOCATIONS_REQUEST_PAYLOAD` constant and `locations_response_topic` topic
  helper.

### Why

The location is a per-output, user-editable string the integrator sets in the
Designer's "Location" column. The _name table_ (id -> label) flows over MQTT and
is what this method returns. The _per-output integer pointer into that table_
lives on the module's CAN-resident description table and is not published on any
MQTT topic; resolving it would require either an RPC bridge or a CAN sniff and
is intentionally out of scope here. Consumers that learn the per-output id by
another route can use this table to resolve it to a label; consumers that don't
still get a useful diagnostics blob (which locations does this M-SERV define?).

### Notes

- Additive; no breaking changes from 0.2.0.

## 0.2.0

### Added

- `AmpioClient.last_devices_payload`, `last_details_payload`,
  `last_info_payload`, `last_groups_payload`, `last_group_devices_payload`
  - the verbatim decoded MQTT payload as the broker sent it, retained per
    discovery topic so a downstream tester report can include the actual JSON
    the M-SERV emitted (instead of forcing the consumer to re-derive it). Pure
    passthrough, no parsing, no copies; replaces the previous private
    `_groups_payload` / `_group_devices_payload` attributes.
- `ConnectionStats` dataclass exposed as `client.stats`: `reconnect_count`
  (bumped on every successful `__aenter__` after the first), `last_error` (text
  of the most recent `aiomqtt.MqttError`), `started_at` (epoch seconds of the
  first successful connect), `last_message_at` (epoch seconds of the most recent
  dispatched message). Also exported from `ampio_mqtt`.

### Why

Surfaces what a downstream HA integration needs for a tester-facing debug
snapshot: the raw discovery JSON for repro-from-bug-report workflows, and
connection liveness counters so a "works intermittently" report can be
cross-checked against the actual reconnect count.

### Notes

- Additive; no breaking changes for consumers that used only the public API
  surface of 0.1.0. The two private payload attributes are renamed, which is
  fine in 0.x.x.
- Coverage stays at 98%, mypy `--strict` clean, ruff clean.

## 0.1.0

Initial beta cut consolidating the development surface into a single beta entry.
Capabilities the library exposes today:

- Async `AmpioClient` over the M-SERV MQTT broker with username/password auth,
  capped-exponential reconnect with jitter, and a graceful `start()` / `stop()`
  lifecycle.
- Discovery of physical modules and their logical DB objects from the M-SERV
  (`devices`, `devicesDetails`, `data/states`, `data/info`), with per-object
  live state pushed through `add_object_listener`.
- Low-latency raw-channel-to-object bridge for `state/i/<ch>` and `state/f/<ch>`
  so button-press / flag events land ahead of the per-object echo.
- `classify_object(typ, interpretacja) -> SensorKind | None` for the sensor side
  (temperature, humidity, pressure, illuminance, loudness, IAQ, CO2, generic
  linear inputs) and `classify_input(...) -> InputKind | None` for the
  boolean/binary-sensor side (`flaga`, `detekcja`, `symulacja`).
- Per-module `Capability` flag set populated from the upstream Ampio devtypes
  catalogue (vendored as `_devtypes.json`): digital / analog / temperature
  inputs, env sensors, digital / roller / RGBW / IR outputs, plus role hints (UI
  panel, bridge, hub, alarm, AV).
- `AmpioObject.funkcja` (physical channel index), `is_sensor`, `is_input`,
  `is_on` (boolean interpretation of `value`).
- `AmpioObject.leaf_id` (the `leafId` token the M-SERV emits for every real
  object and leaves empty for ghost rows + system objects), `is_system` (typ in
  `SYSTEM_TYPES` = `{symulacja, detekcja}`), and `visible` =
  `bool(leaf_id) or bool(group_ids) or is_system`. The predicate consumers
  should use as their discovery filter so ghost rows the user no longer sees in
  Designer aren't surfaced.
- `AmpioClient.fetch_rooms()` returning `{object_id: room_name}` over MQTT from
  the `data/groups` + `data/group_devices` join; suitable for an HA integration
  to forward as `DeviceInfo.suggested_area` at first import.
- M-SERV identification (CAN mac, mac_global, firmware versions, local IP,
  device id) via `AmpioServerInfo`.
- Best-effort LAN discovery via `discover()` with optional shared
  `AsyncZeroconf`.

### Notes

- This is the first publicly visible 0.x.x release. The 1.x.x line on PyPI is
  being yanked and replaced by this stream.
- The strict-unique stable per-object key (the still-open half of #15) remains
  unresolved: `leaf_id` is not unique either - the same physical signal exposed
  as multiple Designer objects shares a `leafId`. Track via #15 if that ever
  becomes blocking; today the composite `{module.mac, typ_komponentu, funkcja}`
  plus the visibility filter is empirically collision-free for the sensor
  entities the HA integration surfaces.
