# Protocol surface

The M-SERV speaks two parallel topic trees on the same MQTT broker:

- **DB tree** - `ampio/fromDB/<user>/...` and `ampio/control/<user>/...`.
  User-scoped. It carries the discovery RPC pattern: publish a keyword on one of
  the control surfaces, and the matching `fromDB` topic gets a JSON response.
  Per-object live state arrives on `.../ob/<id>/state`.
- **Raw tree** - `ampio/from/#`. Global, not user-scoped, keyed by the module's
  effective bus MAC, and served to administrator accounts only. It has three
  branches. The retained decoded-CAN per-channel state is under
  `state/<prefix>/<ch>`. The broadcasts are under `b/<type>`, with diagnostics
  on `b/4F` and CCT state on `b/62` and `b/63`. The bus events are under
  `event`. The retained state branch is the library's low-latency bridge, and
  [`raw-channel-bridge.md`](raw-channel-bridge.md) describes it.

The rest of this area is on its own pages.

| Page                                           | Subject                                                                                                                                                                                                            |
| ---------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [`commands.md`](commands.md)                   | The `/api` verb vocabulary, the client method behind each verb, the state-echo confirmation, and the cover and scene notes.                                                                                        |
| [`panel-writes.md`](panel-writes.md)           | The raw CAN output frame for panel status LEDs, relays, and open-collector outputs. Also the panel buzzer, the touch field colors, the touch lock, module identify, the module restart, and the cover roller lock. |
| [`designer-surfaces.md`](designer-surfaces.md) | The legacy CAN bridge endpoints and every surface the Designer itself uses, the flag write frames included.                                                                                                        |
| [`bus-events.md`](bus-events.md)               | Bus events: how to raise one, how to receive one, and which tier gets which.                                                                                                                                       |

All topic helpers live in
[`src/ampio_mqtt/_protocol.py`](../src/ampio_mqtt/_protocol.py). Treat the
constants there as the authoritative source. The table below is a quick
reference.

## Discovery (request / response)

Publish the keyword as the payload on the control surface. The broker publishes
the response on the matching `fromDB` topic. Most responses are retained, so a
fresh subscriber sees the last value immediately.

The whole `config` surface answers only for **administrator** accounts. Standard
accounts get silence there (no error, no reply, independent of the account's app
permissions). Everything on the `data`, `states`, and `info` surfaces answers
for every account.

