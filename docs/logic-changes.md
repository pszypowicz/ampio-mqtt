# Logic changes

A change file says which Designer rules to add, to edit and to delete.
`ampio-mqtt logic plan` turns the file into a plan and prints a preview of it.
`ampio-mqtt logic apply` writes the plan to the modules, and
`ampio-mqtt logic restore` puts the old rules back.
[designer-logic.md](designer-logic.md) describes how the library reads the rules
that exist. [command-line.md](command-line.md#ampio-mqtt-logic-plan) gives the
flags and the exit codes of the commands.

## Purpose and limits

A change file states the behavior that you want in the terms of the logic graph.
The library compiles each rule to the bytes that a module stores. If it cannot
store a rule exactly as you ask, it refuses the whole change. It gives no plan
and no partial result.

The library keeps these limits, because people live with the rules that it
writes:

- `logic plan` reads files only. It does not connect to the M-SERV, and it does
  not write to a module.
- `logic apply` and `logic restore` write to a module only when you give the id
  that their preview printed.
- A trigger reads the states of one broadcast of one module. A broadcast is a
  group of states that a module sends together in one message. The states of all
  outputs of a module are one example, and the states of all its flags are
  another. No change file can make an event trigger.
- A rule drives the outputs and flags of the module that holds it.
- Each value, time and parameter must be one that a module can store exactly.
  The library does not round.
- Nothing has a default in an action. A rule that you add needs every parameter
  of its action.
- A rule that can start something protected is refused. See
  [Protected rules](#protected-rules).
- A plan can be applied only to a module of type 4 with protocol 23. For another
  module, `logic plan` still prints the preview and gives the reason. The write
  is tested on a module of this kind with board 9. The rules, the links and the
  names are still there after a restart of the module. No test covers a loss of
  power.
- A part of a rule that no table on this page lists cannot be written.

## The steps

1. Capture a snapshot with `ampio-mqtt logic snapshot`.
2. Find the leaves with `ampio-mqtt logic leaves`.
3. Read the rules that exist on these leaves, with `ampio-mqtt logic decode`.
4. Write the change file.
5. Run `logic plan` and read the preview:

   ```sh
   ampio-mqtt logic plan --snapshot snapshot.json --change change.json --out plan.json
   ```

6. Close every Designer page, also on other computers, and keep them closed
   until the run ends. If a command sees an open page, it refuses to write. It
   cannot see a page that has no connection or that answers too late. A page
   that opens after the first write does not stop the run.
7. Run [`logic apply`](command-line.md#ampio-mqtt-logic-apply) without an id. It
   checks that the plan still fits, prints the preview and the plan id, and
   writes nothing. Both commands log in as `admin`. The command line page tells
   [how to give the password](command-line.md#credentials):

   ```sh
   ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups
   ```

8. If the preview says what you want, run the command again with `--confirm` and
   the plan id:

   ```sh
   ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups \
       --confirm 1a2b3c4d
   ```

9. Test the behavior of the changed rules. To go back, use the backup of the run
   with [`logic restore`](command-line.md#ampio-mqtt-logic-restore). See
   [Backup and restore](#backup-and-restore).

A change file refers to rules by their place in one snapshot. After the rules of
a module change, capture a new snapshot before you write the next change file.

## Find the leaves

A leaf is one input, output or value of a module. A change file names it by its
leaf key, for example `leaf_0_c0de_257_2_1`. Do not make a leaf key by hand.
Copy it from the list of leaves:

```sh
ampio-mqtt logic leaves --snapshot snapshot.json --match kitchen --role target
```

The list has the schema `ampio-logic-leaves/1`. The document has the keys
`schema`, `library` (the version that wrote the list), `leaves` and `unread`.
Its `leaves` array has one entry for each leaf of each module, in the order of
the device list. The list holds the leaves that no rule and no object uses too,
for example a free button.

| Key            | Type      | Null | Meaning                                                                             |
| -------------- | --------- | ---- | ----------------------------------------------------------------------------------- |
| `leaf`         | `string`  | no   | The leaf key that a change file names.                                              |
| `module`       | `string`  | no   | The factory mac of the module.                                                      |
| `module_name`  | `string`  | yes  | The name of the module.                                                             |
| `function`     | `string`  | no   | The function of the leaf, in Designer's name.                                       |
| `sub_function` | `string`  | yes  | The sub-function, or null.                                                          |
| `channel`      | `number`  | no   | The channel, counted from 0. A preview counts channels from 1.                      |
| `objects`      | `array`   | no   | The `id` and `name` of each object on the leaf.                                     |
| `name`         | `string`  | yes  | The channel name that the module stores, or null.                                   |
| `label`        | `string`  | no   | The words that the preview of a plan uses for the leaf.                             |
| `value_type`   | `string`  | yes  | `on_off`, `number`, `clock` or null.                                                |
| `unit`         | `string`  | yes  | The unit of the value, or null.                                                     |
| `roles`        | `array`   | no   | Where a change can name the leaf: `trigger`, `link`, `target`.                      |
| `rules`        | `array`   | no   | The refs of the rules that name the leaf, disabled rules included.                  |
| `free_flag`    | `boolean` | yes  | True for a flag that a new flag can take. Null when this is unknown for the module. |

A rule that cannot be read is absent from `rules`. The day and night leaf of a
clock has the `value_type` `on_off`, where 1 is day and 0 is night.

The `unread` array holds each module whose leaves are not known, with its `mac`,
its `name` and the `reason`. The list masks nothing, because it has no secret
field. It holds names and macs, so keep the file private.

## The change file

The change file is one JSON object in UTF-8 with the schema
`ampio-logic-change/1`. It uses the field names of the
[logic graph](designer-logic.md#the-graph).

An unknown key and a key that appears twice are errors. A module is written as
its factory mac, such as `0xC0DE`, with upper-case hex digits and no leading
zeros. A rule that exists is written as `0xC0DE#1`. The number is the `ordinal`
of the rule in its module, counted from 0. The graph calls this the `ref` of the
rule.

A key such as `operations[].op` is the key `op` of each item of the list
`operations`. In the Null column, `no` means that the key cannot hold null.

| Key              | Type     | Null | Meaning                                                       |
| ---------------- | -------- | ---- | ------------------------------------------------------------- |
| `schema`         | `string` | no   | Always `ampio-logic-change/1`.                                |
| `operations`     | `array`  | no   | The operations, at least one. See [Operations](#operations).  |
| `flags`          | `array`  | no   | The new flags. Optional. See [New flags](#new-flags).         |
| `flags[].id`     | `string` | no   | A name of your own for the flag, that rules in this file use. |
| `flags[].module` | `string` | no   | The factory mac of the module that gets the flag.             |
| `flags[].name`   | `string` | no   | The name that the module stores for the flag.                 |

### Operations

Each operation has an `op` of `add`, `edit` or `delete`. One rule takes at most
one operation. All refs count the rules of the snapshot, before any operation.

| Key                        | Type     | Null | Meaning                                                                         |
| -------------------------- | -------- | ---- | ------------------------------------------------------------------------------- |
| `operations[].op`          | `string` | no   | `add`, `edit` or `delete`.                                                      |
| `operations[].rule`        | `object` | no   | For `add`. The whole new rule. It goes to the end of its module's list.         |
| `operations[].description` | `string` | yes  | For `add`. Optional. The name of the new rule. An empty text counts as no name. |
| `operations[].ref`         | `string` | no   | For `edit` and `delete`. The rule, such as `0xC0DE#1`.                          |
| `operations[].set`         | `object` | no   | For `edit`. The parts to replace, at least one.                                 |

A part of `set` replaces that whole part of the rule. A part that `set` does not
name keeps its stored bytes. So you can edit a rule that holds a part that no
change file can write. Null removes a `middle`, a `link`, a `group` or a
`description`. The rule keeps its place in the list.

| Part of `set` | Null removes it | Meaning                                                    |
| ------------- | --------------- | ---------------------------------------------------------- |
| `trigger`     | no              | A [trigger](#triggers).                                    |
| `middle`      | yes             | A [middle function](#middle-functions).                    |
| `link`        | yes             | A [link](#links).                                          |
| `action`      | no              | An [action](#actions). It stays on the module of the rule. |
| `disabled`    | no              | True or false.                                             |
| `group`       | yes             | A [group](#groups-and-names).                              |
| `description` | yes             | The [name](#groups-and-names) of the rule.                 |

### Rules

| Key        | Type      | Null | Meaning                                                 |
| ---------- | --------- | ---- | ------------------------------------------------------- |
| `trigger`  | `object`  | no   | The states that the rule waits for.                     |
| `action`   | `object`  | no   | What the rule does.                                     |
| `middle`   | `object`  | yes  | Optional. The middle function.                          |
| `link`     | `object`  | yes  | Optional. On/off states that must be true too.          |
| `disabled` | `boolean` | no   | Optional. False when you leave it out.                  |
| `group`    | `number`  | yes  | Optional. The id of a group. No group when you omit it. |

A module holds a rule that drives its own outputs and flags. The library picks
this module from the targets of the action. An `event` action has no target, so
it names the module.

## Triggers

A trigger has a `combine` of `and` or `or` and at least one predicate. With
`and`, every predicate must be true. With `or`, one true predicate is enough.

A module sends the message of a [broadcast](#purpose-and-limits) when one of the
states in it changes. The module that holds a rule tests the rule each time a
message of the trigger's broadcast arrives. A rule with no middle function and
no link runs when its trigger is true at this message and was false at the
message before. So it runs once, and it runs again only after a message at which
its trigger was false.

For example, a trigger joins two buttons with `or`. The second button does
nothing while the first one is held, because the trigger is already true.

A trigger can read any module, not only the module of the targets. A predicate
on a flag takes `op` `equal` and `value` 0 or 1.

| Key                  | Type     | Null | Meaning                                                          |
| -------------------- | -------- | ---- | ---------------------------------------------------------------- |
| `combine`            | `string` | no   | `and` or `or`.                                                   |
| `predicates`         | `array`  | no   | At least one predicate.                                          |
| `predicates[].leaf`  | `string` | no   | A leaf with the role `trigger`. Give `leaf` or `flag`, not both. |
| `predicates[].flag`  | `string` | no   | The `id` of a new flag from `flags`.                             |
| `predicates[].op`    | `string` | no   | The operator. The table below gives the operators of each leaf.  |
| `predicates[].value` | `number` | no   | The value to compare with.                                       |

A rule can test these states. The columns `Type`, `Function` and `Sub-function`
use Designer's names. The list of leaves gives `function` and `sub_function`.

| Type       | Function            | Sub-function | `op`              | `value`                         | Leaves                                                 |
| ---------- | ------------------- | ------------ | ----------------- | ------------------------------- | ------------------------------------------------------ |
| `bin`      | any                 | any          | `equal`           | 0 to 1                          | On/off leaves such as flags. 1 is on.                  |
| `binInOut` | any                 | any          | `equal`           | 0 to 1                          | Inputs and outputs. 1 is pressed or on.                |
| `time`     | `IO_TYPE_SEND_TIME` | `DayNight`   | `equal`           | 0 to 1                          | The clock. 0 is night and 1 is day.                    |
| `time`     | `IO_TYPE_SEND_TIME` | `Hour`       | `equal`           | 0 to 23                         | The hour of the clock.                                 |
| `time`     | `IO_TYPE_SEND_TIME` | `Min`        | `equal`           | 0 to 59                         | The minute of the clock.                               |
| `u8`       | `IO_TYPE_RGBW`      | any          | `greater`         | 0 to 255                        | One color channel of a strip.                          |
| `ampio16`  | `LUX_IAQ_PRESSURE`  | any          | `less`, `greater` | -1000 to 5553.5 in steps of 0.1 | A light, air quality or pressure value, in its `unit`. |

The predicates of one trigger must fit these conditions:

- All of them are on leaves of one module and one broadcast of that module.
- No leaf appears twice.
- If they cannot fit one broadcast, keep the broadcast that must start the rule.
  Put the other states in a [link](#links). For a value limit, use a flag of
  another rule.

## Middle functions

A middle function sits between the trigger and the action. A rule without one
runs its action when the trigger becomes true. If the rule has a link, see
[Links](#links). The action `REWRITE` does not wait for a change of the trigger.
See [Actions](#actions).

| Key        | Type     | Null | Meaning                                                |
| ---------- | -------- | ---- | ------------------------------------------------------ |
| `function` | `string` | no   | The middle function. The table below lists them.       |
| `time_s`   | `number` | no   | A time in seconds, only for a function that takes one. |
| `count`    | `number` | no   | A whole number, only for `counter`.                    |

| `function`      | `time_s`         | `count`  | The action runs                                          |
| --------------- | ---------------- | -------- | -------------------------------------------------------- |
| `aboveTime`     | 0.1 to 167772.1  | none     | When the trigger has been true for `time_s`.             |
| `aboveTimeLong` | 25.6 to 167772.1 | none     | The same, for a long time.                               |
| `belowTime`     | 0.1 to 25.5      | none     | When the trigger was true for less than `time_s`.        |
| `counter`       | 0.1 to 25.5      | 1 to 255 | After the trigger became true `count` times in `time_s`. |
| `negation`      | none             | none     | When the trigger stops being true.                       |

`time_s` is in seconds, in steps of 0.1. For a time above 25.5 seconds,
`aboveTime` is stored as `aboveTimeLong`. A function takes exactly the values
that the table gives. A missing value and an extra value are errors.

With `counter`, the action does not run at the last press. It runs `time_s`
after the last time that the trigger became true. So a double press with a
`time_s` of 1 acts 1 second after the second press.

To run one rule on a short press and another on a long press of one button, give
the short press rule `belowTime`. Give the long press rule `aboveTime` with the
same time. Without `belowTime`, both rules run on a long press.

While a rule keeps its event trigger, an edit cannot change its middle function.
A rule can also hold a middle function that no change file can write. It can
then get a new trigger only when `set` gives a new `middle` too, or null.

## Links

A link is a list of on/off states that a rule needs together with its trigger. A
link can name leaves of other modules.

The module tests the rule only when a message of the trigger's broadcast
arrives. The rule runs when its trigger and its link are both true at this
message, and one of them was false at the message before.

A link that becomes true does not start the rule by itself. The rule runs at the
next message of the trigger's broadcast, if the trigger is still true then. The
wait for this message can be short or long:

- There is no wait when one message brings the linked state and the state of the
  trigger. Two outputs of one module are an example.
- The wait is long when no state in the trigger's broadcast changes for a long
  time.

For example, a rule switches a light on when a sensor reports motion, and its
link needs a night flag. If the motion starts at night, the light goes on. If
the night starts during the motion, the light does not go on at that moment. It
goes on at the next message of the sensor that still reports motion.

If the link must start the rule too, add a second rule that swaps the trigger
and the link. In this example, its trigger is the night flag, and its link is
the motion leaf. The second rule also runs at other messages of its own
broadcast, for example when another flag of the module changes. So use it only
with an action that can run twice, such as `ON` or `OFF`. With `TOGGLE`, the
light can go off again.

A rule with a link can run again while its trigger stays true. This happens when
the link is false at one message of the trigger's broadcast and true at a later
one.

A rule with the middle function `aboveTime` is different. It tests its link when
the time is over. The link must be true at that moment. If it becomes true
later, the rule does not run until the trigger becomes true again and lasts for
the whole time. For the other middle functions, see
[What is not known](#what-is-not-known).

| Key                 | Type      | Null | Meaning                                                         |
| ------------------- | --------- | ---- | --------------------------------------------------------------- |
| `op`                | `string`  | no   | `and` or `or`.                                                  |
| `members`           | `array`   | no   | 1 to 15 leaves.                                                 |
| `members[].leaf`    | `string`  | no   | A leaf with the role `link`. Give `leaf` or `flag`, not both.   |
| `members[].flag`    | `string`  | no   | The `id` of a new flag from `flags`.                            |
| `members[].negated` | `boolean` | no   | Optional. False means that the leaf must be on. True means off. |

`op` joins the members with each other. The rule needs its trigger and also the
result of the link. So `or` does not mean "trigger or link".

A value limit, a clock hour and a clock minute cannot be linked, because an
entry of a link names one on/off bit. For a limit such as "darker than 10 lux",
make a flag that follows the limit and link the flag. Use two limits for the
flag, so it does not flicker.
[Example 7](#example-7-keep-a-dark-flag-from-a-light-sensor) does this.

The flag keeps its state until a rule changes it.

A rule can listen to more than one broadcast type of its source module. The
[graph](designer-logic.md#broadcast-trigger) shows these extra broadcast types
as `trigger.extra_types`. A change file cannot add them, and a new trigger has
none. When Designer saves a module, it damages a rule that has both extra
broadcast types and links. So the library refuses an edit that leaves a rule
with both, a new name included. It also refuses a change to the rules or links
of a module that still holds such a rule after the change. This holds even when
the change does not name that rule. A change that deletes the rule is not
refused for it. A new name for another rule still plans. Make a refused change
in Designer.

## Actions

| Key              | Type     | Null | Meaning                                                              |
| ---------------- | -------- | ---- | -------------------------------------------------------------------- |
| `type`           | `string` | no   | The action type, such as `bin`.                                      |
| `function`       | `string` | no   | The function of the action type, such as `BASIC`.                    |
| `sub_function`   | `string` | no   | Required, except for an `event` action, which must not have it.      |
| `targets`        | `array`  | no   | The leaves that the action drives. An `event` action has none.       |
| `targets[].leaf` | `string` | no   | A leaf with the role `target`. Give `leaf` or `flag`, not both.      |
| `targets[].flag` | `string` | no   | The `id` of a new flag from `flags`.                                 |
| `params`         | `object` | no   | The parameters of the action. Leave it out when the action has none. |
| `event`          | `number` | no   | For an `event` action only. The number to send, from 1 to 65535.     |
| `module`         | `string` | no   | For an `event` action only. The factory mac of the module.           |

These actions can be written. Every parameter of the row is required.

| `type`  | `function` | `sub_function`                                                                                                        | `params`                                                                                                                                          |
| ------- | ---------- | --------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------- |
| `bin`   | `BASIC`    | `OFF`, `ON`, `TOGGLE`, `REWRITE`                                                                                      | none                                                                                                                                              |
| `bin`   | `TIME`     | `SET`, `OFF_IF_ON`                                                                                                    | `value`, `value_after`, `delay_s`, `duration_s`                                                                                                   |
| `u8`    | `TIME`     | `TOGGLE`, `OFF_SET_ON_TIME`                                                                                           | `value`, `value_final`, `delay_s`, `speed_up`, `speed_down`, `duration_s`                                                                         |
| `rgbw`  | `BASIC`    | `SET`, `TOGGLE`                                                                                                       | `step_size`, `red`, `green`, `blue`, `white`                                                                                                      |
| `rgbw`  | `TIME`     | `SET`, `TOGGLE`                                                                                                       | `red`, `green`, `blue`, `white`, `red_final`, `green_final`, `blue_final`, `white_final`, `delay_s`, `step_size`, `step_size_final`, `duration_s` |
| `rol`   | `TIME`     | `START_STOP_START`, `OPEN_ON_HOLD`, `CLOSE_ON_HOLD`, `CLOSE_ABSOLUTELY`, `OPEN_ABSOLUTELY`, `CLOSE_STOP`, `OPEN_STOP` | `delay_s`, `roller_time`                                                                                                                          |
| `event` | `SEND`     | none                                                                                                                  | none                                                                                                                                              |

`bin` drives outputs and flags. `u8` drives dimmers. `rgbw` drives color
channels, and `rol` drives covers. The leaf must have the role `target`.

| `sub_function`     | What the action does                                                                                                           |
| ------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| `OFF`, `ON`        | Switches the targets off or on.                                                                                                |
| `TOGGLE`           | Switches the targets to the other state. For `u8` and `rgbw`, `value` or the colors give the level that the target toggles to. |
| `REWRITE`          | Copies the state of the trigger to the targets, on or off, at every message of the trigger's broadcast.                        |
| `SET`              | Sets the value or the color. With `TIME`, the later value follows.                                                             |
| `OFF_IF_ON`        | Switches a target that is on off. Else it sets `value`, as `SET` does.                                                         |
| `OFF_SET_ON_TIME`  | Does the same as `OFF_IF_ON`, for a dimmer.                                                                                    |
| `START_STOP_START` | Starts and stops the cover in turn.                                                                                            |
| `OPEN_ON_HOLD`     | Opens the cover while the trigger lasts.                                                                                       |
| `CLOSE_ON_HOLD`    | Closes the cover while the trigger lasts.                                                                                      |
| `CLOSE_ABSOLUTELY` | Closes the cover. A second press does not stop it.                                                                             |
| `OPEN_ABSOLUTELY`  | Opens the cover. A second press does not stop it.                                                                              |
| `CLOSE_STOP`       | Closes the cover, or stops it when it moves.                                                                                   |
| `OPEN_STOP`        | Opens the cover, or stops it when it moves.                                                                                    |

`REWRITE` writes the state also when the trigger did not change. So it
overwrites what another rule wrote to the same target. If one of two rules has
`REWRITE`, do not give them the same target. Designer warns about this. If both
rules wait for states, the preview also shows a `New finding`.

A cover counts as moving until its motor stops. The motor runs on for a while
after the cover reaches its end position. In that time, `CLOSE_STOP` and
`OPEN_STOP` stop the motor. They do not start the cover.

The parameters have these ranges. A range holds both ends.

| `type` | `params`                                                | From | To        | Step | Meaning                                                               |
| ------ | ------------------------------------------------------- | ---- | --------- | ---- | --------------------------------------------------------------------- |
| `bin`  | `value`, `value_after`                                  | 0    | 1         | 1    | The state to set, and the state after `duration_s`. 1 is on.          |
| `bin`  | `delay_s`, `duration_s`                                 | 0    | 167772.15 | 0.01 | Seconds to wait before the action, and seconds until the later state. |
| `u8`   | `value`, `value_final`                                  | 0    | 255       | 1    | The level to set, and the level after `duration_s`.                   |
| `u8`   | `speed_up`, `speed_down`                                | 0    | 255       | 1    | The speed of the fade up and down, in Designer's numbers.             |
| `u8`   | `delay_s`, `duration_s`                                 | 0    | 167772.15 | 0.01 | Seconds to wait before the action, and seconds until the later level. |
| `rgbw` | `red`, `green`, `blue`, `white`                         | 0    | 255       | 1    | The level of each color.                                              |
| `rgbw` | `red_final`, `green_final`, `blue_final`, `white_final` | 0    | 255       | 1    | The level of each color after `duration_s`.                           |
| `rgbw` | `step_size`, `step_size_final`                          | 0    | 255       | 1    | The step of the fade, in Designer's numbers.                          |
| `rgbw` | `delay_s`, `duration_s`                                 | 0    | 167772.15 | 0.01 | Seconds to wait before the action, and seconds until the later color. |
| `rol`  | `delay_s`                                               | 0    | 167772.15 | 0.01 | Seconds to wait before the action.                                    |
| `rol`  | `roller_time`                                           | 0    | 255       | 1    | Designer's roller time. The library gives it no unit.                 |

The time of a `bin` action with `TIME` and `SET` works like this:

- With a `duration_s` of 0, the target stays in the first state. The action does
  not use `value_after`.
- When the rule runs again, the time starts again. So a rule that switches a
  light on for 3 minutes keeps it on until 3 minutes after its last run.
- While the trigger stays true, a rule without a link does not run again. So the
  time ends also when the trigger is still true.

For the other timed actions, see [What is not known](#what-is-not-known).

For the `speed_up`, `speed_down`, `step_size`, `step_size_final` and
`roller_time` numbers, copy a rule of your installation that behaves as you
want.

A `rgbw` action sets the colors of the target channels only. It stores the
levels of the other colors, so give 0 for them.

The targets of one action must be leaves of one module and of one function. So
one action cannot drive an output and a flag. Write two rules.

### Events

An `event` action sends a number. Rules with an event trigger and integrations
can hear it. The library refuses these numbers:

- 254, because the M-SERV sends it when a client asks for the object states.
- 60000 and higher, unless an integration with an event trigger has that number.

These checks apply to a new action. They also apply when an enabled rule changes
in more than its group and name.

## New flags

A rule can name a flag that does not exist yet. List it in `flags` with an `id`,
a `module` and a `name`. A rule then writes `{"flag": "<id>"}` where it writes
`{"leaf": "<leaf key>"}`. A rule of the same change must use each new flag.

A rule that sets a flag sits on the module of the flag. A rule on any module can
read it. A new flag is off after power-on.

The library takes the lowest flag of the module that is free. A flag is free
when all of these are true:

- No rule reads it or sets it, and no object uses it.
- It has no name, no room and no device type.
- No integration names its number.
- It is off after power-on.

The library also skips a flag that the change file names by its leaf key.

If a rule can use any flag of the module, no flag is free. Such a rule can be on
another module, when its trigger or link reads this module. It can also be a
rule of this module whose action does not decode.

The preview shows the slot as `New flag: slot 1`. A slot counts from 1. The list
of leaves counts `channel` from 0, so slot 1 is channel 0. After the change,
take the leaf key of the flag from a new list of leaves.

New flags work on modules of type 4 with board 8 or 9. A name has 1 to 46 bytes
of UTF-8 and is not `.`.

## Groups and names

A `group` is the id of a group that a rule or a group row already has. A change
file cannot make a group. Read the ids from `conditions[].id` and `groups` of
the logic graph. Only a module that supports groups can hold a rule with a
group. Such a module is either type 25 from board 6, or has protocol 23 or
higher with software 10500 or higher.

A rule's name is its `description`. Designer keys it by the bytes of the rule
and its links. Equal rules on two modules share one name, and a rename changes
both. An edit that changes a rule keeps its name. A new rule without a
`description` takes the name of an equal rule, if there is one. The old name row
stays.

## The preview

`logic plan` prints the preview from the bytes of the plan, not from your change
file. Read it before you approve. A wrong sentence shows a wrong rule.

This is the preview of
[example 2](#example-2-hold-a-button-to-switch-a-room-off):

```text
Module: Hallway relay (0xC0DE), 3 rules -> 4
  ~ #0  was: Button 1 is pressed -> toggle Porch light
        now: Button 1 is pressed for less than 1 s -> toggle Porch light
  + #3  Button 1 is pressed for 1 s
        -> Porch light, Hallway light and Night light off
        name: "Room off"
        Also on this trigger:
          0xC0DE#0  Button 1 is pressed for less than 1 s -> toggle Porch light
        Also drives this output:
          0xC0DE#1  Button 2 is pressed -> toggle Hallway light
          0xC0DE#2  Button 3 is pressed, only when Hallway relay flag 5 is on -> Night light on
  Memory after saving: 73 of 4096 bytes
  Saving starts all rules of this module again. A rule whose trigger is true then runs once.
```

It reads like this:

- `Module:` names each module that the plan writes, and its number of rules.
- `+` marks a new rule, `-` a deleted rule and `~` a changed rule. A changed
  rule that does something new shows `was:` and `now:`. A rule with only a new
  name or group shows its text once.
- The number after `#` is the place of the rule after the change. A deleted rule
  has its old number. A line says which other rules get new numbers.
- If a changed rule reads the same as before, `was:` and `now:` also name the
  modules that differ. For example, a rule can wait on the clock of another
  module.
- `only when` stands before the link of a rule. A link that becomes true does
  not start the rule by itself. See [Links](#links).
- `name:` and `group:` show a name or a group, or its change.
- `New flag:` shows the slot and the name of a claimed flag.
- `Memory after saving:` shows the use of the rule memory of the module.
- `Saving starts all rules of this module again.` stands under each module whose
  rules or links the plan writes. `These rules can run then:` lists rules of the
  module. See [What a save starts](#what-a-save-starts).
- `Also on this trigger:` lists other enabled rules that test the same leaf or
  hear the same event. They can start on another value.
- `Also drives this output:` lists other enabled rules with the same target. Of
  two enabled new or changed rules, only the later one lists the other under
  these two headings.
- `Its event starts:`, `Its flag can start:` and `Its output can start:` list
  what follows the action, the nearest first. These are enabled rules that read
  the change in their trigger or their link, and integrations. What such a rule
  starts is in the list too. A rule that reads the change in its link runs at
  the next message of its trigger's broadcast, if its trigger is true then.
- These lists do not name a rule that reads only another state of the same
  broadcast. The message of the change can still run such a rule, if its link
  became true before. It also runs a rule with the action `REWRITE`.
- `Through ... this can also start:` lists integrations that the rule reaches
  through a scene. It shows what lies between too.
- Under a changed rule, each other rule and integration stands only once, under
  the first heading that fits.
- `Possible loop:` says that the rule can start itself again. A timed action,
  which has the `function` `TIME`, can do this through the link of its own rule.
  This needs one message of the trigger's broadcast while the link is false, and
  another one after the link is true again. The plan does not refuse a loop.
- `this tool cannot tell what it does` stands after an integration that calls a
  URL or runs a shell command. Find out what it does before you approve the
  plan.
- `Shared name:` says that a name change also reaches an equal rule.
- `This change cannot be undone with a restore:` gives the reason why
  [`logic restore`](#backup-and-restore) will refuse the backup of this run.
- `New finding` shows a warning of
  [`logic check`](designer-logic.md#the-findings) that the change causes.
- `Connecting can start these rules` lists the rules that hear event 254. The
  M-SERV sends this event when a client asks for the object states. The client
  of this library does that when it connects, but `logic apply` does not.
- `Rules that cannot be read:` lists places whose rules the library cannot see.
  The check for paths to the alarm does not cover them.

### What a save starts

When a module takes new rules, it starts all of its rules again, also those that
did not change. A rule whose trigger and link are true at that moment runs once,
a few seconds after the write. A save in Designer does the same. So a rule that
waits on a held state, such as a light that is on, can run without a change of
that state.

The flags and the outputs of the module keep their state at a save, until a rule
changes them. A rule that waits for an event does not run at a save. A write of
names alone starts no rule.

A [restart of the module](panel-writes.md#module-restart) starts its rules again
too, measured on type 4 with protocol 23. Unlike at a save, the on/off flags and
the outputs of the module go off first.

A rule with `negation` runs when its trigger is false at that moment. So a rule
on "button 1 is no longer pressed" runs at every save, unless somebody holds the
button.

`These rules can run then: #0, #2 (toggle)` lists the enabled rules that can run
at the save, by their place after the change. The library does not read the
present states for it. The list leaves out these rules:

- A rule that waits for an event.
- A rule that can run only while somebody presses an input, such as a button.

A rule of the second kind also runs if the input is pressed at that moment. A
closed contact on an input, such as a door contact, counts as pressed.

A rule that waits on a released input is in the list. Its trigger is true while
nobody presses the input, so it can run at every save. The library does not know
when some middle functions run the action, for example `differentPrevState`. A
rule with such a function is always in the list.

A rule on a state with the action `REWRITE` is always in the list too. At a
save, it writes the present state of its trigger, on or off. So it can switch
off a target that something else switched on.

A rule in the list can start other rules, also on other modules. The list does
not name them.

`(toggle)` marks a rule whose action turns something the other way round. A
second run of this rule undoes the first.

The best moment for a change is when nothing depends on the module. For example,
do not write to it while a light must stay on.

## The plan id

The last lines of the output are `Plan id:` with 8 hex digits, and, when the
plan cannot be applied, the reason. The id covers every field of the plan, the
time of the run included. A second run of `logic plan` gives another id. An id
approves one plan. The plan file can hold alarm digits, so keep it private and
do not show its content.

## Backup and restore

`logic apply` saves a backup before its first write. For each module that the
plan writes, the backup holds these parts as they were:

- The identity and the kind of the module.
- Its rules, its link table and its channel names.
- The name of each of its rules, also of those that the plan does not change.

The backup also holds the new flags that the plan claims. It can hold alarm
digits, so keep it private.

`logic apply` prints the path of the backup. To go back, run `logic restore`
with the backup. Run a restore on the machine that made the backup, because its
cache has the matching Designer data. Close Designer first. Without `--confirm`,
the command only prints what a restore changes. Run it again with `--confirm`
and the restore id to write. A restore saves its own backup before it writes.

```sh
ampio-mqtt logic restore --host 192.0.2.10 --backup backup.json --backup-dir backups
```

A restore puts back these parts:

- All rules of each module in the backup. A rule that somebody made after the
  backup disappears, so read the preview.
- The links that the old rules need.
- The old name of a rule, if the change wrote over it.
- The name of a rule whose name row is gone. When somebody changes a rule in
  Designer, the row of its name moves to the changed rule. The restore gives the
  old rule its name again.

A restore also clears the name of a flag that the change claimed.

A restore leaves these parts as they are:

- A link that no rule uses.
- A name that somebody changed or cleared after the run.
- Every other channel name of a module, although the backup holds them all.
- A name row that the change added.
- The name of a claimed flag, if a rule on a module outside the backup uses the
  flag. It also stays if rules that cannot be read can use it. It stays too if
  somebody changed the name, or gave the flag a room or a device type.

A restore of a restore does not bring back a flag name that was cleared.

A restore needs the same module. The factory mac, the user mac, the type, the
board and the protocol of the module must be as in the backup. If one of them
differs, `logic restore` refuses.

If a run stops after its first write, the command reports the state of each
module. See [a run that stops](command-line.md#a-run-that-stops).

## What is not known

Rules of live installations or tests on a module confirm the triggers, the
middle functions, the links and the actions on this page. These points are still
open. If a rule depends on one of them, test its behavior after the write.

- When a rule tests its link, if it has a middle function other than
  `aboveTime`. A time above 25.5 seconds is stored as `aboveTimeLong`, so this
  point is open for it too.
- What a `duration_s` of 0 does in an action of the type `u8` or `rgbw`, or with
  `OFF_IF_ON`.
- What a second run of the rule does to the time of such an action.
- What `REWRITE` does in a rule that also has a link or a middle function.

## Refusals

A change that must not be written gives one line on standard error and exit code
`5`. If the reason is about an operation, a flag, a rule or a module, the line
names it. A reason about the snapshot or the whole file names none. Operations
and flags count from 0. A new rule has no ref yet, so the line names its
operation. The tables below say what each reason means. The command line page
gives the refusals of [`logic apply`](command-line.md#ampio-mqtt-logic-apply)
and [`logic restore`](command-line.md#ampio-mqtt-logic-restore).

Some input problems give exit code `4` instead. One is a `--catalogue` file from
another web bundle. Another is a snapshot without a bundle, when you give no
`--catalogue`.

### Protected rules

A rule is protected when it can lead to something that drives an alarm or a
lock. It is also protected when the library cannot follow it to its end. The
library follows the leaves that a rule sets, its events, its flags, the
integrations and the scenes. A rule with a [link](#links) or `REWRITE` counts as
started by any change on the module that its trigger reads. So does a rule with
a middle function that the library does not know. Disabled rules count.

So one protected rule with a link can block every change of another module. For
example, it waits on a button of a panel, and the LEDs of this panel show the
outputs of a relay.

These are protected:

- An action of an alarm panel, a PIN pad or a panel key lock.
- An action whose effect the library cannot follow. These are `GroupControl`,
  `IR`, `KNX`, `LoRa`, `ModbusOrders`, `ModbusReg`, `Rs232IntSys`, `ZWave` and
  an action that does not decode.
- An integration that drives a door lock, or that has an unknown kind.
- An integration row that does not decode.
- A scene integration whose scenes cannot be found or read.
- A scene with a PIN verb, an unknown verb or an action on an alarm object, or
  with an action that cannot be followed.

A protected rule that exists cannot be edited, deleted, enabled or disabled. A
new or edited rule cannot lead to something protected either. The check is
cautious, so it can refuse a rule that reaches nothing protected in fact. For
example, when one integration row does not decode, every rule that sends an
event or sets an on/off flag is protected. To change such a rule, use Designer.

Such a row also blocks modules. The library does not write rules or links to a
module that holds an enabled rule of this kind on a state. A refusal for this
reason shows a path such as `0xC0DE#3 -> unsupported:0`. `unsupported:0` is the
first entry of `unsupported` in the
[logic graph](designer-logic.md#unsupported-entries), and its `reason` names the
row. Repair this integration first, because the rules of the module are not the
cause.

A restore keeps the same limit. If it must add, remove or change a protected
rule, `logic restore` refuses the whole restore.

The library also does not write rules or links to a module that already holds a
rule with both of these properties:

- The rule is enabled and protected.
- Its trigger reads a state, for example of a button, a flag or an output.

The reason is that a module [starts all of its rules](#what-a-save-starts) when
it takes new rules or links. So a change of one rule can run another rule of the
module that arms or disarms the alarm. This limit holds for each state that the
trigger reads, because a contact can be closed for hours. It also holds when the
change deletes other rules only.

A protected rule that waits for an event does not count, because a save sends no
event by itself. An event rule that can run without its event does count. One
example is a rule with `negation`. Another is a rule that waits for every event
but one and has no middle function.

A disabled rule of the module does not count, because a save does not start it.
A change of names only starts no rule, so the library does not refuse it.

Make every other change of such a module in Designer. A save in Designer starts
the protected rule in the same way, so make sure first that it does no harm.

### The change file

| Refused                                                | What to do                                                     |
| ------------------------------------------------------ | -------------------------------------------------------------- |
| The file is not JSON.                                  | Correct the JSON syntax.                                       |
| The `schema` is unknown.                               | Set `schema` to `ampio-logic-change/1`.                        |
| A key is unknown, missing or given twice.              | Compare the object with the tables on this page.               |
| A value has the wrong type, or a number is not finite. | Give the value the type that the tables list.                  |
| A list that needs an item is empty.                    | Give at least one item.                                        |
| A text holds a broken character (a lone surrogate).    | Remove the character.                                          |
| A `combine` or a link `op` has another word.           | Write `and` or `or`.                                           |
| A module is written in another form.                   | Write the factory mac in upper-case hex with no leading zeros. |
| A ref is written in another form.                      | Write the ref as the graph writes it, such as `0xC0DE#1`.      |
| An operation has another `op`.                         | Set `op` to `add`, `edit` or `delete`.                         |
| A `set` has no part.                                   | Put at least one part into `set`.                              |
| Two operations name one rule.                          | Merge the two operations into one.                             |
| A leaf has both `leaf` and `flag`, or neither.         | Give one of the two keys.                                      |
| A `leaf` is not a leaf key.                            | Copy the leaf key from the list of leaves.                     |
| A new flag is not listed, or is listed twice.          | List each new flag once in `flags`.                            |
| No rule uses a listed flag.                            | Use the flag in a rule, or remove it from `flags`.             |
| An `event` action has a target.                        | Remove `targets`.                                              |

### Triggers, links and actions

| Refused                                                                                                      | What to do                                                               |
| ------------------------------------------------------------------------------------------------------------ | ------------------------------------------------------------------------ |
| A leaf appears twice in one trigger, link or action.                                                         | Name each leaf once.                                                     |
| A trigger or a link cannot use a leaf.                                                                       | Take a leaf with the role `trigger` or `link` from the list of leaves.   |
| A leaf of this function cannot start a rule.                                                                 | Take a leaf of a function in the trigger table.                          |
| The operator does not fit the leaf.                                                                          | Use an operator of the trigger table.                                    |
| A value or a time is outside its range or between two steps.                                                 | Give a value inside the range and on a step.                             |
| The leaves of a trigger are not in one broadcast of one module.                                              | Keep the leaves that must start the rule. Link the others or use a flag. |
| No link can name this leaf.                                                                                  | Set a flag from the leaf in another rule, and link the flag.             |
| A link has more than 15 leaves.                                                                              | Link 15 leaves or fewer.                                                 |
| The link table of the module is damaged or full.                                                             | Repair the module in Designer.                                           |
| Designer shows a new link and another link of the module as the same leaf.                                   | Set a flag from the leaf in another rule, and link the flag.             |
| The middle function cannot be written.                                                                       | Take a function of the middle table.                                     |
| A middle function lacks a value, or has one that it does not take.                                           | Give exactly the values that the middle table lists.                     |
| The edit changes the middle function of a rule that keeps its event trigger.                                 | Leave `middle` out of the edit, or also give a new `trigger`.            |
| A new trigger cannot keep the old middle function of the rule.                                               | Give `middle` a writable function, or null.                              |
| The action cannot be written.                                                                                | Take a row of the action table. For an alarm or a lock, use Designer.    |
| A parameter is missing or unknown.                                                                           | Give exactly the parameters of the action.                               |
| The targets are leaves of more than one function.                                                            | Write a rule for each function.                                          |
| The targets are on more than one module.                                                                     | Write a rule for each module.                                            |
| A target or the `module` is not in the installation.                                                         | Copy it from the list of leaves.                                         |
| The action type does not drive this leaf.                                                                    | Check the `roles` and the function of the leaf.                          |
| An edit moves the action to another module.                                                                  | Delete the rule and add one on the other module.                         |
| The library has no module map for the module.                                                                | Use Designer for this module.                                            |
| The Designer bundle lacks this action.                                                                       | Use another action.                                                      |
| An edited rule, or a rule of a module whose rules or links change, has both extra broadcast types and links. | Make the change in Designer. See [Links](#links).                        |
| The rule is too long for a module to store.                                                                  | Use fewer predicates, targets or links.                                  |
| No rule and no group row has this group id.                                                                  | Use the id of a group that exists.                                       |
| The module does not support groups.                                                                          | Leave `group` out.                                                       |

### New flags

| Refused                                                     | What to do                                                |
| ----------------------------------------------------------- | --------------------------------------------------------- |
| The library cannot tell which flags of the module are free. | Use a flag that exists, or a flag of another module.      |
| A rule can use any flag of the module.                      | Change that rule in Designer.                             |
| No flag of the module is free.                              | Free a flag in Designer, or use a flag of another module. |
| The flag name is empty, too long or `.`.                    | Give a name of 1 to 46 bytes.                             |
| The channel names of the module are damaged.                | Repair them in Designer.                                  |

### The whole plan

| Refused                                                                    | What to do                                                                     |
| -------------------------------------------------------------------------- | ------------------------------------------------------------------------------ |
| The snapshot does not name its web bundle.                                 | Take the snapshot with `logic snapshot`.                                       |
| A module or a rule is not in the snapshot.                                 | Take a new snapshot and use its modules and refs.                              |
| A part of the module's logic cannot be read.                               | Read [unsupported entries](designer-logic.md#unsupported-entry-reasons).       |
| Other bytes follow the last rule of the module.                            | Use Designer for this module.                                                  |
| Two device entries have one factory mac.                                   | Remove the double entry in Designer.                                           |
| Two modules have one user mac.                                             | Give each module its own mac in Designer.                                      |
| The module does not state the size of its rule memory.                     | Use Designer for this module.                                                  |
| The rules and links need more memory than the module has.                  | Delete or shorten rules of this module. See below.                             |
| An edit changes nothing.                                                   | Remove the operation.                                                          |
| Equal rules get two different names.                                       | Give equal rules the same `description`.                                       |
| The rule that you edit or delete is protected.                             | Edit or delete the rule in Designer.                                           |
| A new or edited rule can lead to something protected.                      | Choose a target or an event that does not reach it, or use Designer.           |
| A save of the module can start a protected rule that it already holds.     | Change this module in Designer. See [Protected rules](#protected-rules).       |
| A module can have an alarm function, and some of its rules cannot be read. | No change can be planned until those rules read. Repair them in Designer.      |
| A rule sends an event that no rule can send.                               | Send another number. See [Events](#events).                                    |
| Two rules of one module become equal.                                      | Change the rule, or remove the operation that makes the copy.                  |
| A new or edited rule names a source or a leaf that does not resolve.       | Name leaves that the list of leaves holds.                                     |
| The change causes a new error finding.                                     | Read [the finding codes](designer-logic.md#finding-codes) and change the rule. |

Removing a link frees only a few bytes of the rule, because its entry stays in
the link table. A new link must also fit together with the old rules. So a
deletion in the same change does not help it. Apply a plan with the deletion
first. Then capture a new snapshot, and plan the new link. For a module that
`logic apply` cannot write, make the change in Designer.

## Examples

The leaf keys below are from an invented installation. It has a relay `0xC0DE`
with outputs and flags, a button panel `0xBEEF`, a server clock, a porch sensor
and a blind module. Take the keys of your own installation from the list of
leaves.

On this installation, output 1 is the porch light and output 2 is the hallway
light and output 3 is the night light. Buttons 1, 2 and 3 already have rules.

### Example 1: Toggle a light with a button

A press of button 4 toggles the hallway light.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_beef_257_1_3",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "TOGGLE",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_1"
            }
          ]
        }
      },
      "description": "Hallway light by button 4"
    }
  ]
}
```

### Example 2: Hold a button to switch a room off

When you hold button 1 for 1 second, outputs 1, 2 and 3 of the relay go off. The
rule `0xC0DE#0` toggles a light on a press of the same button, so it gets
`belowTime`.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "edit",
      "ref": "0xC0DE#0",
      "set": {
        "middle": {
          "function": "belowTime",
          "time_s": 1
        }
      }
    },
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_beef_257_1_0",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "middle": {
          "function": "aboveTime",
          "time_s": 1
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "OFF",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_0"
            },
            {
              "leaf": "leaf_0_c0de_257_2_1"
            },
            {
              "leaf": "leaf_0_c0de_257_2_2"
            }
          ]
        }
      },
      "description": "Room off"
    }
  ]
}
```

### Example 3: Hold a button for a timed light

When you hold button 2 for 1 second, the hallway light goes on for 5 minutes.
The rule `0xC0DE#1` toggles the light on a press of the same button, so it gets
`belowTime`.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "edit",
      "ref": "0xC0DE#1",
      "set": {
        "middle": {
          "function": "belowTime",
          "time_s": 1
        }
      }
    },
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_beef_257_1_1",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "middle": {
          "function": "aboveTime",
          "time_s": 1
        },
        "action": {
          "type": "bin",
          "function": "TIME",
          "sub_function": "SET",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_1"
            }
          ],
          "params": {
            "value": 1,
            "value_after": 0,
            "delay_s": 0,
            "duration_s": 300
          }
        }
      },
      "description": "Hallway light for 5 minutes"
    }
  ]
}
```

### Example 4: Close a blind with a double press

Two presses of button 9 within 1 second close the first blind. The blind starts
1 second after the second press. `CLOSE_ABSOLUTELY` closes the blind. With
`CLOSE_STOP`, the same action also stops a blind that moves. Ask which one the
person wants.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_beef_257_1_8",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "middle": {
          "function": "counter",
          "count": 2,
          "time_s": 1
        },
        "action": {
          "type": "rol",
          "function": "TIME",
          "sub_function": "CLOSE_ABSOLUTELY",
          "targets": [
            {
              "leaf": "leaf_0_b1d_4_0_0"
            }
          ],
          "params": {
            "delay_s": 0,
            "roller_time": 0
          }
        }
      },
      "description": "Blind closes on a double press"
    }
  ]
}
```

### Example 5: Light on motion at night

Motion switches the porch light on for 3 minutes, but only at night. The example
builds on example 6, which adds the night flag. The leaf of that flag is relay
flag 1.

If the motion starts at night, the light goes on when the sensor reports it. If
the night starts while the sensor reports motion, the light does not go on at
that moment. It goes on at the next message of the sensor that still reports
motion. If the motion ends first, the light stays off. If the light must go on
when the night starts, add a second rule with the same action. Its trigger is
relay flag 1, and its link is the motion leaf. With the second rule, each change
of a relay flag during the motion can start the 3 minutes again.

Each new motion after a pause starts the 3 minutes again. If the sensor reports
motion without a pause, the light goes off after 3 minutes.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_face_40_0_0",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "link": {
          "op": "and",
          "members": [
            {
              "leaf": "leaf_0_c0de_3_0_0"
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "TIME",
          "sub_function": "SET",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_0"
            }
          ],
          "params": {
            "value": 1,
            "value_after": 0,
            "delay_s": 0,
            "duration_s": 180
          }
        }
      },
      "description": "Porch light on motion"
    }
  ]
}
```

### Example 6: Keep a night flag

A new flag is on at night and off by day. The day and night leaf of the clock is
0 at night and 1 by day.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_1_5_7_0",
              "op": "equal",
              "value": 0
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "ON",
          "targets": [
            {
              "flag": "night"
            }
          ]
        }
      },
      "description": "Night starts"
    },
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_1_5_7_0",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "OFF",
          "targets": [
            {
              "flag": "night"
            }
          ]
        }
      },
      "description": "Day starts"
    }
  ],
  "flags": [
    {
      "id": "night",
      "module": "0xC0DE",
      "name": "Night"
    }
  ]
}
```

### Example 7: Keep a dark flag from a light sensor

A new flag goes on below 10 lux and goes off above 20 lux. The two limits keep
the flag from flickering.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_face_34_0_0",
              "op": "less",
              "value": 10
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "ON",
          "targets": [
            {
              "flag": "dark"
            }
          ]
        }
      },
      "description": "Dark starts"
    },
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_face_34_0_0",
              "op": "greater",
              "value": 20
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "OFF",
          "targets": [
            {
              "flag": "dark"
            }
          ]
        }
      },
      "description": "Dark ends"
    }
  ],
  "flags": [
    {
      "id": "dark",
      "module": "0xC0DE",
      "name": "Dark"
    }
  ]
}
```

### Example 8: Switch a forgotten light off

When the bathroom light (relay output 4) stays on for 30 minutes, it goes off.
The rule tests the output that it drives, so the preview shows `Possible loop`.
The rule switches the output off, and then its trigger is false.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_c0de_257_2_3",
              "op": "equal",
              "value": 1
            }
          ]
        },
        "middle": {
          "function": "aboveTimeLong",
          "time_s": 1800
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "OFF",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_3"
            }
          ]
        }
      },
      "description": "Bathroom light off after 30 minutes"
    }
  ]
}
```

### Example 9: Switch a light off at a time of day

Every day at 22:00, the night light on the terrace (relay output 3) goes off.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "add",
      "rule": {
        "trigger": {
          "combine": "and",
          "predicates": [
            {
              "leaf": "leaf_0_1_5_5_0",
              "op": "equal",
              "value": 22
            },
            {
              "leaf": "leaf_0_1_5_6_0",
              "op": "equal",
              "value": 0
            }
          ]
        },
        "action": {
          "type": "bin",
          "function": "BASIC",
          "sub_function": "OFF",
          "targets": [
            {
              "leaf": "leaf_0_c0de_257_2_2"
            }
          ]
        }
      },
      "description": "Terrace off at 22:00"
    }
  ]
}
```

### Example 10: Stop the motion light during a scene

The motion light does not go on while the TV flag is on. If the flag goes off at
night while the sensor reports motion, the light does not go on at that moment.
It goes on at the next message of the sensor that still reports motion.

If you added the second rule of example 5, add the same negated leaf to its link
too. The change builds on example 5, where the new rule is `0xC0DE#5`. A scene
has no state on the bus. The example takes relay flag 6 as a flag that is on
while the TV scene is on. The new `link` replaces the old one, so it names the
night flag again.

```json
{
  "schema": "ampio-logic-change/1",
  "operations": [
    {
      "op": "edit",
      "ref": "0xC0DE#5",
      "set": {
        "link": {
          "op": "and",
          "members": [
            {
              "leaf": "leaf_0_c0de_3_0_0"
            },
            {
              "leaf": "leaf_0_c0de_3_0_5",
              "negated": true
            }
          ]
        }
      }
    }
  ]
}
```
