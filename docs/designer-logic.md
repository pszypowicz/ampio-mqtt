# Designer logic

An installer builds the logic of an Ampio installation in Ampio Designer. The
library reads this logic from the M-SERV and decodes it into one JSON document,
the logic graph. It then checks the graph and writes the findings.

This page describes what the library reads, the snapshot, the graph, the masking
and the findings. [command-line.md](command-line.md) describes the commands that
write these documents.

## What the library reads

The library only reads the logic. It does not write the logic, and it does not
send a frame to a module.

Each module holds its conditions. A condition has these parts:

- The trigger. A broadcast trigger tests the data of a broadcast from one
  module. An event trigger hears an event number.
- The middle function. This optional part sits between the trigger and the
  action. The graph gives its time and its count where the function has them.
- The link. This optional part names entries of the module's link table. Each
  entry is the state of one bit in a broadcast. The members of a link join by
  AND or by OR.
- The action. It acts on leaves or on groups, or it fires an event number.
- The id. This optional part puts the condition in a group. An id of 1024 or
  more names a nested group, and its low 10 bits name the group around it.
- The description. Designer keeps it in its data table, under a key that it
  makes from the bytes of the condition and its link entries. This key is the
  description key.

The M-SERV also holds these parts of the logic:

- The integrations. An integration runs an action on the server, for example a
  URL call or a message. An event number or a flag change starts it.
- The scenes. A scene holds a list of object actions and its schedules.

The library also reads the group names from the data table, and the objects of
the installation.

## How to read it

The `logic` commands read the logic. [command-line.md](command-line.md) gives
the flags and the exit codes of each command.

| Command           | Does                                                             |
| ----------------- | ---------------------------------------------------------------- |
| `logic catalogue` | Writes the function catalogue of the Designer web bundle.        |
| `logic snapshot`  | Captures a snapshot of the logic from the M-SERV.                |
| `logic decode`    | Decodes a snapshot into the graph.                               |
| `logic check`     | Checks a graph and writes the findings.                          |
| `logic analyze`   | Captures, decodes and checks in one run, and writes three files. |

In Python, these calls do the same steps. The package `ampio_mqtt.logic` holds
every call except `capture_logic()`.

- `AmpioAdminClient.capture_logic()` captures a `LogicSnapshot`. It needs a
  completed `connect()`. Its `bundle` is `None`, because the call does not
  download the web bundle.
- `extract_catalogue(bundle)` reads the `Catalogue` from the bytes of a web
  bundle.
- `decode(snapshot, catalogue, library=..., reveal=False)` decodes a snapshot
  into a `LogicGraph`. The graph records the `library` string as its version.
- `check(graph)` gives the findings of a graph as a sorted tuple of `Finding`
  items.
- `dump_snapshot()` and `load_snapshot()` write and read a snapshot.
  `dump_graph()` and `load_graph()` write and read a graph. `dump_findings()`
  writes the findings document.
- `dump_catalogue()` and `load_catalogue()` write and read a catalogue.
  `cached_catalogue()`, `store_catalogue()`, `cached_bundle()` and
  `store_bundle()` read and write the cache.

`decode()` raises `CatalogueError` when the catalogue does not have a name that
the decoder uses. `check()` raises `GraphError` when a key that a rule reads is
missing or has the wrong type. `load_snapshot()` raises `SnapshotError` and
`load_graph()` raises `GraphError` for a document that they cannot read.

