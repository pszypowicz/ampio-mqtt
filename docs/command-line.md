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
`uvx --from 'ampio-mqtt>=0.81.0' ampio-mqtt`.

## Credentials

A command that connects to the broker reads these settings. Its own table lists
the flags it takes. `logic snapshot` and `logic analyze` connect as the
administrator account, so they take no account setting. `logic catalogue` does
not connect to the broker. It reads only the host. `logic decode` and
`logic check` read only files, so they take no setting. A flag wins over its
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

`logic catalogue`, `logic snapshot`, `logic decode` and `logic check` write JSON
to standard output as UTF-8. To write the JSON to a file, give `--out`. The
command creates a temporary file in the directory of that path. It creates this
file before it reads an input file, downloads a bundle or connects to the
broker. If the path is empty or names a directory, or the command cannot create
the file, it stops with exit code `2`. If it cannot write the file or move it to
the path, it also stops with exit code `2`. When the command completes, it moves
the temporary file to the path. The new file has mode `0600`, so only its owner
can read and write it. If the command fails or Ctrl-C stops it, the command
removes the temporary file. The file at the path then does not change.

`logic analyze` does not write to standard output and does not take `--out`. It
writes three files into the `--out-dir` directory.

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

## Exit codes

| Code  | Meaning                                                                                                                                                               |
| ----- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `0`   | The command completed.                                                                                                                                                |
| `1`   | The broker or the M-SERV refused, dropped or did not answer a connection, a request or a download, or another error stopped the command.                              |
| `2`   | A flag, a setting or a topic is missing or wrong, or an output file or directory cannot be created, opened or written.                                                |
| `3`   | This release cannot extract the catalogue from the Designer bundle, or the catalogue does not have a name that the decoder uses. A later release can read the bundle. |
| `4`   | An input file or a cache entry cannot be used. It is unreadable, its format is unknown, its content is not a valid snapshot or graph, or no catalogue matches it.     |
| `130` | Ctrl-C or another interrupt stopped the command.                                                                                                                      |
