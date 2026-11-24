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
`uvx --from 'ampio-mqtt>=0.80.0' ampio-mqtt`.

## Credentials

A command that connects to the broker reads these settings. Its own table lists
the flags it takes. The `logic` commands connect as the administrator account,
so they take no account setting. A flag wins over its environment variable.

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

## Exit codes

| Code  | Meaning                                                                                                                                  |
| ----- | ---------------------------------------------------------------------------------------------------------------------------------------- |
| `0`   | The command completed.                                                                                                                   |
| `1`   | The broker or the M-SERV refused, dropped or did not answer a connection, a request or a download, or another error stopped the command. |
| `2`   | A flag, a setting or a topic is missing or wrong, or an output file cannot be opened.                                                    |
| `3`   | The Designer bundle changed shape, so this release cannot read its catalogue. A later release can read it.                               |
| `4`   | An input file cannot be used. It is unreadable, its format is unknown, or no catalogue matches it.                                       |
| `130` | Ctrl-C or another interrupt stopped the command.                                                                                         |