The Python calls follow the beta rule in the [README](../README.md). When you
import the library, pin an exact version. The commands and the three JSON
documents follow the [compatibility rule](command-line.md#compatibility).

The three formats are `ampio-logic-snapshot/1`, `ampio-logic-graph/1` and
`ampio-logic-findings/1`. Within `/1`, a document changes only by addition. A
new release can add keys and finding codes. A change that is not an addition
gets a new format name that ends in `/2`. A reader must ignore a key that it
does not know.

## The catalogue

The Designer web bundle on the M-SERV holds the function catalogue. The
catalogue names the module functions and the action types. It also gives the
layout of each broadcast. The decoder needs the catalogue to name the leaves and
to read the actions.

The library reads the catalogue from the bundle as text. It does not run the
bundle.

The SHA-256 hash of the bundle identifies its catalogue. A snapshot records the
hash of the bundle that it was captured under. The commands keep each bundle and
its catalogue in a cache, under that hash. Because the cache keeps the bundle, a
later release can extract the catalogue of an old snapshot again.

Each catalogue records the version of the extractor that read it. A release
reads only a catalogue of its own extractor version. To use a catalogue file
with `--catalogue`, write the file with the same release. In the cache, a
catalogue of another extractor version does not count. If the cache has the
bundle, the command extracts the catalogue again and replaces the old one.

If the bundle changes shape, this release cannot read its catalogue. The command
then stops with exit code `3`. A later release can read the changed bundle. The
snapshot keeps the replies as the M-SERV sent them, so a later release can
decode an old snapshot again.

The reader refuses a bundle that writes to a table that it reads, outside the
definition of that table. The reader does not find a change that a method call
makes, for example `push()`. It also does not find a change through another name
for the same table. Such a change can leave a stale name in the catalogue. It
does not change the numbers that the decoder reads from the records.

## The snapshot

`logic snapshot`, `logic analyze` and `dump_snapshot()` write the snapshot as
JSON in UTF-8. Its format is `ampio-logic-snapshot/1`. The table lists the keys
in the order that the writer writes them. A key such as `bundle.asset` is the
key `asset` of the object `bundle`. A key such as `objects[].id` is the key `id`
of each item of the list `objects`.

| Key                       | Type      | Null | Meaning                                                                                       |
| ------------------------- | --------- | ---- | --------------------------------------------------------------------------------------------- |
| `format`                  | `string`  | no   | Always `ampio-logic-snapshot/1`.                                                              |
| `captured_at`             | `string`  | no   | The capture time in UTC.                                                                      |
| `library`                 | `string`  | no   | The version of the library that made the capture.                                             |
| `server_version`          | `string`  | yes  | The software version of the M-SERV, or null when the capturing client did not have it.        |
| `bundle`                  | `object`  | yes  | The web bundle of the capture, or null when the capture did not download the bundle.          |
| `bundle.asset`            | `string`  | no   | The file name of the bundle, `index-<hash>.js`.                                               |
| `bundle.sha256`           | `string`  | no   | The SHA-256 hash of the bundle, as 64 lower-case hex digits.                                  |
| `replies`                 | `object`  | no   | The four replies that hold the logic, as the M-SERV sent them.                                |
| `replies.device_list`     | `object`  | no   | The device list. It holds the conditions, the link table and the descriptions of each module. |
| `replies.data`            | `object`  | no   | The Designer data table. It holds the condition descriptions and the group names.             |
| `replies.flag_conditions` | `object`  | no   | The integration table.                                                                        |
| `replies.scenes`          | `object`  | no   | The scene table.                                                                              |
| `objects`                 | `array`   | no   | The objects that the capturing client admitted, in ascending id order.                        |
| `objects[].id`            | `integer` | no   | The object id.                                                                                |
| `objects[].name`          | `string`  | yes  | The object name, or null.                                                                     |
| `objects[].kind`          | `string`  | no   | The object type, as the M-SERV object table gives it.                                         |
| `objects[].leaf`          | `string`  | no   | The leaf key of the output that the object drives.                                            |

The device-list reply must hold a `devices` list. Each of the other three
replies must hold a `List` of objects.

The writer gives `captured_at` in UTC on a whole second, in the form
`YYYY-MM-DDTHH:MM:SSZ`. The reader also accepts most other ISO 8601 forms of a
time with a UTC offset, for example `2026-11-19T11:00:00+01:00`. It converts the
time to UTC. The reader refuses a time without an offset, and a time that does
not fall on a whole second.

The reader ignores a key that it does not know. It refuses a snapshot with
another format, or with a key of the table that is missing or has the wrong
type. The `sha256` must have 64 lower-case hex digits, and the `asset` must not
be empty. The reader also refuses a reply without its list. It also refuses an
item of a table list that is not an object, a lone surrogate, and two objects
with one id.

A snapshot holds the replies as the M-SERV sent them. These replies hold the
integration secrets, for example tokens, passwords in URLs and message texts.
Keep each snapshot private. When a command writes a snapshot to a file, the file
has mode `0600`.

## The graph

`logic decode`, `logic analyze` and `dump_graph()` write the graph as JSON in
UTF-8. Its format is `ampio-logic-graph/1`, in the `schema` key.

### Refs and macs

A ref is a string that names one item.

| Item        | Ref                                         | Example             |
| ----------- | ------------------------------------------- | ------------------- |
| Module      | Its factory mac                             | `0xC0DE`            |
| Condition   | The ref of its module, `#` and its ordinal  | `0xC0DE#3`          |
| Leaf        | Its leaf key                                | `leaf_0_1a2b_3_0_0` |
| Object      | Its id as a decimal string                  | `64`                |
| Integration | `integration:` and its id, in findings only | `integration:2`     |
| Scene       | `scene:` and its id, in findings only       | `scene:5`           |

The graph writes a mac as `0x` and upper-case hex digits, with no leading zeros.
The factory mac identifies a module. A trigger, a link entry and a leaf key name
a module by its user mac.

A leaf key has the form `leaf_<group>_<mac>_<function>_<sub-function>_<io>`. The
group is 0 for a leaf of a CAN module. A typed-value trigger from a KNX source
names leaves in group 5. The mac is the user mac in lower-case hex, with no
leading zeros. The function and the sub-function are ids from the catalogue, and
the io counts from 0.

### Paths, types and masking

Each row of the tables below gives a path, its JSON types, and if the graph can
mask its value. A path such as `conditions[].trigger.kind` is the key `kind` of
the object `trigger` in each item of the list `conditions`.

The maps `objects`, `leaves` and `events` have keys that are data. A path writes
such a key as `*`, for example `leaves.*.module`. The keys of an open map change
with the layout or the kind. The open maps are `modules[].capabilities`,
`conditions[].action.params`, `conditions[].action.arrays` and
`integrations[].fields`. The path of an open map ends at the map, and its row
gives the types of its values.

A value of type `integer` has no fraction. A value of type `number` always has a
decimal point or an exponent, for example `21.0`.

When the Masked column says yes, the graph can write a masked form in place of
the value. [Masking](#masking) gives the forms. A key inside a masked list shows
only in a revealed graph.

### Top level

| Path                      | Type             | Masked | Meaning                                                                                                     |
| ------------------------- | ---------------- | ------ | ----------------------------------------------------------------------------------------------------------- |
| `schema`                  | `string`         | no     | Always `ampio-logic-graph/1`.                                                                               |
| `library`                 | `string`         | no     | The version of the library that decoded the snapshot.                                                       |
| `revealed`                | `boolean`        | no     | True when the graph holds the masked values verbatim.                                                       |
| `snapshot`                | `object`         | no     | Facts about the decoded snapshot.                                                                           |
| `snapshot.captured_at`    | `string`         | yes    | The capture time of the snapshot, in the form of the snapshot.                                              |
| `snapshot.server_version` | `string`, `null` | no     | The software version of the M-SERV in the snapshot, or null.                                                |
| `catalogue`               | `object`         | no     | Facts about the catalogue of the decode.                                                                    |
| `catalogue.bundle_sha256` | `string`         | no     | The SHA-256 hash of the bundle that the catalogue came from.                                                |
| `catalogue.extractor`     | `integer`        | no     | The version of the extractor that read the catalogue.                                                       |
| `modules`                 | `array`          | no     | The module items, in the order of the device list.                                                          |
| `objects`                 | `object`         | no     | The objects of the snapshot by object ref, in ascending id order.                                           |
| `leaves`                  | `object`         | no     | Each leaf that a condition names, and each object leaf that is a leaf key. The keys are sorted.             |
| `groups`                  | `array`          | no     | The condition groups, in ascending id order.                                                                |
| `conditions`              | `array`          | no     | The decoded conditions, in module order and then in ordinal order.                                          |
| `events`                  | `object`         | no     | Each event number that a condition fires or hears, as a decimal string, in ascending number order.          |
| `orphan_descriptions`     | `array`          | no     | The description rows that no decoded condition uses, and the shadowed rows, in the order of the data table. |
| `integrations`            | `array`          | no     | The integrations, in the order of the integration table.                                                    |
| `scenes`                  | `array`          | no     | The scenes, in the order of the scene table.                                                                |
| `unsupported`             | `array`          | no     | The parts of the snapshot that the decoder cannot read.                                                     |

### Modules

Each entry of the device list gives one module item. An entry gives no item when
it is not an object, has no factory mac, or repeats the factory mac of an
earlier entry. Such an entry gives an unsupported entry.

| Path                           | Type              | Masked | Meaning                                                                                                      |
| ------------------------------ | ----------------- | ------ | ------------------------------------------------------------------------------------------------------------ |
| `modules[].mac`                | `string`          | no     | The factory mac, which is the ref of the module.                                                             |
| `modules[].user_mac`           | `string`, `null`  | no     | The user mac, or null when the entry has no valid user mac.                                                  |
| `modules[].name`               | `string`, `null`  | no     | The module name, or null when the entry has no name in base64.                                               |
| `modules[].type`               | `integer`, `null` | no     | The module type number, or null.                                                                             |
| `modules[].protocol`           | `integer`, `null` | no     | The protocol version of the module, or null.                                                                 |
| `modules[].decoded`            | `boolean`         | no     | True when the decoder read the conditions of the module.                                                     |
| `modules[].map_refusal`        | `string`, `null`  | no     | Why the decoder cannot build the map of the module, or null. A module without a map still decodes.           |
| `modules[].user_mac_unique`    | `boolean`         | no     | False when more than one device entry has this user mac.                                                     |
| `modules[].condition_bytes`    | `integer`         | no     | The length of the stored conditions in bytes, or 0 when they are missing or not base64.                      |
| `modules[].condition_capacity` | `integer`, `null` | no     | The condition memory size that the entry gives, or null when the entry does not give it.                     |
| `modules[].conditions`         | `integer`         | no     | The count of conditions that decoded.                                                                        |
| `modules[].links`              | `integer`, `null` | no     | The count of link table entries, or null when the link table is not base64 or not a whole number of entries. |
| `modules[].capabilities`       | `integer`         | no     | An open map. Each key is a function id, in ascending order, and its value is the count of that function.     |

A module is not decoded when its protocol is 25 or more, or when its conditions
are missing or not base64. Its `conditions` is then 0. The capabilities are the
supported functions of the module, completed as Designer completes them.

### Objects

| Path             | Type             | Masked | Meaning                                                               |
| ---------------- | ---------------- | ------ | --------------------------------------------------------------------- |
| `objects.*.name` | `string`, `null` | no     | The object name, or null.                                             |
| `objects.*.kind` | `string`         | no     | The object type, as the snapshot gives it.                            |
| `objects.*.leaf` | `string`         | yes    | The leaf key of the object. A value that is not a leaf key is masked. |

### Leaves

The leaves are the leaves that a trigger, a link member or an action names. They
also hold the leaf of each object whose leaf is a leaf key.

| Path                    | Type              | Masked | Meaning                                                                                                            |
| ----------------------- | ----------------- | ------ | ------------------------------------------------------------------------------------------------------------------ |
| `leaves.*.module`       | `string`, `null`  | no     | The ref of the module with the user mac of the leaf key, or null. A leaf outside the CAN group has null.           |
| `leaves.*.function`     | `string`, `null`  | no     | The name from the catalogue of the leaf's function, or null when the catalogue does not have it.                   |
| `leaves.*.sub_function` | `string`, `null`  | no     | The name from the catalogue of the leaf's sub-function, or null.                                                   |
| `leaves.*.channel`      | `integer`         | no     | The io of the leaf, from 0.                                                                                        |
| `leaves.*.objects`      | `array`           | no     | The objects on this leaf.                                                                                          |
| `leaves.*.objects[]`    | `string`          | no     | The ref of one object, in ascending id order.                                                                      |
| `leaves.*.can_name`     | `string`, `null`  | no     | The name of the leaf in the descriptions of its module, or null.                                                   |
| `leaves.*.in_tree`      | `boolean`, `null` | no     | True when the leaf is in the leaf tree of its module. Null when the module has no map, and false without a module. |

### Groups

The groups are each group row of the data table and each group that a condition
id names.

| Path              | Type              | Masked | Meaning                                                                     |
| ----------------- | ----------------- | ------ | --------------------------------------------------------------------------- |
| `groups[].id`     | `integer`         | no     | The group id.                                                               |
| `groups[].name`   | `string`, `null`  | no     | The group name from the data table, or null.                                |
| `groups[].parent` | `integer`, `null` | no     | For a nested group, the low 10 bits of its id. Null for a group below 1024. |

### Conditions

| Path                        | Type              | Masked | Meaning                                                                                            |
| --------------------------- | ----------------- | ------ | -------------------------------------------------------------------------------------------------- |
| `conditions[].ref`          | `string`          | no     | The ref of the condition.                                                                          |
| `conditions[].module`       | `string`          | no     | The ref of the module that holds the condition.                                                    |
| `conditions[].ordinal`      | `integer`         | no     | The place of the record in the conditions of its module, from 0. Records that do not decode count. |
| `conditions[].key`          | `string`          | yes    | The description key.                                                                               |
| `conditions[].id`           | `integer`, `null` | no     | The condition id, or null when the record has none.                                                |
| `conditions[].group`        | `integer`, `null` | no     | The low 10 bits of the id, or null without an id.                                                  |
| `conditions[].description`  | `string`, `null`  | no     | The description from the data table, or null.                                                      |
| `conditions[].created`      | `string`, `null`  | yes    | The creation time of the description row, in the form `YYYY-MM-DDTHH:MM:SS.mmmZ` in UTC, or null.  |
| `conditions[].disabled`     | `boolean`         | no     | True when the condition is disabled.                                                               |
| `conditions[].trigger`      | `object`          | no     | The trigger.                                                                                       |
| `conditions[].middle`       | `object`, `null`  | no     | The middle function, or null when the condition has none.                                          |
| `conditions[].link`         | `object`, `null`  | no     | The link, or null when the record has no link byte.                                                |
| `conditions[].action`       | `object`          | no     | The action.                                                                                        |
| `conditions[].duplicate_of` | `string`, `null`  | no     | The ref of the first earlier condition on the module with the same description key, or null.       |
| `conditions[].record`       | `string`, `null`  | yes    | The record bytes in base64.                                                                        |

When two rows of the data table have one key, the later row gives the
description. The earlier row is in `orphan_descriptions`.

### Triggers

A trigger has one of three forms. Its `kind` is `broadcast` or `event`. An event
trigger without an event number has `unresolved`.

#### Broadcast trigger

| Path                                  | Type      | Masked | Meaning                                                                                                         |
| ------------------------------------- | --------- | ------ | --------------------------------------------------------------------------------------------------------------- |
| `conditions[].trigger.kind`           | `string`  | no     | Always `broadcast`.                                                                                             |
| `conditions[].trigger.source`         | `string`  | no     | The mac of the source module, a user mac.                                                                       |
| `conditions[].trigger.known_source`   | `boolean` | no     | True when a device entry has the source as its user mac.                                                        |
| `conditions[].trigger.group`          | `integer` | no     | The group in the leaf keys that the trigger names. It is 5 for a typed-value trigger from a KNX source, else 0. |
| `conditions[].trigger.broadcast_type` | `integer` | no     | The broadcast type that the trigger reads.                                                                      |
| `conditions[].trigger.extra_types`    | `array`   | no     | The extra broadcast types of the record.                                                                        |
| `conditions[].trigger.extra_types[]`  | `integer` | no     | One extra broadcast type.                                                                                       |
| `conditions[].trigger.function`       | `string`  | no     | The name of the broadcast function.                                                                             |
| `conditions[].trigger.combine`        | `string`  | no     | How the predicates join, `and` or `or`.                                                                         |
| `conditions[].trigger.terms`          | `array`   | no     | The raw terms of the record.                                                                                    |
| `conditions[].trigger.predicates`     | `array`   | no     | The leaf states that the trigger tests.                                                                         |

A broadcast function without a name reads `unknown_<n>`. So does an operator
without a name.

A term has one of three forms. The typed-value function gives one typed-value
block, and the 32-bit function gives one 32-bit block. Each other named function
gives byte terms. A function without a name gives no term. So does a block that
is not 6 bytes, or data that is not a whole number of terms.

#### Byte term

| Path                                 | Type      | Masked | Meaning                              |
| ------------------------------------ | --------- | ------ | ------------------------------------ |
| `conditions[].trigger.terms[].byte`  | `integer` | no     | The byte number that the term tests. |
| `conditions[].trigger.terms[].mask`  | `integer` | no     | The mask of the term.                |
| `conditions[].trigger.terms[].op`    | `string`  | no     | The name of the operator.            |
| `conditions[].trigger.terms[].value` | `integer` | no     | The raw value of the term.           |

#### Typed-value block

| Path                                      | Type      | Masked | Meaning                       |
| ----------------------------------------- | --------- | ------ | ----------------------------- |
| `conditions[].trigger.terms[].data_type`  | `integer` | no     | The data type of the block.   |
| `conditions[].trigger.terms[].data_no`    | `integer` | no     | The data number of the block. |
| `conditions[].trigger.terms[].value_type` | `integer` | no     | The value type of the block.  |
| `conditions[].trigger.terms[].op`         | `string`  | no     | The name of the operator.     |
| `conditions[].trigger.terms[].value`      | `integer` | no     | The raw value of the block.   |

#### 32-bit block

| Path                                   | Type      | Masked | Meaning                       |
| -------------------------------------- | --------- | ------ | ----------------------------- |
| `conditions[].trigger.terms[].data_no` | `integer` | no     | The data number of the block. |
| `conditions[].trigger.terms[].op`      | `string`  | no     | The name of the operator.     |
| `conditions[].trigger.terms[].value`   | `integer` | no     | The signed 32-bit value.      |

#### Event trigger

| Path                               | Type      | Masked | Meaning                                             |
| ---------------------------------- | --------- | ------ | --------------------------------------------------- |
| `conditions[].trigger.kind`        | `string`  | no     | Always `event`.                                     |
| `conditions[].trigger.event`       | `integer` | no     | The event number that the trigger hears.            |
| `conditions[].trigger.first_value` | `integer` | no     | The value of the first term, as the codec reads it. |

The event number is the value of the one term of the record, read as unsigned
16-bit. That term must test equal on the 16 bits from byte 2. Every other record
with an event head has the unresolved form.

#### Unresolved event trigger

| Path                               | Type              | Masked | Meaning                                                           |
| ---------------------------------- | ----------------- | ------ | ----------------------------------------------------------------- |
| `conditions[].trigger.kind`        | `string`          | no     | Always `event`.                                                   |
| `conditions[].trigger.event`       | `null`            | no     | Always null.                                                      |
| `conditions[].trigger.first_value` | `integer`, `null` | no     | The value of the first term, or null when the record has no term. |
| `conditions[].trigger.unresolved`  | `boolean`         | no     | Always true.                                                      |
| `conditions[].trigger.reason`      | `string`          | no     | Why the trigger has no event number.                              |

The `same-event` check compares `first_value` with the `event` of the action, as
Designer does.

### Predicates

A broadcast trigger gives its predicates in term order. When a term on one-bit
or two-bit ios splits exactly, it gives one predicate for each io that its mask
covers. Every other term gives one predicate. A record that the decoder cannot
read term by term gives one unresolved predicate. A predicate has one of three
forms:

- A leaf predicate compares one leaf with a value.
- A raw predicate keeps a term that the decoder cannot split into leaf states
  exactly.
- An unresolved predicate names no leaf, or names a leaf outside the leaf tree
  of the source module.

`via` tells where the decoder found the layout of the broadcast type. It is
`fixed`, `module` or `generic`.

#### Leaf predicate

| Path                                      | Type                | Masked | Meaning                                                                   |
| ----------------------------------------- | ------------------- | ------ | ------------------------------------------------------------------------- |
| `conditions[].trigger.predicates[].leaf`  | `string`            | no     | The leaf key.                                                             |
| `conditions[].trigger.predicates[].op`    | `string`            | no     | The name of the operator.                                                 |
| `conditions[].trigger.predicates[].value` | `integer`, `number` | no     | The value that the leaf compares with, converted to the unit of the leaf. |
| `conditions[].trigger.predicates[].unit`  | `string`, `null`    | no     | The unit of the value, or null.                                           |
| `conditions[].trigger.predicates[].term`  | `integer`, `null`   | no     | The index of the term in `terms`, or null for a block.                    |
| `conditions[].trigger.predicates[].via`   | `string`            | no     | Where the decoder found the layout.                                       |
| `conditions[].trigger.predicates[].byte`  | `integer`, `null`   | no     | The byte that the state reads, or null for a block.                       |
| `conditions[].trigger.predicates[].bit`   | `integer`, `null`   | no     | The first bit of the io in that byte, or null for a value or a block.     |

#### Raw predicate

| Path                                         | Type      | Masked | Meaning                                                            |
| -------------------------------------------- | --------- | ------ | ------------------------------------------------------------------ |
| `conditions[].trigger.predicates[].raw`      | `boolean` | no     | Always true.                                                       |
| `conditions[].trigger.predicates[].op`       | `string`  | no     | The name of the operator.                                          |
| `conditions[].trigger.predicates[].mask`     | `integer` | no     | The mask of the term.                                              |
| `conditions[].trigger.predicates[].value`    | `integer` | no     | The raw value of the term.                                         |
| `conditions[].trigger.predicates[].leaves`   | `array`   | no     | The leaves that the term tests.                                    |
| `conditions[].trigger.predicates[].leaves[]` | `string`  | no     | One leaf key. For bits, the leaves follow the mask, low bit first. |
| `conditions[].trigger.predicates[].term`     | `integer` | no     | The index of the term in `terms`.                                  |
| `conditions[].trigger.predicates[].via`      | `string`  | no     | Where the decoder found the layout.                                |
| `conditions[].trigger.predicates[].in_tree`  | `boolean` | no     | True when each leaf is in the leaf tree of the source module.      |

#### Unresolved predicate

| Path                                               | Type              | Masked | Meaning                                                                    |
| -------------------------------------------------- | ----------------- | ------ | -------------------------------------------------------------------------- |
| `conditions[].trigger.predicates[].leaf`           | `string`, `null`  | no     | The leaf outside the leaf tree of the source module, or null.              |
| `conditions[].trigger.predicates[].unresolved`     | `boolean`         | no     | Always true.                                                               |
| `conditions[].trigger.predicates[].reason`         | `string`          | no     | Why the decoder cannot resolve the state.                                  |
| `conditions[].trigger.predicates[].broadcast_type` | `integer`         | no     | The broadcast type that the state reads.                                   |
| `conditions[].trigger.predicates[].byte`           | `integer`, `null` | no     | The byte that the state reads, or null.                                    |
| `conditions[].trigger.predicates[].bit`            | `integer`, `null` | no     | The first bit of the io in that byte, or null.                             |
| `conditions[].trigger.predicates[].term`           | `integer`, `null` | no     | The index of the term in `terms`, or null when no single term is at fault. |
| `conditions[].trigger.predicates[].via`            | `string`, `null`  | no     | Where the decoder found the layout, or null when it found none.            |

### Middle function

| Path                             | Type              | Masked | Meaning                                                                         |
| -------------------------------- | ----------------- | ------ | ------------------------------------------------------------------------------- |
| `conditions[].middle.function`   | `string`          | no     | The name of the middle function. A function without a name reads `unknown_<n>`. |
| `conditions[].middle.raw`        | `array`           | no     | The stored values of the function.                                              |
| `conditions[].middle.raw[]`      | `integer`         | no     | One stored value.                                                               |
| `conditions[].middle.time_s`     | `number`, `null`  | no     | The time of the function in seconds, or null when the function has no time.     |
| `conditions[].middle.count`      | `integer`, `null` | no     | The count of the counting function, or null for another function.               |
| `conditions[].middle.unverified` | `boolean`         | no     | True for the one function that Designer does not interpret.                     |

### Link

| Path                        | Type     | Masked | Meaning                                       |
| --------------------------- | -------- | ------ | --------------------------------------------- |
| `conditions[].link.op`      | `string` | no     | How the members join, `and` or `or`.          |
| `conditions[].link.members` | `array`  | no     | The link members, in the order of the record. |

A link member gives its index and the link table entry at that index. The entry
names one bit of a broadcast. A member has one of three forms. A member whose
index is past the end of the link table of the module dangles.

#### Link member with a leaf predicate

| Path                                       | Type      | Masked | Meaning                                                  |
| ------------------------------------------ | --------- | ------ | -------------------------------------------------------- |
| `conditions[].link.members[].index`        | `integer` | no     | The index in the link table of the module.               |
| `conditions[].link.members[].source`       | `string`  | no     | The mac of the entry, a user mac.                        |
| `conditions[].link.members[].known_source` | `boolean` | no     | True when a device entry has the source as its user mac. |
| `conditions[].link.members[].negated`      | `boolean` | no     | True when the entry is negated.                          |
| `conditions[].link.members[].leaf`         | `string`  | no     | The leaf key of the bit.                                 |
| `conditions[].link.members[].op`           | `string`  | no     | The name of the operator.                                |
| `conditions[].link.members[].value`        | `integer` | no     | The value that the bit compares with.                    |
| `conditions[].link.members[].unit`         | `null`    | no     | Always null.                                             |
| `conditions[].link.members[].term`         | `null`    | no     | Always null.                                             |
| `conditions[].link.members[].via`          | `string`  | no     | Where the decoder found the layout.                      |
| `conditions[].link.members[].byte`         | `integer` | no     | The byte number of the entry.                            |
| `conditions[].link.members[].bit`          | `integer` | no     | The bit of the entry.                                    |

#### Link member with an unresolved state

| Path                                         | Type             | Masked | Meaning                                                         |
| -------------------------------------------- | ---------------- | ------ | --------------------------------------------------------------- |
| `conditions[].link.members[].index`          | `integer`        | no     | The index in the link table of the module.                      |
| `conditions[].link.members[].source`         | `string`         | no     | The mac of the entry, a user mac.                               |
| `conditions[].link.members[].known_source`   | `boolean`        | no     | True when a device entry has the source as its user mac.        |
| `conditions[].link.members[].negated`        | `boolean`        | no     | True when the entry is negated.                                 |
| `conditions[].link.members[].leaf`           | `string`, `null` | no     | The leaf outside the leaf tree of the source module, or null.   |
| `conditions[].link.members[].unresolved`     | `boolean`        | no     | Always true.                                                    |
| `conditions[].link.members[].reason`         | `string`         | no     | Why the decoder cannot resolve the state.                       |
| `conditions[].link.members[].broadcast_type` | `integer`        | no     | The broadcast type of the entry.                                |
| `conditions[].link.members[].byte`           | `integer`        | no     | The byte number of the entry.                                   |
| `conditions[].link.members[].bit`            | `integer`        | no     | The bit of the entry.                                           |
| `conditions[].link.members[].term`           | `null`           | no     | Always null.                                                    |
| `conditions[].link.members[].via`            | `string`, `null` | no     | Where the decoder found the layout, or null when it found none. |

#### Dangling link member

| Path                                   | Type      | Masked | Meaning                                    |
| -------------------------------------- | --------- | ------ | ------------------------------------------ |
| `conditions[].link.members[].index`    | `integer` | no     | The index, past the end of the link table. |
| `conditions[].link.members[].dangling` | `boolean` | no     | Always true.                               |

### Actions

An action has one of two forms. An undecoded action has `unresolved`. The
destination of the action names its action type, and the action type chooses the
layout of the data.

A secret action has a PIN digit as its function id. [Masking](#masking) tells
how the graph masks it.

#### Decoded action

| Path                                  | Type                        | Masked | Meaning                                                                                         |
| ------------------------------------- | --------------------------- | ------ | ----------------------------------------------------------------------------------------------- |
| `conditions[].action.dispatch_type`   | `string`                    | no     | The name from the catalogue of the action type that chose the layout.                           |
| `conditions[].action.type`            | `string`                    | no     | The action type that the layout gives. It can differ from `dispatch_type`.                      |
| `conditions[].action.layout`          | `string`                    | no     | The key of the layout that decoded the action.                                                  |
| `conditions[].action.function_id`     | `string`, `integer`         | yes    | The function id.                                                                                |
| `conditions[].action.function`        | `string`, `null`            | yes    | The label of the function from the catalogue, or null.                                          |
| `conditions[].action.sub_function_id` | `string`, `integer`, `null` | yes    | The sub-function id, or null when the layout has none.                                          |
| `conditions[].action.sub_function`    | `string`, `null`            | yes    | The name of the sub-function from the catalogue, or null.                                       |
| `conditions[].action.targets`         | `array`                     | no     | The leaves and the groups that the action acts on, in the order of the layout.                  |
| `conditions[].action.params`          | `integer`, `number`         | no     | An open map. Each key is the name of a number in the layout.                                    |
| `conditions[].action.arrays`          | `string`, `array`           | yes    | An open map. Each key is the name of a byte array in the layout, and its value lists the bytes. |
| `conditions[].action.extra`           | `string`, `array`           | yes    | The data bytes past the end of the layout.                                                      |
| `conditions[].action.extra[]`         | `integer`                   | no     | One byte.                                                                                       |
| `conditions[].action.event`           | `integer`, `null`           | no     | The event number that the action fires, or null.                                                |
| `conditions[].action.unverified`      | `boolean`                   | no     | True unless a capture from a live installation proved the layout.                               |
| `conditions[].action.rewrite_gate`    | `string`, `boolean`         | yes    | True when the action passes the gate of Designer's rewrite check.                               |
| `conditions[].action.rewrite`         | `string`, `boolean`         | yes    | True when the gate passes and the sub-function is a rewrite.                                    |

#### Undecoded action

| Path                                | Type              | Masked | Meaning                                                                 |
| ----------------------------------- | ----------------- | ------ | ----------------------------------------------------------------------- |
| `conditions[].action.dispatch_type` | `string`, `null`  | no     | The action type that the destination names, or null when none names it. |
| `conditions[].action.unresolved`    | `boolean`         | no     | Always true.                                                            |
| `conditions[].action.reason`        | `string`          | no     | Why the decoder cannot decode the action.                               |
| `conditions[].action.data`          | `string`, `array` | yes    | Each data byte of the action.                                           |
| `conditions[].action.data[]`        | `integer`         | no     | One byte.                                                               |

#### Leaf target

| Path                                 | Type     | Masked | Meaning                     |
| ------------------------------------ | -------- | ------ | --------------------------- |
| `conditions[].action.targets[].leaf` | `string` | no     | The leaf key of the target. |

#### Group target

| Path                                  | Type      | Masked | Meaning                                            |
| ------------------------------------- | --------- | ------ | -------------------------------------------------- |
| `conditions[].action.targets[].group` | `integer` | no     | The group number, as the module counts its groups. |

### Events

| Path                   | Type              | Masked | Meaning                                                                         |
| ---------------------- | ----------------- | ------ | ------------------------------------------------------------------------------- |
| `events.*.fired_by`    | `array`           | no     | The conditions whose action fires the number.                                   |
| `events.*.fired_by[]`  | `string`          | no     | The ref of one condition, in condition order.                                   |
| `events.*.heard_by`    | `array`           | no     | The conditions whose event trigger hears the number.                            |
| `events.*.heard_by[]`  | `string`          | no     | The ref of one condition, in condition order.                                   |
| `events.*.integration` | `integer`, `null` | no     | The id of the first integration with an event trigger and this number, or null. |

### Orphan descriptions

A description row is an orphan when no decoded condition has its key. A row
whose key a later row repeats is shadowed, and it is in this list too.

| Path                                | Type             | Masked | Meaning                                 |
| ----------------------------------- | ---------------- | ------ | --------------------------------------- |
| `orphan_descriptions[].key`         | `string`         | yes    | The key of the row.                     |
| `orphan_descriptions[].created`     | `string`, `null` | yes    | The creation time of the row, or null.  |
| `orphan_descriptions[].description` | `string`, `null` | no     | The description of the row, or null.    |
| `orphan_descriptions[].shadowed`    | `boolean`        | no     | True when a later row has the same key. |

A row of a condition that the decoder cannot read is also an orphan.

### Integrations

Each row of the integration table gives one entry. A row gives an unsupported
entry instead when a field has the wrong type, or when an earlier entry has its
id.

| Path                            | Type                          | Masked | Meaning                                                                                             |
| ------------------------------- | ----------------------------- | ------ | --------------------------------------------------------------------------------------------------- |
| `integrations[].id`             | `integer`                     | no     | The id of the row.                                                                                  |
| `integrations[].kind`           | `string`                      | no     | The name of the action from the integration table.                                                  |
| `integrations[].trigger`        | `object`                      | no     | What starts the integration.                                                                        |
| `integrations[].trigger.kind`   | `string`                      | no     | `event`, `flag_rising`, `flag_falling`, `detached` or `unknown`.                                    |
| `integrations[].trigger.number` | `integer`                     | no     | The event number or the flag number.                                                                |
| `integrations[].fields`         | `string`, `integer`, `number` | yes    | An open map. Each key is a field of the kind. [Integration fields](#integration-fields) lists them. |
| `integrations[].fired_by`       | `array`                       | no     | For an event trigger, the conditions whose action fires its number. Else empty.                     |
| `integrations[].fired_by[]`     | `string`                      | no     | The ref of one condition, in condition order.                                                       |

An `event` integration starts when its event number fires. A `flag_rising` or
`flag_falling` integration starts when its flag rises or falls. A `detached`
integration has no trigger. `unknown` is any other trigger. `fired_by` includes
disabled conditions.

### Scenes

Each row of the scene table gives one entry. A row gives an unsupported entry
instead when a field has the wrong type, or when an earlier entry has its id.

| Path                 | Type              | Masked | Meaning                                                                                           |
| -------------------- | ----------------- | ------ | ------------------------------------------------------------------------------------------------- |
| `scenes[].id`        | `integer`         | no     | The id of the scene.                                                                              |
| `scenes[].name`      | `string`          | no     | The name of the scene.                                                                            |
| `scenes[].ident`     | `string`, `null`  | no     | The ident of the scene, or null when it is empty.                                                 |
| `scenes[].active`    | `boolean`, `null` | no     | False when the stored value is 0 or false, true for another value, or null when the row has none. |
| `scenes[].room`      | `integer`, `null` | no     | The id of the room of the scene, or null for no room.                                             |
| `scenes[].position`  | `integer`         | no     | The position of the scene in its list.                                                            |
| `scenes[].actions`   | `array`           | no     | The actions of the scene, in order.                                                               |
| `scenes[].schedules` | `string`, `array` | yes    | The schedules of the scene.                                                                       |

A scene action is a string of the form `set/<object id>/<verb>/<arg>/...`. An
action of this form gives a scene action. Its object id must be decimal digits,
and its verb must not be empty. Any other action keeps its text in an unparsed
scene action.

#### Scene action

| Path                        | Type                        | Masked | Meaning                                                                 |
| --------------------------- | --------------------------- | ------ | ----------------------------------------------------------------------- |
| `scenes[].actions[].object` | `string`                    | no     | The object id, as a decimal string without leading zeros.               |
| `scenes[].actions[].verb`   | `string`                    | yes    | The verb.                                                               |
| `scenes[].actions[].args`   | `array`                     | no     | The args of the verb, in order.                                         |
| `scenes[].actions[].args[]` | `string`, `integer`         | yes    | One arg. [Scene actions](#scene-actions) tells which args are integers. |
| `scenes[].actions[].delay`  | `integer`, `number`, `null` | no     | The stored delay, or null. The graph gives no unit for it.              |

#### Unparsed scene action

| Path                            | Type      | Masked | Meaning                        |
| ------------------------------- | --------- | ------ | ------------------------------ |
| `scenes[].actions[].unresolved` | `boolean` | no     | Always true.                   |
| `scenes[].actions[].reason`     | `string`  | no     | Why the action does not parse. |
| `scenes[].actions[].action`     | `string`  | yes    | The text of the action.        |

#### Scene schedule

| Path                          | Type                        | Masked | Meaning                     |
| ----------------------------- | --------------------------- | ------ | --------------------------- |
| `scenes[].schedules[].day`    | `integer`, `number`, `null` | no     | The stored day, or null.    |
| `scenes[].schedules[].hour`   | `integer`, `number`, `null` | no     | The stored hour, or null.   |
| `scenes[].schedules[].minute` | `integer`, `number`, `null` | no     | The stored minute, or null. |
| `scenes[].schedules[].action` | `integer`, `number`, `null` | no     | The stored action, or null. |

A schedule holds only these four keys.

### Unsupported entries

The decoder reads every part of the snapshot that it can. Each part that it
cannot read gives one unsupported entry, and the decoder goes on.

| Path                    | Type              | Masked | Meaning                                                   |
| ----------------------- | ----------------- | ------ | --------------------------------------------------------- |
| `unsupported[].module`  | `string`, `null`  | no     | The ref of the module, or null.                           |
| `unsupported[].ordinal` | `integer`, `null` | no     | The ordinal of the record, or null.                       |
| `unsupported[].offset`  | `integer`, `null` | no     | The byte offset in the conditions of the module, or null. |
| `unsupported[].reason`  | `string`          | no     | Why the decoder cannot read the part.                     |

The entries follow the device list, with each module before its records. The
entries for the objects, the data rows, the integration rows and the scene rows
follow, in this order.

## Masking

By default, the graph masks each value that can hold a secret or show when an
installer edited the logic. To write these values verbatim, give `--reveal`, or
call `decode()` with `reveal=True`. A revealed graph holds the integration
secrets, so keep it private. The `revealed` key tells if a graph is revealed.

A masked value reads in one of these forms:

| Form            | Meaning                                                                           |
| --------------- | --------------------------------------------------------------------------------- |
| `***`           | A masked number, rewrite flag, description key, PIN digit field or alarm PIN arg. |
| `null`          | The masked `record` of a condition.                                               |
| `*** (N chars)` | A masked string of N Unicode code points.                                         |
| `*** (N items)` | A masked list of N items.                                                         |

The graph masks these values:

- `snapshot.captured_at` reads `*** (N chars)`.
- The `key` of each condition and each orphan description reads `***`.
- Each `created` time reads `*** (N chars)`.
- The `record` of each condition reads null.
- An object `leaf` that is not a leaf key reads `*** (N chars)`.
- Each value of `arrays`, each `extra` and the `data` of an undecoded action
  read `*** (N items)`.
- A secret action has `function_id`, `function`, `sub_function`, `rewrite_gate`
  and `rewrite` as `***`, also when a value is null. Its `sub_function_id` is
  `***`, or null when the layout has none.
- The fields of the integrations read as
  [Integration fields](#integration-fields) gives.
- The verbs and args of the scene actions read as
  [Scene actions](#scene-actions) gives.
- The `action` of an unparsed scene action reads `*** (N chars)`.
- Each `schedules` list reads `*** (N items)`.

The graph does not mask names, descriptions, group names, CAN names or scene
selectors, because the analysis needs them. Before you publish a graph, remove
these values.

### Integration fields

The fields of an integration depend on its kind.

| Field        | Integrations                                                     | Masked form                                                                            |
| ------------ | ---------------------------------------------------------------- | -------------------------------------------------------------------------------------- |
| `url`        | A URL call                                                       | The URL form below.                                                                    |
| `command`    | A shell command                                                  | `*** (N chars)`                                                                        |
| `selector`   | A scene run, undo or stop                                        | Kept.                                                                                  |
| `mode`       | A scene run, undo or stop                                        | Kept.                                                                                  |
| `bridge_ip`  | A lock action                                                    | `*** (N chars)`                                                                        |
| `device_id`  | A lock action                                                    | `***`                                                                                  |
| `token`      | A lock action                                                    | `*** (N chars)`                                                                        |
| `speaker_ip` | A speaker action                                                 | `*** (N chars)`                                                                        |
| `step`       | A speaker volume change, or an internet radio volume step        | Kept.                                                                                  |
| `favorite`   | A speaker favorite                                               | `*** (N chars)`                                                                        |
| `radio`      | An internet radio action                                         | Kept when it is a run of the digits 0 to 9, else `*** (N chars)`.                      |
| `preset`     | An internet radio preset                                         | Kept.                                                                                  |
| `volume`     | An internet radio volume, or text to speech                      | Kept.                                                                                  |
| `outputs`    | Text to speech                                                   | Kept when it is decimal numbers split by commas, with no spaces, else `*** (N chars)`. |
| `text`       | Text to speech                                                   | `*** (N chars)`                                                                        |
| `payload`    | A message, a push notification, a call or a two-way text message | `*** (N chars)`                                                                        |
| `legacy`     | A message, a push notification, a call or a two-way text message | `*** (N chars)`                                                                        |

The `mode` of a scene integration is `name_contains`, `ident` or `exact_name`.
For another stored value, it is that number.

An integration of another kind writes three columns of its row into `fields`,
under their own names. These columns are `ipAddr` and `value1`, which are
strings, and `wartosc`, which is a number. [protocol.md](protocol.md) lists the
columns of the integration table. When masked, `ipAddr` and `value1` read
`*** (N chars)`, and `wartosc` reads `***`.

A detached integration is masked as the others are.

A `url` keeps its scheme, its host and its port. User information reads `***@`.
When anything follows the authority, the URL ends with `/***`. For example,
`http://user:secret@cam.example.com:8080/snap?x=1` reads
`http://***@cam.example.com:8080/***`. The host is in lower case.

The authority is the part of a URL between `//` and the path. A `url` reads
`*** (N chars)` whole in these cases:

- The parser refuses it, or it has no scheme or no host.
- Its authority has a `%`.
- Its host or its port has a character outside ASCII.
- It has an `@` after the authority.
- It has a backslash, a whitespace character or a character that is not
  printable, at any position.
- Its host is not a DNS name of letters, digits, dots and hyphens. An IPv6
  address in brackets is the one exception.

### Scene actions

The verb of a scene action tells how the graph writes its args.

| Verbs                                                                                                                                                                                                                             | Args                                                                                                                              |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| `turnOn`, `turnOff`, `open`, `close`, `stop`, `switch`, `setValue`, `setColor`, `setColorW`, `setColors`, `setColorRF`, `setRollerPos`, `setVolume`, `setInput`, `setSeek`, `setVirtualTemp`, `setVirtualValue`, `setTemperature` | An arg of decimal digits, with an optional `-`, is an integer. Another arg is a string, and it reads `*** (N chars)` when masked. |
| `arm`, `disarm`                                                                                                                                                                                                                   | Each arg is an alarm PIN. It is a string, and it reads `***` when masked.                                                         |
| `setText`, `setHeatingMode`                                                                                                                                                                                                       | Each arg is a string, and it reads `*** (N chars)` when masked.                                                                   |
| Another verb                                                                                                                                                                                                                      | Each arg is a string. When masked, the verb and each arg read `*** (N chars)`.                                                    |

A decimal arg that is too long to convert stays a string.

## The findings

`logic check`, `logic analyze` and `dump_findings()` write the findings as JSON
in UTF-8. Its format is `ampio-logic-findings/1`, in the `schema` key. The
checks read only the graph. A finding does not change the exit code of a
command.

### The findings document

| Key                     | Type      | Meaning                                                                 |
| ----------------------- | --------- | ----------------------------------------------------------------------- |
| `schema`                | `string`  | Always `ampio-logic-findings/1`.                                        |
| `library`               | `string`  | The version of the library that checked the graph.                      |
| `graph`                 | `object`  | Facts about the checked graph.                                          |
| `graph.revealed`        | `boolean` | True when the checked graph was revealed.                               |
| `findings`              | `array`   | The findings, sorted.                                                   |
| `findings[].code`       | `string`  | The finding code.                                                       |
| `findings[].severity`   | `string`  | `error`, `warning` or `info`.                                           |
| `findings[].subjects`   | `array`   | The refs that the finding is about.                                     |
| `findings[].subjects[]` | `string`  | One ref.                                                                |
| `findings[].message`    | `string`  | One English sentence about the finding. It names only refs and numbers. |
| `findings[].designer`   | `boolean` | True when the rule of the code is exactly Designer's rule.              |

For example:

```json
{
  "schema": "ampio-logic-findings/1",
  "library": "0.81.0",
  "graph": { "revealed": false },
  "findings": [
    {
      "code": "disabled",
      "severity": "info",
      "subjects": ["0xC0DE#3"],
      "message": "The condition is disabled.",
      "designer": false
    }
  ]
}
```

The findings are sorted by severity, with `error` first and `info` last.
Findings of one severity are sorted by code, and then by their first subject. A
finding without a subject sorts as an empty subject.

Subjects compare in natural order. The order splits a subject into number runs
and text runs. A number run is a run of the digits 0 to 9, or `0x` and
upper-case hex digits. Two number runs compare by the count of their digits
without leading zeros, and then by those digits. Text runs compare as text. When
two subjects are equal in this order, they compare as plain text.

The findings of a masked graph and of its revealed graph are the same, except
for `rewrite-conflict`. In a masked graph, the rewrite flags of a secret action
read `***`, and the check counts them as false.

### Finding codes

| Code                    | Severity  | Designer | Subjects                                       | Rule                                                                                                                                                                                           |
| ----------------------- | --------- | -------- | ---------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `dangling-link`         | `error`   | no       | The condition                                  | The link names an index past the end of the link table of the module.                                                                                                                          |
| `infinite-repeat`       | `error`   | yes      | The condition                                  | The action of an enabled condition repeats at a `params.interval_s` above 0. The trigger is an event, or the middle function is one of the four that Designer's check names.                   |
| `mac-collision`         | `error`   | no       | The modules with the user mac                  | More than one device entry has one user mac. A trigger, a link entry or a description key that names this mac is ambiguous.                                                                    |
| `missing-integration`   | `error`   | no       | The enabled conditions that fire the number    | An enabled condition fires an event number of 60000 or more. No integration with an event trigger has this number.                                                                             |
| `same-event`            | `error`   | yes      | Each such condition                            | An enabled condition has an event trigger whose `first_value` equals the `event` of its own action. One finding lists every such condition.                                                    |
| `duplicate`             | `warning` | yes      | The condition, then the first one with its key | The condition has the description key of an earlier condition on its module. Disabled conditions count too.                                                                                    |
| `orphan-integration`    | `warning` | no       | The integration                                | An integration with an event trigger has a number of 60000 or more. No enabled condition fires this number.                                                                                    |
| `rewrite-conflict`      | `warning` | yes      | The conditions that write the target           | Enabled conditions with a broadcast trigger write one target more than once, and at least one write is a rewrite. Only actions that pass the gate count, and all group targets are one target. |
| `scene-unknown-object`  | `warning` | no       | The scene, then each object                    | A scene action names an object that `objects` does not have. The graph lists only the objects that the library admits.                                                                         |
| `unknown-source`        | `warning` | no       | The condition                                  | A broadcast trigger or a link member names a source that no device entry has as its user mac. A trigger with `group` 5 does not count.                                                         |
| `unknown-target`        | `warning` | no       | The condition, then each leaf                  | The action targets a leaf whose `in_tree` is false.                                                                                                                                            |
| `detached-integration`  | `info`    | no       | The integration                                | The integration has no trigger. Designer hides it and can use its id again, but its fields and their secrets stay on the M-SERV.                                                               |
| `disabled`              | `info`    | no       | The condition                                  | The condition is disabled.                                                                                                                                                                     |
| `object-without-module` | `info`    | no       | The object, then its leaf                      | The leaf of the object is in the CAN group, and its entry in `leaves` has no module.                                                                                                           |
| `orphan-description`    | `info`    | no       | None                                           | `orphan_descriptions` is not empty. One finding gives the count of its rows.                                                                                                                   |
| `unfired-event`         | `info`    | no       | The conditions that hear the number            | A condition hears an event number that no condition fires. The app or `/api` can still fire it.                                                                                                |
| `unheard-event`         | `info`    | no       | The enabled conditions that fire the number    | An enabled condition fires an event number below 60000. No condition hears it, and no integration with an event trigger has this number.                                                       |
| `unresolved`            | `info`    | no       | The condition                                  | A predicate, a link member, the event trigger or the action is unresolved. A raw predicate with `in_tree` false also counts.                                                                   |
| `unsupported-module`    | `info`    | no       | The module of the entry, or none               | One finding for each unsupported entry of the graph.                                                                                                                                           |
