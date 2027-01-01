# Command line

The wheel installs one command, `ampio-mqtt`. In a clone, run it with
`uv run ampio-mqtt`. Without a clone, run it with `uvx ampio-mqtt`. Every
command also takes `-h` and `--help`, which print its help.

## Compatibility

The command line changes only by addition. A new release can add a command, a
flag or an exit code. A release does not remove or rename a command, a flag or
an environment variable, and it does not change a default. A release also does
not remove an exit code or change its meaning. The `probe` message lines and the
`--outfile` lines also keep their format.

This rule is an exception to the beta rule in the README. The Python API follows
the beta rule. When you import the library, pin an exact version.

A consumer that only runs the command line can pin a floor, for example
`uvx --from 'ampio-mqtt>=0.83.0' ampio-mqtt`.

## Credentials

A command that connects to the broker reads these settings. Its own table lists
the flags it takes. `logic snapshot`, `logic analyze`, `logic apply`,
`logic restore` and `module restart` connect as the administrator account, so
they take no account setting. `logic catalogue` does not connect to the broker.
It reads only the host. `logic decode`, `logic check`, `logic leaves` and
`logic plan` read only files, so they take no setting. A flag wins over its
environment variable.

| Setting  | Flag               | Environment                    |
| -------- | ------------------ | ------------------------------ |
| Host     | `--host`           | `AMPIO_HOST`                   |
| Port     | `--port`           | `AMPIO_PORT`, else port `1883` |
| Account  | `--username`       | `AMPIO_USERNAME`               |
| Password | `--password-stdin` | `AMPIO_PASSWORD`               |

No flag takes the password as its value, so the password does not show in the
process list. To read the password from the first line of standard input, give
`--password-stdin`.

## `ampio-mqtt`

| Flag        | Default | Meaning                               |
| ----------- | ------- | ------------------------------------- |
| `--version` | off     | Print the library version, then stop. |

## `ampio-mqtt probe`

`probe` subscribes to a topic filter. Then it publishes each request and prints
every message that arrives. Any account can use it. A request to
`ampio/control/<account>/api` sends one command to the M-SERV.

| Flag                | Default                        | Meaning                                                                     |
| ------------------- | ------------------------------ | --------------------------------------------------------------------------- |
| `--host`            | `AMPIO_HOST`                   | Broker host.                                                                |
| `--port`            | `AMPIO_PORT`, else port `1883` | Broker port.                                                                |
| `--username`        | `AMPIO_USERNAME`               | Account name.                                                               |
| `--password-stdin`  | off                            | Read the password from standard input.                                      |
| `--topic`           | `#`                            | Topic filter to subscribe to.                                               |
| `--qos`             | `1`                            | Subscription QoS: 0, 1 or 2. Use 0 to receive a long retained replay whole. |
| `--request`         | none                           | Topic to publish to after the subscription. Repeat it for more topics.      |
| `--request-payload` | empty                          | Payload for every request.                                                  |
| `--duration`        | `15`                           | Seconds to listen, more than 0. `inf` listens until you stop it.            |
| `--max`             | `0`                            | Stop after this many messages, 0 or more. 0 means no limit.                 |
| `--outfile`         | none                           | Append each message to this file.                                           |
| `--max-payload`     | `200`                          | Payload characters per printed line, 0 or more. 0 prints the whole payload. |

Each message prints one line:

```text
  +  0.042s R ampio/from/C0DE/state/f/3  =  1
```

The number is the seconds since the subscription. `R` marks a retained replay,
and a space marks a live message. After the last message, `probe` prints the
total and the retained count. `--outfile` appends one line per message: the `R`
or the space, the topic, and the whole payload in the same form, separated by
tabs.

Each payload shows as UTF-8 text on one line. A backslash, a line feed, a
carriage return and a tab show as `\\`, `\n`, `\r` and `\t`. The other control
characters (U+0000 to U+001F and U+007F to U+009F) and U+2028 and U+2029 show as
their UTF-8 bytes. A byte that is not valid UTF-8 also shows as a byte. Each
byte shows as `\x` and two lowercase hex digits. Each escape gives back one
character or one byte, so the text gives back the exact payload. For example, a
JSON payload that holds `\"` shows it as `\\"`. Before you parse a payload as
JSON, undo the escapes. `--max-payload` counts the characters of this text.