| Keyword           | Control surface               | Response topic                               | Shape                                                                                                                                                                                                                                                                                                                                                                                                                                                                                                     |
| ----------------- | ----------------------------- | -------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `devices`         | `ampio/control/<user>/config` | `ampio/fromDB/<user>/config/devices`         | `{List: [{id, mac, mac_global, typ_urzadzenia, nazwa_urzadzenia, wersja_softu, wersja_pcb, macGroup, parent, ...}]}`                                                                                                                                                                                                                                                                                                                                                                                      |
| `locations`       | `ampio/control/<user>/config` | `ampio/fromDB/<user>/config/locations`       | `{List: [{id, opis_menu, opis_rozwiniety}]}` - Designer's "Lokalizacja" name table. The per-output pointer that resolves through it rides the `device_api` tree below (see [`description-records.md`](description-records.md)).                                                                                                                                                                                                                                                                           |
| `data`            | `ampio/control/<user>/config` | `ampio/fromDB/<user>/config/data`            | `{List: [{id, key, type, value}], Status, Time}` - Designer's key-value table. It holds the names of the condition groups and the descriptions of the conditions.                                                                                                                                                                                                                                                                                                                                         |
| `flag_conditions` | `ampio/control/<user>/config` | `ampio/fromDB/<user>/config/flag_conditions` | `{List: [{id, nrFlagi, wymuszenie, akcja, ipAddr, wartosc, value1}], Status, Time}` - the integrations. Each row is an action that the M-SERV runs on a flag change or an event.                                                                                                                                                                                                                                                                                                                          |
| `scenes`          | `ampio/control/<user>/config` | `ampio/fromDB/<user>/config/scenes`          | `{List: [{id, parentId, sceneName, sceneIdent, userName, active, lp, Actions, Infos, Schedules}]}` - the scene table with every column.                                                                                                                                                                                                                                                                                                                                                                   |
| `devices`         | `ampio/control/<user>/data`   | `ampio/fromDB/<user>/data/devices`           | `{List: [...]}` - the object catalogue, served to every account. A standard account sees its app grants. The admin login sees every object in a room. Every reply also carries the two system rows, and the library drops them by their type.                                                                                                                                                                                                                                                             |
| `params_devices`  | `ampio/control/<user>/data`   | `ampio/fromDB/<user>/data/params_devices`    | `{List: [{id, params, param1, czas, powiazane, url}]}` - per-object `params` bitfields for the **full** catalogue (not grant-filtered). `powiazane` lists linked objects as comma-separated `<linkId>:<objectId>` pairs. It is null for an object with no links. The `logging` payload on the same request topic is `{List: [{id_obiektu, typ_logowania}]}`. It holds one row per object that Designer's "Log data" box covers. `typ_logowania` is the interval in seconds, with 0 for "logged in turns". |
| `groups`          | `ampio/control/<user>/data`   | `ampio/fromDB/<user>/data/groups`            | `{List: [{id, id_rodzica, opis_menu}]}` - room tree.                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| `group_devices`   | `ampio/control/<user>/data`   | `ampio/fromDB/<user>/data/group_devices`     | `{List: [{id_grupy, id_obiektu}]}` - object-to-room join.                                                                                                                                                                                                                                                                                                                                                                                                                                                 |
| `scenes`          | `ampio/control/<user>/data`   | `ampio/fromDB/<user>/data/scenes`            | `{List: [{id, parentId, sceneName, active, Actions, Infos, Schedules}]}` - scene catalogue.                                                                                                                                                                                                                                                                                                                                                                                                               |
| (empty)           | `ampio/control/<user>/states` | `ampio/fromDB/<user>/data/states`            | `{List: [{id, stan_json}]}` - bulk snapshot of the account's object states.                                                                                                                                                                                                                                                                                                                                                                                                                               |
| (empty)           | `ampio/control/<user>/info`   | `ampio/fromDB/<user>/data/info`              | `{Results: {mac, userId, serverVersion, serverRevision, mqttVersion, local_ip, device_id, ...}}` - server self-report, retained in the account namespace. `userId` is the asking account's id (`-1` for the reserved `admin` login). The client class decides what a running client requests. `AmpioServerInfo.user_id` carries the account id, and `access_tier` derives the tier from it. A config flow can read the tier to pick a class.                                                              |

### Every row carries the surface's whole column set

A surface serves the same columns on every row of every reply. The library
depends on that. A reply that drops one of them raises `AmpioProtocolError`, and
the client reports the refusal through `diagnostics_snapshot()` and drops the
message. A dropped column read as "not configured" turns a server fault into
wrong values on an object.

| Surface               | Columns every row carries                                                                                           |
| --------------------- | ------------------------------------------------------------------------------------------------------------------- |
| `data/devices`        | `id`, `typ_komponentu`, `interpretacja`, `funkcja`, `leafId`, `opis_menu`, `type`, `format`                         |
| `config/devices`      | `id`, `mac`, `mac_global`, `nazwa_urzadzenia`, `typ_urzadzenia`, `wersja_softu`, `wersja_pcb`, `macGroup`, `parent` |
| `data/params_devices` | `id`, `params`, `czas`, `url`                                                                                       |
| `data/states`         | `id`, `stan_json`, and inside the blob `state`                                                                      |
| `data/info`           | `mac`, `userId`                                                                                                     |
| `config/locations`    | `id`, `opis_menu`                                                                                                   |
| `data/scenes`         | `id`, `parentId`, `sceneName`, `active`, `Infos`, and an `id` per `Infos` entry                                     |
| `data/groups`         | `id`, a non-empty `opis_menu`                                                                                       |
| `data/group_devices`  | `id_grupy`, `id_obiektu`                                                                                            |
| `ob/<id>/state`       | `state`, `on`                                                                                                       |

The library keeps the `config/data`, `config/flag_conditions` and
`config/scenes` replies whole. It only makes sure that each reply carries a
`List` array of objects.

A column can hold an empty value. `leafId`, `opis_menu` on an object row,
`format`, and `url` are text columns. If the object carries no value, the M-SERV
writes them empty or null. Designer writes a single space in `url` for "without
unit". An object group carries a null `url`, because the editor offers no unit
field. A null `url` reads as empty. The `type` column is null or empty on an
untagged object. What must be there is the column itself. A `leafId` or `url`
that is neither a string nor null refuses the reply.

