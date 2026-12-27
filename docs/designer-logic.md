# Designer logic

An installer builds the logic of an Ampio installation in Ampio Designer. The
library reads this logic from the M-SERV and decodes it into one JSON document,
the logic graph. It then checks the graph and writes the findings.

This page describes what the library reads, the snapshot, the graph, the masking
and the findings. It also tells where the graph differs from Designer's view,
and what the decoder does not decode. [command-line.md](command-line.md)
describes the commands that write these documents.
[logic-changes.md](logic-changes.md) describes how to plan and write a change of
the rules.

## What the library reads

The library reads the logic, and it can plan and write a change to it. See
[logic-changes.md](logic-changes.md). The calls and commands on this page only
read. They do not write the logic, and they do not send a frame to a module.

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

If the bundle changes shape, this release can fail to extract its catalogue, or
the catalogue can lack a name that the decoder uses. The command then stops with
exit code `3`. A later release can read the changed bundle. The snapshot keeps
the replies as the M-SERV sent them, so a later release can decode an old
snapshot again.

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

| Key                       | Type      | Null | Meaning                                                                                                                                  |
| ------------------------- | --------- | ---- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `format`                  | `string`  | no   | Always `ampio-logic-snapshot/1`.                                                                                                         |
| `captured_at`             | `string`  | no   | The capture time in UTC.                                                                                                                 |
| `library`                 | `string`  | no   | The version of the library that made the capture.                                                                                        |
| `server_version`          | `string`  | yes  | The software version of the M-SERV, or null when the capturing client did not have it.                                                   |
| `bundle`                  | `object`  | yes  | The web bundle of the capture, or null when the capture did not download the bundle.                                                     |
| `bundle.asset`            | `string`  | no   | The file name of the bundle, `index-<hash>.js`.                                                                                          |
| `bundle.sha256`           | `string`  | no   | The SHA-256 hash of the bundle, as 64 lower-case hex digits.                                                                             |
| `replies`                 | `object`  | no   | The four replies that hold the logic, as the M-SERV sent them.                                                                           |
| `replies.device_list`     | `object`  | no   | The device list. It holds the conditions, the link table and the descriptions of each module.                                            |
| `replies.data`            | `object`  | no   | The Designer data table. It holds the condition descriptions and the group names.                                                        |
| `replies.flag_conditions` | `object`  | no   | The integration table.                                                                                                                   |
| `replies.scenes`          | `object`  | no   | The scene table.                                                                                                                         |
| `objects`                 | `array`   | no   | The objects that the capturing client admitted. A capture writes them in ascending id order. The writer keeps the order of the snapshot. |
| `objects[].id`            | `integer` | no   | The object id.                                                                                                                           |
| `objects[].name`          | `string`  | yes  | The object name, or null.                                                                                                                |
| `objects[].kind`          | `string`  | no   | The object type, as the M-SERV object table gives it.                                                                                    |
| `objects[].leaf`          | `string`  | no   | The leaf key of the output that the object drives.                                                                                       |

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
| `snapshot.captured_at`    | `string`         | yes    | The capture time of the snapshot in UTC, in the form `YYYY-MM-DDTHH:MM:SSZ`.                                |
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

| Path                                      | Type                | Masked | Meaning                                                                                                                                              |
| ----------------------------------------- | ------------------- | ------ | ---------------------------------------------------------------------------------------------------------------------------------------------------- |
| `conditions[].trigger.predicates[].leaf`  | `string`            | no     | The leaf key.                                                                                                                                        |
| `conditions[].trigger.predicates[].op`    | `string`            | no     | The name of the operator.                                                                                                                            |
| `conditions[].trigger.predicates[].value` | `integer`, `number` | no     | The value that the leaf compares with, converted to the unit of the leaf. A block keeps its raw value, but its `unit` is still the unit of the leaf. |
| `conditions[].trigger.predicates[].unit`  | `string`, `null`    | no     | The unit of the leaf, or null.                                                                                                                       |
| `conditions[].trigger.predicates[].term`  | `integer`, `null`   | no     | The index of the term in `terms`, or null for a block.                                                                                               |
| `conditions[].trigger.predicates[].via`   | `string`            | no     | Where the decoder found the layout.                                                                                                                  |
| `conditions[].trigger.predicates[].byte`  | `integer`, `null`   | no     | The byte that the state reads, or null for a block.                                                                                                  |
| `conditions[].trigger.predicates[].bit`   | `integer`, `null`   | no     | The first bit of the io in that byte, or null for a value or a block.                                                                                |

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