## `ampio-mqtt logic`

The `logic` commands read the logic that an installer builds in Ampio Designer.
`logic catalogue` writes the function catalogue of the Designer web bundle.
`logic snapshot` captures the logic from the M-SERV. `logic decode` decodes a
snapshot into the logic graph. `logic check` checks a graph and writes its
findings. `logic analyze` does the capture, the decode and the check in one run.

Four commands serve a change of the logic. `logic leaves` lists everything that
a rule can name. `logic plan` turns a change file into a plan of the bytes to
write. These two commands read only files. `logic apply` writes a plan to the
modules. `logic restore` puts a backup back. These two commands write to a
module only when you give `--confirm` with the id that they printed before.

`logic catalogue`, `logic snapshot`, `logic decode`, `logic check` and
`logic leaves` write JSON to standard output as UTF-8. To write the JSON to a
file, give `--out`. `logic plan` prints text for a person, and it writes the
plan to the `--out` file. The command creates a temporary file in the directory
of that path. It creates this file before it reads an input file, downloads a
bundle or connects to the broker. If the path is empty or names a directory, or
the command cannot create the file, it stops with exit code `2`. If it cannot
write the file or move it to the path, it also stops with exit code `2`. When
the command completes, it moves the temporary file to the path. The new file has
mode `0600`, so only its owner can read and write it. If the command fails or
Ctrl-C stops it, the command removes the temporary file. The file at the path
then does not change.

`logic analyze` does not write to standard output and does not take `--out`. It
writes three files into the `--out-dir` directory. `logic apply` and
`logic restore` print text for a person, and they write a backup into the
`--backup-dir` directory.

## `ampio-mqtt logic catalogue`

`logic catalogue` writes the function catalogue of a Designer web bundle. The
command reads the bundle as text and does not run it.

To read the bundle from a file, give `--bundle`. If you do not give `--bundle`,
the command downloads the bundle from the host that `--host` or `AMPIO_HOST`
names. The download sends no credentials.

The command keeps each catalogue in a cache. The SHA-256 hash of the bundle
identifies its cache entry. If the cache has the entry, the command uses it and
does not extract the catalogue again. To extract the catalogue again and replace
the entry, give `--refresh`. The command also keeps a copy of the bundle in the
cache. If the command cannot write the cache, it prints a warning on standard
error. It then writes the catalogue and completes with exit code `0`.

If this release cannot extract the catalogue from the bundle, the command stops
with exit code `3`. If the command cannot use the `--bundle` file or the cache
entry, it stops with exit code `4`. To replace an entry that the command cannot
use, give `--refresh`.

The catalogue JSON is an inspection format, and the compatibility rule does not
apply to it.

| Flag          | Default                                                                      | Meaning                                                                |
| ------------- | ---------------------------------------------------------------------------- | ---------------------------------------------------------------------- |
| `--host`      | `AMPIO_HOST`                                                                 | M-SERV host. The command downloads the bundle from this host.          |
| `--bundle`    | none                                                                         | Read the bundle from this file. The command then does not download it. |
| `--refresh`   | off                                                                          | Extract the catalogue again and replace its cache entry.               |
| `--out`       | none                                                                         | Write the catalogue to this file.                                      |
| `--cache-dir` | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                      |

## `ampio-mqtt logic snapshot`

`logic snapshot` captures the Designer logic from the live M-SERV. It connects
to the broker as the administrator account. The snapshot holds the replies that
contain the logic, as the M-SERV sent them, and the objects of the installation.

The command also downloads the web bundle from the same host. The snapshot
records the file name and the SHA-256 hash of that bundle. The hash identifies
the catalogue that matches the snapshot. The command keeps a copy of the bundle
in the cache that `logic catalogue` uses. If the command cannot write the cache,
it prints a warning on standard error. The command then continues.

If the initial discovery does not complete, the command stops with exit code `1`
and writes no snapshot. A partial discovery gives an incomplete list of objects.
If the download, the connection or a reply fails, the command also stops with
exit code `1`.

