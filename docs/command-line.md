# Command line

The wheel installs one command, `ampio-mqtt`. In a clone, run it with
`uv run ampio-mqtt`. Without a clone, run it with `uvx ampio-mqtt`. Every
command also takes `-h` and `--help`, which print its help.

## Compatibility

The command line changes only by addition. A new release can add a command, a
flag or an exit code. A release does not remove or rename a command or a flag,
and it does not change a default. A release also does not remove an exit code or
change its meaning. The `probe` message lines and the `--outfile` lines also
keep their format.

This rule is an exception to the beta rule in the README. The Python API follows
the beta rule. When you import the library, pin an exact version.

A consumer that only runs the command line can pin a floor, for example
`uvx --from 'ampio-mqtt>=0.80.0' ampio-mqtt`.

## Credentials

Each command that connects to the broker reads the same settings. A flag wins
over its environment variable.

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
| `--duration`        | `15`                           | Seconds to listen.                                                          |
| `--max`             | `0`                            | Stop after this many messages. 0 means no limit.                            |
| `--outfile`         | none                           | Append each message to this file.                                           |
| `--max-payload`     | `200`                          | Payload characters per printed line. 0 prints the whole payload.            |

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
carriage return and a tab show as `\\`, `\n`, `\r` and `\t`. A byte that is not
valid UTF-8 shows as `\x` and two hex digits. `--max-payload` counts the
characters of this text.

## Exit codes

| Code  | Meaning                                                       |
| ----- | ------------------------------------------------------------- |
| `0`   | The command completed.                                        |
| `1`   | The broker refused, dropped or did not answer the connection. |
| `2`   | A flag, a setting or a topic is missing or wrong.             |
| `130` | The run was interrupted, for example with Ctrl-C.             |