The table below gives the label that Designer shows for each middle function.
The column "When the action runs" comes from
[Ampio's knowledge base](https://help.ampio.com/en/installer-tutorials/installer-kit-basic-information-and-configuration/).
The module evaluates the middle function, so the decoder does not check these
rules. The column "Fills" names the fields that the function gives a value.

| Function             | Label in Designer             | When the action runs                                                                                           | Fills             |
| -------------------- | ----------------------------- | -------------------------------------------------------------------------------------------------------------- | ----------------- |
| `simple`             | Simple                        | When the condition becomes true.                                                                               | nothing           |
| `aboveTime`          | Duration measurement          | Only after the condition stays true for `time_s`.                                                              | `time_s`          |
| `counter`            | Count occurences              | For a multiple press. Designer counts the occurrences of the condition, up to 255.                             | `time_s`, `count` |
| `differentPrevState` | Condition changed             | The knowledge base gives no rule.                                                                              | nothing           |
| `negation`           | Negation                      | When the condition becomes false.                                                                              | nothing           |
| `belowTime`          | Maximum impulse time          | For a short press, when the condition stays true for less than `time_s`.                                       | `time_s`          |
| `event`              | None                          | The knowledge base gives no rule.                                                                              | nothing           |
| `eventCnt`           | None                          | The knowledge base gives no rule. Designer does not offer this function, and it shows the condition as Simple. | nothing           |
| `aboveTimeLong`      | Duration measurement          | As for `aboveTime`. Designer writes this form when the time is more than 25.5 seconds.                         | `time_s`          |
| `differentPrev`      | Compare with the previous one | The knowledge base gives no rule.                                                                              | nothing           |
| `unknown_<n>`        | None                          | The knowledge base gives no rule. Designer shows the condition as Simple.                                      | nothing           |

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

| Path                                  | Type                        | Masked | Meaning                                                                                                  |
| ------------------------------------- | --------------------------- | ------ | -------------------------------------------------------------------------------------------------------- |
| `conditions[].action.dispatch_type`   | `string`                    | no     | The name from the catalogue of the action type that chose the layout.                                    |
| `conditions[].action.type`            | `string`                    | no     | The action type that the layout gives. It can differ from `dispatch_type`.                               |
| `conditions[].action.layout`          | `string`                    | no     | The key of the layout that decoded the action.                                                           |
| `conditions[].action.function_id`     | `string`, `integer`         | yes    | The function id.                                                                                         |
| `conditions[].action.function`        | `string`, `null`            | yes    | The label of the function from the catalogue, or null.                                                   |
| `conditions[].action.sub_function_id` | `string`, `integer`, `null` | yes    | The sub-function id, or null when the layout has none.                                                   |
| `conditions[].action.sub_function`    | `string`, `null`            | yes    | The name of the sub-function from the catalogue, or null.                                                |
| `conditions[].action.targets`         | `array`                     | no     | The leaves and the groups that the action acts on, in the order of the layout.                           |
| `conditions[].action.params`          | `integer`, `number`         | no     | An open map. Each key is the name of a number in the layout.                                             |
| `conditions[].action.arrays`          | `string`, `array`           | yes    | An open map. Each key is the name of a byte array in the layout, and its value lists the bytes.          |
| `conditions[].action.extra`           | `string`, `array`           | yes    | The data bytes past the end of the layout.                                                               |
| `conditions[].action.extra[]`         | `integer`                   | no     | One byte.                                                                                                |
| `conditions[].action.event`           | `integer`, `null`           | no     | The event number that the action fires, or null.                                                         |
| `conditions[].action.unverified`      | `boolean`                   | no     | False when the release holds the layout as proven. [Unverified layouts](#unverified-layouts) tells more. |
| `conditions[].action.rewrite_gate`    | `string`, `boolean`         | yes    | True when the action passes the gate of Designer's rewrite check.                                        |
| `conditions[].action.rewrite`         | `string`, `boolean`         | yes    | True when the gate passes and the sub-function is a rewrite.                                             |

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

| Path                                  | Type      | Masked | Meaning                                   |
| ------------------------------------- | --------- | ------ | ----------------------------------------- |
| `conditions[].action.targets[].group` | `integer` | no     | The group number as the record stores it. |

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
entry instead when a field has the wrong type, or when an earlier integration
has its id.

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
instead when a field has the wrong type, or when an earlier scene has its id.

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

The graph does not mask names, descriptions, group names, CAN names, scene
selectors or scene idents, because the analysis needs them. A masked `url` also
keeps its host and its port. Before you publish a graph, remove these values.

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

## Where the graph differs from Designer's view

Designer's view and the decoder read the same records. The decoder reads each
record by the layouts that it picks:

- The broadcast type of a trigger picks a layout from the catalogue or from the
  map of the module. `via` tells which.
- The action type of the destination, the function number and a selector byte
  pick the layout of an action. For a thermostat action, the type of the module
  that holds the condition also picks it. For some other action types, the
  special function that the destination names also picks it. The release holds
  these layouts in the form that Designer writes.

An action layout is unverified unless the release holds it as proven.
[Unverified layouts](#unverified-layouts) tells more. Where Designer's view
reads a record in another way, the graph can differ from it. This section lists
these differences.

### Trigger departures

The decoder reads each term on the layout of its broadcast type. When a term
does not convert exactly to leaf states, the graph keeps it as a raw predicate.
A term that the decoder cannot place gives an unresolved predicate with the
reason. Designer's view can instead drop the term, change its operator or name
another leaf.

A term on one-bit or two-bit ios splits exactly when all of these hold:

- Each set bit of the value is inside the mask.
- The mask covers one or more ios, and it covers each of them whole.
- On one io, the operator is equal or not equal. On more ios, `combine` is `and`
  with equal, or `or` with not equal.

A predicate on a one-bit io then tests equal with 0 or 1. A predicate on a
two-bit io keeps the operator of the term.

| Case                                                                                                                                | Designer's view                                                                                                                                         | The graph                                                                                                                                    |
| ----------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| An io on a layout with an io offset, for example a warm-white channel, a typed-value block, a gesture or a remote button            | Counts the io from 0 on some layouts.                                                                                                                   | Adds the io offset of the layout. A layout with two halves counts each half from io 0, as Designer's view does.                              |
| A term on a one-bit layout with a start byte, or a link entry on a one-bit layout with an io offset                                 | Counts from byte 2, and a link entry adds no io offset.                                                                                                 | Counts from the start byte of the layout, and adds its io offset.                                                                            |
| A broadcast type from 240 to 255, which belongs to protocol 25                                                                      | Reads its layout, and can drop an offset.                                                                                                               | One unresolved predicate. The decoder does not read protocol-25 layouts.                                                                     |
| A broadcast type without a layout, or a layout whose function has no trigger type, or a trigger type that the decoder does not read | Gives no state, with a warning. One such trigger type reads as one bit per io from byte 4.                                                              | One unresolved predicate with the reason.                                                                                                    |
| A term that the decoder cannot place, for example on a clock, a thermostat or an amplifier                                          | Drops the term, with a warning at most.                                                                                                                 | An unresolved predicate with the reason, the index of the term and its byte.                                                                 |
| A term on the diagnostics of a module, on a byte other than 2 or 3                                                                  | A state of sub-function 0 with the value 0.                                                                                                             | An unresolved predicate.                                                                                                                     |
| A gesture trigger without a term                                                                                                    | Fails, and loses every condition of the module.                                                                                                         | No predicates.                                                                                                                               |
| A gesture trigger with more than one term                                                                                           | Reads only the first term, on any byte.                                                                                                                 | Reads each term on byte 2. A term on another byte gives an unresolved predicate.                                                             |
| A term on the screen and input bits of a panel                                                                                      | Reads the inputs from byte 2 only. For the screens, it reads only the first set bit of the value and ignores the mask.                                  | Reads the inputs from bytes 2 to 4 and the screens from bytes 5 to 7. It splits each term as above.                                          |
| A screen-number term that tests no single screen, for example with another operator than equal or not equal                         | Names the screen leaf with the value 0.                                                                                                                 | An unresolved predicate.                                                                                                                     |
| A 2-byte term on a layout with one or two bits per io                                                                               | Ignores the mask bits 8 to 15.                                                                                                                          | Reads the mask bits 8 to 15 as the ios of the next byte.                                                                                     |
| A term on one-bit ios that does not split exactly                                                                                   | Splits it by bit, drops it, or reads it as not equal. A mask of 0 gives no state.                                                                       | One raw predicate with the operator, the mask and the value. A mask of 0 also gives a raw predicate.                                         |
| A term on one io, with not equal when `combine` is `and`, or with equal when it is `or`                                             | The same predicate as the graph for a one-bit io. For a two-bit io, it keeps the value and drops not equal.                                             | One predicate. A two-bit io keeps the operator.                                                                                              |
| A term on the movement or the lock of a roller, with another operator than equal                                                    | Keeps the value and drops the operator. The operator greater reads as the value 3.                                                                      | A term that splits exactly keeps its operator. Any other term gives a raw predicate.                                                         |
| A value term with a mask of 0 or a partial mask                                                                                     | Reads a mask of 0 as any on some values, and ignores other masks.                                                                                       | The operator any gives a predicate with any mask. Another operator needs a mask over the whole value, else the term gives a raw predicate.   |
| A value term with an unknown operator                                                                                               | Converts the value and shows an unknown operator.                                                                                                       | A raw predicate.                                                                                                                             |
| A 2-byte value term that is signed where the value is unsigned, or the opposite                                                     | Scales the value of the term as the record stores it.                                                                                                   | Equal and not equal read the 16 bits with the sign of the value, then scale them. An operator such as less gives a raw predicate.            |
| A term on a clock or thermostat field, with another operator than equal or not equal, or a value bit outside the field              | Converts the value with any operator. A flag reads 1 for any value other than 0.                                                                        | Converts only an equal or not-equal term inside the field, and shifts the value down to the field. Any other term gives a raw predicate.     |
| A 2-byte value term on an odd byte                                                                                                  | A fractional io.                                                                                                                                        | An unresolved predicate. A 2-byte value starts at byte 2, 4 or 6.                                                                            |
| A value term whose width does not match the value                                                                                   | Converts the value as if the width matched.                                                                                                             | An unresolved predicate. A term on a field is checked by its mask.                                                                           |
| An io at or past the io offset plus the io count of its layout                                                                      | Names the leaf of that io, which can be a leaf of another layout.                                                                                       | An unresolved predicate or link member. The screens and inputs of a panel, the buttons of a remote and the blocks have no such limit.        |
| A record whose broadcast function does not match its layout, for example a broadcast function from 0 to 5 on a typed-value layout   | Gives no state, reads the bits of another layout, or names a leaf from the block.                                                                       | One unresolved predicate for the whole record.                                                                                               |
| The unit of a light level                                                                                                           | V                                                                                                                                                       | lux                                                                                                                                          |
| An event trigger                                                                                                                    | The value of the first term, for any byte, mask, operator and other terms. A trigger without a term shows -1. A signed term can show a negative number. | An event number only for one equal term on the 16 bits from byte 2, read unsigned. Any other record has no event number.                     |
| A link entry whose source no device entry has as its user mac                                                                       | Reads the map of the module whose factory mac is the address.                                                                                           | Does not look in a module map, so `via` is not `module`. `known_source` is false.                                                            |
| A link table that is not a whole number of entries                                                                                  | Drops the table, so no link of the module names a leaf.                                                                                                 | Reads each whole entry at its index. An index past them dangles.                                                                             |
| A link index after an entry that names no leaf                                                                                      | Skips that entry, so the later indexes shift.                                                                                                           | Reads the table as it is stored.                                                                                                             |
| A trigger or a link on a module whose map the decoder cannot build                                                                  | Stops loading at that module, so the later modules are unknown.                                                                                         | Uses a fixed layout where one exists. Else, an unresolved predicate or link member with a reason that holds the `map_refusal` of the module. |

### Action departures

Designer's view and the form that Designer writes can read the bytes of one
action in different ways. The decoder reads the bytes in the form that Designer
writes. Designer's view can then show other values or other targets.

An action that the decoder cannot read is undecoded, and its `data` keeps every
byte. This occurs when the data is too short for the layout. It also occurs when
the function number or a selector byte names no layout. The function number is
the low 4 bits of the first byte of the action head. For such an action,
Designer's view can show a part of its values, 0 for a missing value, or the
function -1. It can also ignore the function number and read the data.
[Undecoded action reasons](#undecoded-action-reasons) gives each reason.

A target mask without a fixed width takes the bytes that the fixed fields after
it leave. A mask without bytes gives no target. Designer's view can read a mask
of one byte, or a width from the module type. It then reads the later fields
from other bytes. A target can be past the output count of the module. The
`unknown-target` finding reports a target outside the leaf tree.

The bytes past the end of the layout stay in `extra`. Designer's view ignores
these bytes, except in two cases of the table below:

- A frame or a payload after a length byte. Designer's view shows these bytes as
  a part of the frame.
- An action that sets a value from a source, with a selector byte other than 0
  or 1. Designer's view reads targets from these bytes.

The graph gives the values of the stored bytes. When Designer writes a condition
again, it can change these bytes. For example, Designer can:

- write a time or a value one unit lower
- clamp a level, or build an address or a length byte again
- write 0 or a fixed value to a byte that it does not show
- write a target mask in another width
- drop the bytes past the layout
- write another destination or function number
- drop a condition that it cannot write, for example a condition without a
  target

The graph does not show these changes.

| Case                                                                              | Designer's view                                                                                                                        | The graph                                                                                                                                                                                                                 |
| --------------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| A group target                                                                    | The group number plus 1, and a target leaf that no module holds.                                                                       | The group number as the record stores it, 1 lower than in Designer's view.                                                                                                                                                |
| The `source_value_number` param of an action that sets a value from a source      | The stored byte minus 1 when the byte is from 2 to 7, else 0. For an 8-bit value action with the selector byte 1, the range is 2 to 8. | The stored byte.                                                                                                                                                                                                          |
| A color                                                                           | One 24-bit number.                                                                                                                     | Separate params for red, green and blue, and for white where the layout has it.                                                                                                                                           |
| The color of a backlight or a status light for sub-function 0                     | Hides the color, or does not read its bytes.                                                                                           | The color from the data.                                                                                                                                                                                                  |
| A KNX datapoint                                                                   | One signed 32-bit number. It is negative when the main number is 0x8000 or more.                                                       | Two unsigned params, `datapoint_main` and `datapoint_sub`.                                                                                                                                                                |
| The zones of a zone line on a panel screen                                        | A list of zone numbers.                                                                                                                | One 32-bit param, `zone_mask`.                                                                                                                                                                                            |
| A frame or a payload after a length byte                                          | Every byte after the length byte.                                                                                                      | The count of bytes that the length byte gives. More bytes stay in `extra`, and fewer bytes leave the action undecoded.                                                                                                    |
| The zone mask of an alarm zone action whose mask has no fixed width               | Only the zones of the two bytes after the selector.                                                                                    | A mask over every byte after the selector.                                                                                                                                                                                |
| The `speed_up` and `speed_down` params of a 16-bit value action                   | One byte for each speed, so later fields overlap.                                                                                      | Two bytes for each speed, as Designer writes them.                                                                                                                                                                        |
| A color action with the function id 3                                             | The color from 4 bytes, and no other channels.                                                                                         | A minimum and a maximum for each channel.                                                                                                                                                                                 |
| A thermostat action with the function id 0                                        | Only the first temperature for some sub-functions, and no value for others.                                                            | All four values that Designer writes.                                                                                                                                                                                     |
| An action that sets a value from a source, with a selector byte other than 0 or 1 | Reads targets from the bytes after the selector.                                                                                       | No targets. The bytes after the selector stay in `extra`.                                                                                                                                                                 |
| A color action with the function id 5                                             | Targets only when the first byte is 1.                                                                                                 | Targets for any first byte. The mask starts at the third byte.                                                                                                                                                            |
| The sub-function name                                                             | The name at the sub-function id as a position in the names of the function.                                                            | The function label comes from the catalogue. The sub-function name is the name whose number in the number list of the function is the id, as in Designer's editor. Else, it is the name at the id as a position, or null. |

### Graph departures

| Case                                                                                      | Designer's view                                   | The graph                                                                                                      |
| ----------------------------------------------------------------------------------------- | ------------------------------------------------- | -------------------------------------------------------------------------------------------------------------- |
| A record that Designer's view cannot read, for example an alarm output action of one byte | Fails, and loses every condition of the module.   | An unresolved form or an unsupported entry for that record. The decoder reads the other records of the module. |
| A group without a name row                                                                | A default name.                                   | A null `name`.                                                                                                 |
| A device entry without its condition memory size                                          | Uses 1024.                                        | A null `condition_capacity`.                                                                                   |
| A description row that no condition uses                                                  | Does not show it, and does not delete it.         | An item of `orphan_descriptions`.                                                                              |
| A module without a descriptions field                                                     | Stops loading that module and every later module. | No CAN names for that module. The other modules keep their names.                                              |

## What the decoder does not decode

This section lists the parts of the logic that the decoder does not decode, and
the reasons that the graph gives for them.
[Trigger departures](#trigger-departures) tells when a predicate or a link
member is unresolved. [The catalogue](#the-catalogue) gives the limit of the
catalogue reader.

### The protocol-25 container

A module with protocol 25 or more keeps its conditions in another container. The
decoder does not read this container. Such a module has `decoded` false, and it
gives the unsupported entry `protocol 25 condition container`.

A broadcast type from 240 to 255 belongs to protocol 25. A trigger or a link
entry on such a type gives an unresolved predicate or link member. The action
types of protocol 25 have no parser, so an action of such a type is undecoded.

### Unsupported entry reasons

Each unsupported entry gives one of these reasons. In a reason, `<i>` is a
position from 0, `<n>` is a number, `<id>` is an object id and `<mac>` is a mac.
Another placeholder stands for text.

| Reason                                               | When                                                                                                                                                     |
| ---------------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `device entry <i> is not an object`                  | The entry at position `<i>` of the device list is not a JSON object.                                                                                     |
| `device entry <i> has no factory mac`                | The factory mac of the entry is missing, or it is not an integer of 0 or more.                                                                           |
| `device entry <i> repeats the factory mac <mac>`     | An earlier entry has the same factory mac.                                                                                                               |
| `protocol 25 condition container`                    | The module has protocol 25 or more.                                                                                                                      |
| `the conditions field is missing`                    | The entry has no conditions field.                                                                                                                       |
| `the conditions field is not base64`                 | The conditions are not a base64 string.                                                                                                                  |
| `the linkedConditions field is not base64`           | The link table is not a base64 string. Each link member of the module dangles.                                                                           |
| `the link table is not a whole number of entries`    | The length of the link table is not a multiple of 6 bytes. `links` is null.                                                                              |
| `the descriptions field is not base64`               | The descriptions field is not a base64 string. The module then gives no CAN names.                                                                       |
| `the condition container stops at an invalid record` | A record has no valid action offset, or the conditions end inside the record. The decoder stops at `offset`, and it reads no later record of the module. |
| `short record: <n> bytes`                            | The record has fewer than 3 bytes.                                                                                                                       |
| `no action head: offset <n> in <n> bytes`            | The action offset of the record is at its end.                                                                                                           |
| `trigger past the tail: <field>`                     | The trigger and the middle function do not fit before the action. `<field>` names the part that does not fit.                                            |
| `cut action head`                                    | The record ends after the first byte of a 2-byte action head.                                                                                            |
| `data row <i>: <reason>`                             | The decoder cannot read row `<i>` of the data table. `<reason>` names the field. The row gives no description and no group name.                         |
| `object <id> has a leaf that is not a leaf key`      | The leaf of the object does not have the form of a leaf key. The object stays in `objects`, and it adds no leaf.                                         |
| `integration row <i>: <reason>`                      | Row `<i>` of the integration table has a field of the wrong type, or the id of an earlier integration. It gives no integration.                          |
| `scene row <i>: <reason>`                            | Row `<i>` of the scene table has a field or a list item of the wrong form, or the id of an earlier scene. It gives no scene.                             |

### Undecoded action reasons

An undecoded action gives one of these reasons. In a reason, `<n>` is a number,
`<type>` is the name of an action type and `<layout>` is a layout key.

| Reason                                      | When                                                                                                                                               |
| ------------------------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------------- |
| `no action type for destination <n>`        | The action map of the module and the catalogue name no action type for the destination.                                                            |
| `the holder has no user mac`                | The module that holds the condition has no user mac, so a target has no leaf key.                                                                  |
| `no parser for the action type <type>`      | The decoder has no layouts for the action type. The protocol-25 action types are such types.                                                       |
| `no <type> layout for func <n>`             | The function number names no layout of the action type.                                                                                            |
| `no <type> layout for selector <n>`         | A selector byte of the data names no layout of the action type.                                                                                    |
| `no <type> layout for selector <n>-<n>`     | The two selector bytes of the data name no layout of the action type.                                                                              |
| `no <type> layout for special function <n>` | The action type has layouts for one special function only, and the destination names another.                                                      |
| `data too short for the <layout> layout`    | The data ends before the end of the layout, or before its selector byte. `<layout>` can also name the set of layouts that the selector picks from. |

A reason can hold a selector byte or the function number. These numbers pick the
layout, and the masked graph keeps them.

### Unverified layouts

A decoded action has `unverified`. Each release holds a fixed set of proven
layouts. A layout is proven when a record from a live installation decoded to it
before the release. `unverified` is false for a proven layout and true for every
other layout. The flag does not change with the snapshot. For an unverified
layout, the decoder reads the form that Designer writes, and no live record
confirms it.