The snapshot holds the integration secrets verbatim, so keep the file private.
[designer-logic.md](designer-logic.md#the-snapshot) describes the snapshot
format.

The command changes no rule and sends no command to an object. But it asks for
the state of every object when it connects, so the M-SERV raises
[bus event 254](bus-events.md). An enabled rule that hears this event can run.

| Flag               | Default                                                                      | Meaning                                                            |
| ------------------ | ---------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| `--host`           | `AMPIO_HOST`                                                                 | Broker host. The command also downloads the bundle from this host. |
| `--port`           | `AMPIO_PORT`, else port `1883`                                               | Broker port.                                                       |
| `--password-stdin` | off                                                                          | Read the password from standard input.                             |
| `--out`            | none                                                                         | Write the snapshot to this file.                                   |
| `--cache-dir`      | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                  |

## `ampio-mqtt logic decode`

`logic decode` decodes a logic snapshot into the logic graph. The command does
not connect to the broker.

The command uses the catalogue of the bundle that the snapshot names. It finds
the catalogue in the cache that `logic catalogue` and `logic snapshot` fill. The
SHA-256 hash of the bundle identifies the cache entry. If the cache has only the
bundle, the command extracts the catalogue and keeps it in the cache. If the
command cannot write the cache, it prints a warning on standard error. The
command then continues.

To use a catalogue file, give `--catalogue`. The command then does not use the
cache. If the snapshot names a bundle, the catalogue must come from that bundle.
If the snapshot names no bundle, you must give `--catalogue`.

If this release cannot extract the catalogue from the cached bundle, the command
stops with exit code `3`. If the catalogue does not have a name that the decoder
uses, the command also stops with exit code `3`. If the command cannot use the
snapshot, the `--catalogue` file or the cache entry, it stops with exit code
`4`. If no catalogue matches the snapshot, it also stops with exit code `4`.

By default, the graph masks the values that can hold secrets or show when an
installer edited the logic. A masked value shows as `***`, with the length of a
text or a list. The graph does not mask names and descriptions. To write the
masked values verbatim, give `--reveal`. A revealed graph holds the integration
secrets, so keep the file private.

The graph JSON has the schema `ampio-logic-graph/1`.
[designer-logic.md](designer-logic.md#the-graph) describes the graph format and
the masking.

| Flag          | Default                                                                      | Meaning                                                                     |
| ------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `--snapshot`  | required                                                                     | Read the snapshot from this file.                                           |
| `--catalogue` | none                                                                         | Read the catalogue from this file. The command then does not use the cache. |
| `--reveal`    | off                                                                          | Write the masked values verbatim.                                           |
| `--out`       | none                                                                         | Write the graph to this file.                                               |
| `--cache-dir` | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                           |

For example:

```sh
ampio-mqtt logic decode --snapshot snapshot.json --out graph.json
ampio-mqtt logic decode --snapshot snapshot.json --catalogue catalogue.json
```

## `ampio-mqtt logic check`

`logic check` checks a logic graph and writes its findings. The command does not
connect to the broker. It reads the graph that `logic decode` writes.

Some checks apply the same rules as Designer. The other checks find structural
faults. Each finding tells if Designer applies the same rule. The finding
messages do not quote masked values, names or descriptions. The findings also
tell if the graph was revealed.

A finding does not change the exit code. If the command completes, the exit code
is `0`, also when the findings include errors. If the command cannot use the
`--graph` file, it stops with exit code `4`.

The findings JSON has the schema `ampio-logic-findings/1`.
[designer-logic.md](designer-logic.md#the-findings) describes the findings
format and each finding code.

| Flag      | Default  | Meaning                          |
| --------- | -------- | -------------------------------- |
| `--graph` | required | Read the graph from this file.   |
| `--out`   | none     | Write the findings to this file. |

For example:

```sh
ampio-mqtt logic check --graph graph.json
ampio-mqtt logic check --graph graph.json --out findings.json
```

## `ampio-mqtt logic analyze`

`logic analyze` captures the Designer logic from the live M-SERV, decodes it and
checks it in one run. It connects to the broker as the administrator account.
Like `logic snapshot`, it makes the M-SERV raise [bus event 254](bus-events.md).
The command does these steps in this order:

1. It downloads the web bundle from the host and keeps a copy in the cache.
2. It captures the snapshot.
3. It finds the catalogue of the bundle in the cache. If the cache does not have
   the catalogue, the command extracts it from the downloaded bundle. It then
   keeps the catalogue in the cache.
4. It decodes the snapshot into the logic graph and checks the graph.
5. It writes `snapshot.json`, `graph.json` and `findings.json` into the
   `--out-dir` directory.

`snapshot.json` has the format of the `logic snapshot` output. `graph.json` and
`findings.json` hold what `logic decode` and `logic check` write for that
snapshot, with the same `--reveal`. [designer-logic.md](designer-logic.md)
describes the format of each file.

Before the command downloads the bundle or connects to the broker, it prepares
the directory. If the directory or its parents do not exist, the command creates
them. It also creates a temporary file in the directory for each of the three
files. If the `--out-dir` path is empty or names a file, the command stops with
exit code `2`. If the command cannot create the directory or a temporary file,
it also stops with exit code `2`.

The command writes the three files only after steps 1 to 4 complete. It moves
each temporary file to its path. Each new file has mode `0600`, so only its
owner can read and write it. If one of steps 1 to 4 fails, or Ctrl-C stops the
command before step 5, the command removes the temporary files. The files in the
directory then do not change. If the command created the directory, the
directory stays. If the command cannot write a file or move it to its path, it
stops with exit code `2`. The files that it moved before then stay.

If the command cannot write the cache, it prints a warning on standard error.
The command then continues.

If the download, the connection or a reply fails, the command stops with exit
code `1`. If the initial discovery does not complete, it also stops with exit
code `1`. If this release cannot extract the catalogue from the bundle, the
command stops with exit code `3`. If the catalogue does not have a name that the
decoder uses, it also stops with exit code `3`. If the command cannot use the
cache entry, it stops with exit code `4`. A finding does not change the exit
code.

By default, the graph masks the values that can hold secrets or show when an
installer edited the logic, as `logic decode` does. To write the masked values
verbatim, give `--reveal`. The snapshot always holds the integration secrets
verbatim, so keep the directory private.

| Flag               | Default                                                                      | Meaning                                                            |
| ------------------ | ---------------------------------------------------------------------------- | ------------------------------------------------------------------ |
| `--host`           | `AMPIO_HOST`                                                                 | Broker host. The command also downloads the bundle from this host. |
| `--port`           | `AMPIO_PORT`, else port `1883`                                               | Broker port.                                                       |
| `--password-stdin` | off                                                                          | Read the password from standard input.                             |
| `--out-dir`        | required                                                                     | Write the three files into this directory.                         |
| `--reveal`         | off                                                                          | Write the masked values of the graph verbatim.                     |
| `--cache-dir`      | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                  |

For example:

```sh
ampio-mqtt logic analyze --host 192.0.2.10 --out-dir analysis
printf '%s\n' "$ADMIN_PASSWORD" | ampio-mqtt logic analyze --password-stdin --out-dir analysis
```

## `ampio-mqtt logic leaves`

`logic leaves` lists everything that a rule can name. The command does not
connect to the broker. The logic graph holds only the leaves that rules and
objects name. This list also holds the leaves that nothing uses, for example a
free button.

The command uses the catalogue of the snapshot as `logic decode` does, and it
takes `--catalogue` and `--cache-dir` in the same way. The exit codes are also
the same.

The list JSON has the schema `ampio-logic-leaves/1`. Its `leaves` array has one
entry for each leaf of each module, in the order of the device list.

The whole list of an installation can be large. To get only some leaves, give
the search flags. A leaf must then fit every flag that you give. A search
changes only the `leaves` array. If no leaf fits, the array is empty and the
exit code is `0`.

`--match` looks in the module name, the label, the channel name, the object
names and the leaf key. Case and accents do not count, so `lazienka` finds
`Łazienka`. If you give `--match` more than one time, each text must be found.
If no module has the `--module` mac, the command stops with exit code `2`.

[logic-changes.md](logic-changes.md#find-the-leaves) describes each field of an
entry and the `unread` array. The list holds names and macs, so keep the file
private.

| Flag          | Default                                                                      | Meaning                                                                     |
| ------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `--snapshot`  | required                                                                     | Read the snapshot from this file.                                           |
| `--catalogue` | none                                                                         | Read the catalogue from this file. The command then does not use the cache. |
| `--match`     | none                                                                         | Keep the leaves that hold this text. Repeat it for more texts.              |
| `--module`    | none                                                                         | Keep the leaves of the module with this factory mac, such as `0xC0DE`.      |
| `--role`      | none                                                                         | Keep the leaves with this role: `trigger`, `link` or `target`.              |
| `--out`       | none                                                                         | Write the list to this file.                                                |
| `--cache-dir` | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                           |

For example:

```sh
ampio-mqtt logic leaves --snapshot snapshot.json --out leaves.json
ampio-mqtt logic leaves --snapshot snapshot.json --match kitchen --match light --role target
```

## `ampio-mqtt logic plan`

`logic plan` turns a change file into a plan. A change file has the schema
`ampio-logic-change/1`. [logic-changes.md](logic-changes.md) describes the
change file, the preview and each refusal. The plan holds the exact bytes to
write. The command does not connect to the broker, and it does not write to a
module.

The command uses the catalogue of the snapshot as `logic decode` does.

The command writes the plan to the `--out` file with mode `0600`. It then prints
the preview of the plan and the line `Plan id: <id>` on standard output. The
preview says what each changed rule does. The id approves this plan and no
other. If `logic apply` will refuse the plan, the command also prints the
reason, and the exit code is `0`.

The text on standard output is for a person. The plan file is not. It can hold
alarm digits, so keep it private and do not show its content.

If a change must not be written, the command prints one line on standard error
and stops with exit code `5`. For example, the change file is not valid, or a
rule cannot be stored. The file at `--out` then does not change. If the command
cannot use an input file, it stops with exit code `4`.

| Flag          | Default                                                                      | Meaning                                                                     |
| ------------- | ---------------------------------------------------------------------------- | --------------------------------------------------------------------------- |
| `--snapshot`  | required                                                                     | Read the snapshot from this file.                                           |
| `--change`    | required                                                                     | Read the change from this file.                                             |
| `--catalogue` | none                                                                         | Read the catalogue from this file. The command then does not use the cache. |
| `--out`       | required                                                                     | Write the plan to this file.                                                |
| `--cache-dir` | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                           |

For example:

```sh
ampio-mqtt logic plan --snapshot snapshot.json --change change.json --out plan.json
```

## `ampio-mqtt logic apply`

`logic apply` writes a plan to the modules of the live M-SERV. It connects to
the broker as the administrator account. It reads the plan that `logic plan`
wrote.

Close Designer before a run, also on other computers, and keep it closed until
the run ends. The server cannot tell two writers apart. A Designer page that
stays open also holds the old rules, and its next save can put them back.

The command checks this itself. An open Designer page answers each read of a
module. If the command sees such an answer before its first write, it stops with
exit code `5`. A page that opens later does not stop the run. If the command
sees one, it prints a warning on standard error. Close that page before somebody
saves in it.

Without `--confirm`, the command writes nothing to a module. It asks each module
of the plan what it holds. Then it reads the installation and checks that the
plan still fits. It prints the preview, the line `Plan id: <id>` and the line
`Nothing was written.`

Read the preview. If it says what you want, run the command again with
`--confirm` and the id. The command then does these steps in this order:

1. It asks each module of the plan what it holds. Then it reads the installation
   and checks that the plan still fits.
2. It saves a backup of everything that the plan changes.
3. It asks each module of the plan again, and it stops if one of them changed.
   It then gives an open Designer page half a second to answer.
4. It writes the names of the new flags. Then it writes the links and the rules
   of one module after the other. After each write, it asks the written module
   what it holds and compares the answer with the plan. It compares the other
   modules of the plan in the device list.
5. It saves the names of the rules.
6. It reads the installation again. Then it prints the rules that the modules of
   the plan hold now, and the path of the backup.

The device list is a copy that the M-SERV holds. After a write, it shows what
was sent, also when the module did not store it. So the command asks the module
itself, which takes about one second each time. In step 1, it also asks each
other module whose rules the M-SERV did not read back after a save.

The backup is `backup-<UTC time>-<id>.json` in the `--backup-dir` directory, for
example `backup-20260102T030405Z-1a2b3c4d.json`. It has mode `0600`. If a file
with this name exists, the name of the new file gets a number. The backup can
hold alarm digits, so keep it private and do not show its content. To put it
back, use [`logic restore`](#ampio-mqtt-logic-restore). The backup stays in the
directory, also when the run stops before the first write.

The command prepares the directory before it connects, with and without
`--confirm`. If the directory or its parents do not exist, the command creates
them. If the command cannot create a file in the directory, it stops with exit
code `2`. If it cannot save the backup, it stops with exit code `2` and writes
nothing to a module.

The command uses the catalogue of the bundle that the plan names. If the cache
has neither the catalogue nor the bundle, the command downloads the bundle and
keeps it in the cache. If the M-SERV then serves another bundle, the command
stops with exit code `4`. Then make a new plan. If the cache has one of the two,
the command does not check which bundle the M-SERV serves. If the command cannot
use the plan file or the cache entry, it also stops with exit code `4`. If this
release cannot extract the catalogue from the bundle, the command stops with
exit code `3`.

The command stops with exit code `5` in these cases, and writes nothing:

- The `--confirm` id is not the id of the plan.
- The plan cannot be applied. The message gives the reason.
- A Designer page is open. Close every Designer page and run the command again.
- The installation changed after the snapshot of the plan. If a module of the
  plan changed, the message names it. Run `logic analyze` again and make a new
  plan.

If the download, the connection or a reply fails before the first write, the
command stops with exit code `1`. If a module does not answer, the message names
it. The command also stops with exit code `1` if the device list does not show
what a module answered. Then run the command again.

If the server does not confirm the save of the names, the command prints a
warning with the reason on standard error. The rules run, and the printed list
shows the names as they are now. If the last read fails or does not show the
rules of a module, the command also prints a warning. It then does not print the
rules. The exit code is `0` in both cases, because the modules hold the plan.

A plan can write names only, for example a new name for a rule. If the server
does not confirm the save of the rule names then, the exit code is `6`. If the
printed list shows the old names, run the command again. A write of names alone
starts no rule.

### A run that stops

If a write fails, the command stops with exit code `6`. It does not try again,
and it does not undo a write. It only asks each module of the plan once more
what it holds. Then it prints this report on standard error:

- The reason. If a module does not hold what was written, the reason names the
  rules, the links or the channel names. For the channel names, it also gives
  each channel that differs, without its name.
- The state of each module of the plan.
- The path of the backup.
- The `logic restore` command that undoes the run. The command writes nothing
  until you add `--confirm`. If you gave `--password-stdin`, the command has it
  too. Then give the password on standard input again.

The state is one of these:

- `unchanged`: the module holds what it held before the run.
- `written`: the module holds everything that the plan writes.
- `different`: the module holds a part of the change, or something else.
- `unknown`: the module did not confirm its last write, or it cannot be read.

A module that is `unknown` can still finish its last write. Wait a minute before
you run `logic restore`. If every module is `unchanged`, no restore is needed,
and the report has no command that undoes the run.

If the command that undoes the run stops because a restore changes nothing, the
rules are as before the run. Only an unused link or the name of a flag can
differ. For a module that is `unknown`, this answer counts only after the minute
of waiting.

Ctrl-C before the first write stops the command with exit code `130`. During the
writes, Ctrl-C stops the run as a failure does, with the same report and exit
code `6`. After all modules are written and read back, Ctrl-C does not change
the exit code `0`. If the plan writes names only, Ctrl-C during the save of the
rule names gives exit code `6`.

| Flag               | Default                                                                      | Meaning                                                                                      |
| ------------------ | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `--plan`           | required                                                                     | Read the plan from this file.                                                                |
| `--backup-dir`     | required                                                                     | Save the backup of this run in this directory.                                               |
| `--confirm`        | none                                                                         | Write, if this is the id that the preview printed.                                           |
| `--host`           | `AMPIO_HOST`                                                                 | Broker host. If the cache does not have the bundle, the command downloads it from this host. |
| `--port`           | `AMPIO_PORT`, else port `1883`                                               | Broker port.                                                                                 |
| `--password-stdin` | off                                                                          | Read the password from standard input.                                                       |
| `--cache-dir`      | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                                            |

For example:

```sh
ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups
ampio-mqtt logic apply --host 192.0.2.10 --plan plan.json --backup-dir backups --confirm 1a2b3c4d
```

## `ampio-mqtt logic restore`

`logic restore` puts the modules of a backup back. It connects to the broker as
the administrator account. It reads the backup that `logic apply` or an earlier
`logic restore` saved.

Close Designer before a run. If a Designer page is open, the command refuses as
[`logic apply`](#ampio-mqtt-logic-apply) does.

Without `--confirm`, the command writes nothing to a module. It asks each module
of the backup what it holds. Then it reads the installation and finds what the
restore changes now. It prints the preview, the line `Restore id: <id>` and the
line `Nothing was written.` If a module does not answer, the command stops with
exit code `1`.

Read the preview. It shows every rule that disappears or comes back, also a rule
that somebody made after the backup. If it says what you want, run the command
again with `--confirm` and the id.

The id fits the backup and the installation as the preview showed them. The time
of the run does not change it. If the installation changed after the preview,
the id does not fit any more. The command then prints the new preview with its
id, writes nothing and stops with exit code `5`.

With the right id, the command writes with the same steps as `logic apply`. It
saves a new backup in the `--backup-dir` directory first, so you can undo a
restore too. The warnings, the report of a run that stops and Ctrl-C are also
the same. The report then shows one more command, which goes on with the stopped
restore.

A restore has these limits:

- It puts the old rules of a module back in place of all its rules.
- It adds the links that the old rules need. A link that no rule uses can stay,
  and it does nothing.
- It clears the name of a flag that the run claimed. It keeps the name if a rule
  on another module uses the flag, or if rules that cannot be read can use it.
  It also keeps the name if somebody gave the flag a room or a device type.
- A restore of a restore does not bring such a flag name back.
- It keeps a name that somebody changed or cleared after the run.

The command stops with exit code `5` when the restore must not be written. For
example, the restore changes nothing, or the module has another type or address
now. Another example is a module that holds a
[protected rule](logic-changes.md#protected-rules) that the save can start. If a
module cannot be written by this release, the command prints the preview and the
reason, and it also stops with exit code `5`.

The command uses the catalogue of the bundle that the backup names. It finds or
downloads the bundle as `logic apply` does. If it must download the bundle and
the M-SERV serves another one, the command stops with exit code `4`. Then run
the command on the machine where the backup was made, because its cache has the
bundle. The other exit codes are the same as for `logic apply`.

| Flag               | Default                                                                      | Meaning                                                                                      |
| ------------------ | ---------------------------------------------------------------------------- | -------------------------------------------------------------------------------------------- |
| `--backup`         | required                                                                     | Read the backup from this file.                                                              |
| `--backup-dir`     | required                                                                     | Save the backup of this run in this directory.                                               |
| `--confirm`        | none                                                                         | Write, if this is the id that the preview printed.                                           |
| `--host`           | `AMPIO_HOST`                                                                 | Broker host. If the cache does not have the bundle, the command downloads it from this host. |
| `--port`           | `AMPIO_PORT`, else port `1883`                                               | Broker port.                                                                                 |
| `--password-stdin` | off                                                                          | Read the password from standard input.                                                       |
| `--cache-dir`      | `$XDG_CACHE_HOME/ampio-mqtt/catalogue`, else `~/.cache/ampio-mqtt/catalogue` | Directory of the catalogue cache.                                                            |

For example:

```sh
ampio-mqtt logic restore --host 192.0.2.10 --backup backups/backup-20260102T030405Z-1a2b3c4d.json --backup-dir backups
```

## `ampio-mqtt module`

The `module` commands act on one CAN module of the live M-SERV. `module restart`
restarts a module.

## `ampio-mqtt module restart`

`module restart` prints the outputs and flags of one module that are on, and its
covers. It restarts the module only when you give `--confirm`. `--module` takes
the factory mac, as `logic leaves --module` does. For `module restart`, the `0x`
is optional.

An output or a flag with an object but without a known state is in the list
`State not known`. An entry such as `output 3 (channel only)` is the channel of
an on/off output or flag. The library reads no object from that channel. The
object can be missing in the app, hidden or of another type, such as a dimmer.
The number is the one in the sentences of `logic plan`. The broker must hold a
state of the channel, or the list does not show it. Covers, dimmed outputs and
analog flags that are hidden, have no object in the app or have a type unknown
to this library are not listed.

The list shows the last states that the M-SERV reported, so a module that
restarted a moment ago can differ. If some objects of the installation cannot be
read, the command says that they can be on this module. The command asks for the
state of every object when it connects, so the M-SERV raises
[bus event 254](bus-events.md).

Without `--confirm`, the command does not send the restart message, and the exit
code is `0`. With `--confirm`, the command prints the same list and then sends
the restart message one time. After the broker accepts the message, the command
waits up to 30 seconds for the module to show the restart. If the module shows
it, the command prints `restarted` and the exit code is `0`.

The effects of a restart are measured on a relay module, type 4 with
protocol 23. Its outputs and on/off flags come back off, and its cover positions
are lost. This module also starts its rules again. So a rule with a true
trigger, or a `negation` rule with a false trigger, can run without a change of
that state. Nobody measured the effects on other types.
[panel-writes.md](panel-writes.md#module-restart) describes the restart.

Modules that share an override mac are not in the catalogue. If such modules
exist and the command does not find the module in the CAN group, it stops with
exit code `5`. The installer fixes this in Designer. In all other cases, if no
module has the `--module` mac, the command stops with exit code `2`. If the
module is the M-SERV or is outside the CAN group, it stops with exit code `5`
and does not print the list. If the connection fails or the initial discovery
does not complete, it stops with exit code `1`.

Before the command sends the restart message, it looks at the module list again.
If this module is gone, or its macs or its CAN group changed, the command does
not send the message. It stops with exit code `5`, and you can run the command
again.

Exit code `6` applies from the moment the command starts to send the restart
message until the module shows the restart. In that time, a failure or Ctrl-C
gives exit code `6`. The module can have restarted, so check it before you run
the command again. On a type other than the measured one, the command can give
exit code `6` although the module restarted. After the module shows the restart,
a failure or Ctrl-C while the connection closes gives exit code `0`.

| Flag               | Default                        | Meaning                                |
| ------------------ | ------------------------------ | -------------------------------------- |
| `--module`         | required                       | The factory mac, such as `0xC0DE`.     |
| `--confirm`        | off                            | Restart the module.                    |
| `--host`           | `AMPIO_HOST`                   | Broker host.                           |
| `--port`           | `AMPIO_PORT`, else port `1883` | Broker port.                           |
| `--password-stdin` | off                            | Read the password from standard input. |

For example:

```sh
ampio-mqtt module restart --host 192.0.2.10 --module 0xC0DE
ampio-mqtt module restart --host 192.0.2.10 --module 0xC0DE --confirm
```

## Exit codes

| Code  | Meaning                                                                                                                                                                         |
| ----- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`   | The command completed.                                                                                                                                                          |
| `1`   | The broker or the M-SERV refused, dropped or did not answer a connection, a request or a download, or another error stopped the command.                                        |
| `2`   | A flag, a setting or a topic is missing or wrong, or an output file or directory cannot be created, opened or written.                                                          |
| `3`   | This release cannot extract the catalogue from the Designer bundle, or the catalogue does not have a name that the decoder uses. A later release can read the bundle.           |
| `4`   | An input file or a cache entry cannot be used. It is unreadable, its format is unknown, its content is not a valid snapshot, graph, plan or backup, or no catalogue matches it. |
| `5`   | The change or the restore must not be written, or its id is wrong. Nothing was written. Or the restart is refused, and the restart message was not sent.                        |
| `6`   | A write did not complete, or Ctrl-C stopped it. A module can have changed. Or the restart message can have been sent, and the command has no proof of the restart.              |
| `130` | Ctrl-C or another interrupt stopped the command.                                                                                                                                |