Some columns must also hold a usable value, because nothing downstream can work
around an empty one. A `locations` row and a `groups` row each need a name: the
first resolves a per-output pointer, the second becomes a consumer's area. A
`stan_json` blob and a per-object push each need their `state`. A push also
needs its `on` stamp, because the stamp orders one report against another.

A `stan_json` blob can omit the `on` key. Such a row fills an object that holds
no value, and `updated_at` stays None. The next stamped snapshot row or push
replaces that value. A row without `on` that carries `"fallback": true` is a
placeholder, and the library applies no value from it. An `on` key that is null
or not a number refuses the reply.

The per-object push is the one live message in the table, and the rest are
replies. Its stamp makes every object's value comparable on one clock. For that
reason, the library refuses a push without one rather than reaching for its own
clock. The raw channel tree is the exception. Its payloads carry no stamp at
all, so a raw edge is stamped locally. The ordering rules in
[`discovery-flow.md`](discovery-flow.md) exist for exactly those values.

A scene row carries more than the table lists. `Actions` holds the wire command
strings, `Infos` the structured form of the same actions, and `Schedules` the
timed triggers. The library reads the object ids out of `Infos` alone, because
the M-SERV replays a scene's actions itself.

`parentId` names the room the app presents the scene in. It is an id of the
`groups` table, not another scene, and -1 means no room was chosen. The choice
places the scene for display. It does not scope what the scene can touch,
because a scene's actions reach any object. `AmpioScene.group_id` carries the
id, and `fetch_groups()` returns the names of the groups that the account gets.
A consumer that files scene entities by area needs both.

## Module description records (`device_api`)

A third topic pair sits next to the `config`/`data` request-response surfaces
and the raw tree. `device_api/to/list` with the payload `0` asks the M-SERV for
every module's description record at once. The reply lands on
`device_api/from/list` as `{devices: [...]}`. Each module entry carries
`macUser` (the override), `macProd` (the factory id), `protocol`, `name`
(base64), and `descriptions`. The last is base64 of the per-output entries
behind both the Matter device type tag and the Designer "Lokalizacja" location
pointer. The frame layout, the descType enum, and the join rule that resolves an
object to its entry are in [`description-records.md`](description-records.md).
The tree is admin-only, exactly like the raw tree.
`AmpioAdminClient.resolve_records()` drives this pair. A consumer calls that
method and never publishes on the pair itself.

The per-module pair serves the same record for one module.
`device_api/to/<machex>/get_data` (empty payload) answers on
`device_api/from/<MACHEX>/info`. Both macs are the factory id, never the
override, lowercase hex on the request and uppercase on the reply. A module with
a Designer override stays silent on its override mac, the M-SERV's own row
included. The M-SERV serves those requests one module at a time, at a mean gap
of 0.75 seconds on the baseline install.

The list is a copy that the M-SERV holds. After a write to a module, the list
shows the bytes that were sent, whatever the module did with them. `get_data`
makes the M-SERV read the module. The reply is one JSON object with the fields
of a list entry, and the list shows the same data after it.

The list reply carries every module in one message, so the library reads the
list. `LogicWriter` also asks a module with `get_data`, because it must know
what the module itself holds before and after a write.

Each account namespace also carries a retained
`ampio/fromDB/<user>/md5/<keyword>` topic per app-sync table. The tables are
`devices`, `params_devices`, `groups`, `group_devices`, `scenes`, `resources`,
`icons`, and `logging`. Each holds the MD5 of the exact reply payload the
account receives, per-account for the grant-filtered tables. The Designer uses
these to skip redundant refetches. The hashes cover neither the `config`
catalogues nor `states`, so the library saves no request with them. The admin
client reads `md5/devices` and `md5/params_devices` as the signal to re-request
the module list, which the M-SERV never pushes. The Designer-save push and the
re-request rule are in [`discovery-flow.md`](discovery-flow.md).

## Module state (`devices_status`)

The M-SERV publishes the state of the bus modules on
`rpc/v1/ctx/admin/response/com.ampio.mserv.rpc.mqtt.restricted`. The topic is
admin-only. `AmpioAdminClient` subscribes to it and publishes nothing for it.

