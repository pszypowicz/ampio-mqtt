# Bus events

This page continues [`protocol.md`](protocol.md).

Events are logical signals numbered 1-65535 that Ampio's own logic raises and
reacts to. A wall-panel press can raise one, and a scenario can be bound to one.
They are independent of objects - an event carries no state, and it drives
whatever logic the installer bound to it.

| Direction | Topic / payload                                  |
| --------- | ------------------------------------------------ |
| Raise     | `ampio/control/<user>/api` ← `/api/setEvent/<n>` |
| Receive   | `ampio/from/<MAC>/event` → `<n>`                 |

`AmpioClient.set_event(n)` raises an event. A number outside 1-65535 raises
`AmpioValueError`. An `AmpioAdminClient` receives each event as
`BusEventRaised`, which carries `event_number` and `mac`.

The MAC on a received event identifies what raised it. A panel press carries the
module's own address. An event injected through the command surface carries the
M-SERV's (`1` by default).

The two directions are gated differently:

- **Raising** works on both account tiers, and nothing bounds it. The Ampio app
  shows a per-user rights list per event, but that list is not enforced here. A
  standard account can raise an event that its rights list does not grant.
  Because the logic behind an event can drive anything, this is how an account
  reaches objects it cannot command directly.
- **Receiving** is administrator-only. It rides the raw tree. A standard account
  that holds the event's right still sees nothing - not on the raw tree, and not
  anywhere in its own namespace.

On the CAN side an event is frame type `0x2B` with a 16-bit little-endian
number, low byte first. The frame is `FE 2B BD 00` for 189 and `FE 2B BD BD`
for 48573. A legacy 8-bit event is one whose high byte is zero.

Does logic bound to an 8-bit event also fire for a 16-bit event that shares one
of its bytes? No. Logic bound to an event matches the full 16-bit value. A rule
bound to event 189 (`0x00BD`) does not fire for `0xBDBD` or `0xBD00`. This holds
on the M-DOT firmware. Other firmware is unverified.

**The M-SERV raises event 254 from its own MAC when a client sends a `states`
request**, on both account types. That is the empty message on
`ampio/control/<user>/states`, which asks for the state of every object. These
requests do not raise it:

- `devices`, `params_devices`, `groups`, `group_devices` and `scenes` on the
  `data` surface
- `devices`, `locations`, `data`, `flag_conditions` and `scenes` on the `config`
  surface
- the `info` request
- `device_api/to/list` and `device_api/to/<mac>/get_data`

`connect()` and `refresh()` send one `states` request each. So does every
reconnect, and every pass of `refresh_interval` while the broker is connected.
`logic snapshot`, `logic analyze` and `module restart` call `connect()`, so they
raise the event. `LogicWriter`, and with it `logic apply` and `logic restore`,
sends no `states` request. A client that only listens does not cause the event.

An enabled rule that hears event 254 can therefore run when such a client
connects. A consumer that only cares about panel presses must filter on the
originating MAC, and must not treat every event as user intent.