A message arrives every 10 seconds, and the broker does not retain it. It is a
JSON-RPC notification with the method `devices_status`. Its `params` list has
one entry for each module. This is one real entry:

```json
{ "macProd": 48770, "taskCntr": 0, "state": 0 }
```

`macProd` is the factory mac of the module. `state` has three values:

| `state` | Meaning                         |
| ------- | ------------------------------- |
| `0`     | the module runs                 |
| `1`     | the module is in the bootloader |
| `-1`    | the module is offline           |

The M-SERV reports `-1` after 41 seconds of silence from a module. A module that
is dead when the M-SERV's daemon starts is absent from the list. A save of rules
shows `1` for about two seconds. An unplugged relay module read `-1` and stayed
in the list. When it was plugged in again, it read `1`, and `0` ten seconds
later.

A message is valid if it has the method `devices_status` and every entry can be
read. An entry that cannot be read refuses the whole message. Two entries that
give one mac two different states also refuse it.

`AmpioModule.online` holds the verdict of the library:

- `0` gives True and `-1` gives False. Any other value keeps the last verdict.
- A module that 12 messages in a row leave out gives False. Only a message that
  has a running CAN module counts. A valid message without one starts the count
  again.
- A module that sends is not dead, although the messages leave it out. If a live
  message moves its `last_seen` after the first of these messages, the 12 give
  None. A False that it has already becomes None with the next message. This
  holds until a message lists the module or the count starts again.
- After 35 seconds without a valid message on a live connection, every verdict
  is None.
- A reconnect keeps the verdicts. It starts the count of 12 and the 35 seconds
  again.
- The M-SERV's own row and a row outside CAN group 0 stay None.

All of this comes from one M-SERV with `serverVersion` 1865. Another version can
send nothing or another shape. If no message arrives, every verdict stays None.

## Live state

| Topic                                  | Payload                           | Notes                                                                                                                                                                                                                                                                                                                                                                                                                                                                                      |
| -------------------------------------- | --------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `ampio/fromDB/<user>/ob/<id>/state`    | `{state, desc, on}`               | One per object. `state` is the value (string), `desc` is the M-SERV's pretty form, `on` is server-side ms epoch. Cover (`roleta*`) pushes carry a `block` field in place of `desc`, exposed as `AmpioObject.block`. Regulator (`reg`) objects push a richer shape instead: `{state, cooling, mode, measureTemp, setTemperature, on}`, every field but `on` a string, exposed as `AmpioObject.thermostat`. The library exposes `state`, `lammel`, `block`, and the reg readback from these. |
| `ampio/from/<MAC>/state/f/<ch>`        | plain text (`"0"`/`"1"`)          | Flag channel, bridged to the owning object.                                                                                                                                                                                                                                                                                                                                                                                                                                                |
| `ampio/from/<MAC>/state/i/<ch>`        | plain text (`"0"`/`"1"`)          | Digital input channel, bridged to the owning object.                                                                                                                                                                                                                                                                                                                                                                                                                                       |
| `ampio/from/<MAC>/state/o/<ch>`        | plain text (`"0"`/`"1"`)          | Binary output channel, bridged to the owning `przekaznik` object on a binary-output leaf, class 257 (a panel status LED, or a relay output).                                                                                                                                                                                                                                                                                                                                               |
| `ampio/from/<MAC>/state/a/<ch>`        | plain text (u8, `"0"` to `"255"`) | Analog output channel, subscribed on `AmpioAdminClient` and bridged to the owning `przekaznik` object on an open-collector leaf (class 67). Every other `a` channel drops at the index lookup.                                                                                                                                                                                                                                                                                             |
| `ampio/from/<MAC>/state/{t,rgbw}/<ch>` | varies                            | The library does not subscribe to these prefixes, because the per-object topic is sufficient for them.                                                                                                                                                                                                                                                                                                                                                                                     |

## Where the method map lives

Which `AmpioClient` method drives which surface is API documentation, and it
lives on the client docstrings. The verb table in [`commands.md`](commands.md)
names the method behind each `/api` verb.
[`discovery-flow.md`](discovery-flow.md) maps the automatic bring-up sequence
against the on-demand fetches.
