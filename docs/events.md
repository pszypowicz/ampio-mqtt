# The event stream

One stream carries every object, module, admission, sweep, bus and connection
change the library learns, in the order the library produced it. `server_info`
changes without an event, and so does a module's `last_seen` when an object push
moves it. A consumer reads both on demand. Every event is a frozen dataclass
whose fields are read-only. What an event announced stays true, no matter how
late a listener processes it. Current state is in `client.objects`, and on an
`AmpioAdminClient` also in `client.modules`. Listeners are consumer code. A
listener whose call fails with an exception is logged, and the other listeners
still run. A message whose processing fails is dropped, and the connection stays
up.

The docstrings in [`src/ampio_mqtt/events.py`](../src/ampio_mqtt/events.py) are
the authoritative contract for each class. This page is the map.

## Subscribing

```python
from ampio_mqtt import ModuleRemoved, ObjectRemoved, ObjectUpdated

client.subscribe(on_any_event)  # the whole stream
client.subscribe(on_object, of=ObjectUpdated)  # one class, typed callback
client.subscribe(on_gone, of=(ObjectRemoved, ModuleRemoved))
client.subscribe(on_135, of=ObjectUpdated, object_id=135)  # one object

unsubscribe = client.subscribe(on_object, of=ObjectUpdated)
unsubscribe()  # deregister
```

A bare subscription receives every `ClientEvent`. `StoreEvent` is the union of
the classes one inbound message can produce. `ClientEvent` adds
`RecordSweepCompleted` and the three connection events. `of` narrows the
subscription and, for a single class, types the callback parameter precisely.
`object_id` narrows further, to one object's events, and dispatches in O(1) of
the count of such registrations. This shape fits a consumer with one listener
per object. It applies only to the classes that carry `.object`
(`ObjectUpdated`, its `ObjectAdded` subclass, and `ObjectRemoved`). Any other
combination, or an empty `of`, fails with `AmpioValueError` at registration
time.

## What arrives

| Event                  | Announces                                                                                                                                                                                                                                                                                                                                     | Tiers      | Terminal |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ---------- | -------- |
| `ObjectUpdated`        | An object's state or metadata changed (live push, raw edge, snapshot correction, or a changed catalogue row).                                                                                                                                                                                                                                 | both       | no       |
| `ObjectAdded`          | An object's first event: initial discovery, a later catalogue addition, or re-creation after eviction. It subclasses `ObjectUpdated`, so `of=ObjectUpdated` subscriptions receive it too. `of=ObjectAdded` narrows to appearances alone.                                                                                                      | both       | no       |
| `ObjectRemoved`        | The catalogue stopped listing an object, or the door stopped admitting it: the hidden bit set, or the leaf cleared.                                                                                                                                                                                                                           | both       | no       |
| `NotConfigured`        | The set of rows the admission door refuses changed. Carries the `(id, name)` pairs of the leafless object rows in `leafless`, the pairs of the object rows whose leaf the library cannot read in `unrecognized`, and the `(mac, ids)` pairs of the shared override macs in `collisions`. Three empty sides mean the door refuses nothing now. | both       | no       |
| `ModuleUpdated`        | A module appeared in or changed in the module list, its diagnostics broadcast arrived, or its `online` value changed. A silence of the module state messages also changes `online`, to None. There is no separate addition event.                                                                                                             | admin only | no       |
| `ModuleRemoved`        | The module catalogue stopped listing a module, or the mac collision door stopped admitting it.                                                                                                                                                                                                                                                | admin only | no       |
| `RecordSweepCompleted` | A `resolve_records()` pass finished. Carries the `RecordSweep` it returned.                                                                                                                                                                                                                                                                   | admin only | no       |
| `BusEventRaised`       | Ampio logic raised a bus event (1-65535).                                                                                                                                                                                                                                                                                                     | admin only | no       |
| `AvailabilityChanged`  | The broker connection came up or went down (never for a `disconnect()`). `AmpioClient.available` holds the current value.                                                                                                                                                                                                                     | both       | no       |
| `AuthFailed`           | The broker rejected the credentials after `connect()`. The signal to run a reauthentication flow.                                                                                                                                                                                                                                             | both       | yes      |
| `ConnectionDied`       | The connection loop crashed. Only a fresh `connect()` recovers.                                                                                                                                                                                                                                                                               | both       | yes      |

`ObjectAdded` subclasses `ObjectUpdated`. A `match` statement that destructures
the stream must put its `case ObjectAdded():` arm before
`case ObjectUpdated():`. In the reverse order, every `ObjectAdded` matches the
`ObjectUpdated` arm first, and the `ObjectAdded` arm never runs.

"Admin only" marks the events `AmpioAdminClient` alone receives - see
[`account-tiers.md`](account-tiers.md). A standard account can still _raise_ bus
events (`set_event`), but it never receives them.

`NotConfigured` reports the whole state of the admission door on every change of
any side. A first refusal reports it, and so does the reply that clears the last
refused row. If a consumer raises a notice on the fault, it must take the notice
down when every side arrives empty. The clearance is the only signal that covers
every fix. A Designer row that gains a leaf also fires `ObjectAdded`. A Designer
row that the installer deletes fires nothing else, because the door never
admitted it. Only an admin session ever sees a non-empty `collisions`, because
the module list is admin-only.

The installer fixes a `leafless` row and a collision in Designer. A library
version that reads the leaf shape admits an `unrecognized` row, so a consumer
can ask the user for a bug report instead. A refused row is still in the
catalogue, although it is not in `objects`. Thus a consumer that removes the
entities of deleted rows must keep the ids on both object sides.

## Ordering and the terminal events

The contract lives on the `ampio_mqtt.events` module docstring and the event
classes themselves. In short: a removal follows the updates the same catalogue
reply produced. `AvailabilityChanged(False)` precedes a terminal `AuthFailed` or
`ConnectionDied`. After a terminal event, only a fresh `connect()` continues,
and a genuinely changed password means a new client.

A terminal event fires once, and the stream does not replay it. If the loop
stops while `connect()` still waits for discovery, `connect()` raises
`AmpioAuthError` or `AmpioConnectionError`. A listener that subscribed before
`connect()` receives the event as well. A consumer thus needs no listener of its
own during setup to see the stop.

A catalogue reply can also make a held retained value routable, and that value
lands after the removals of its batch. One reply can therefore dispatch
`ObjectAdded`, then `ObjectRemoved`, then `ObjectUpdated`. The trailing update
carries an earlier raw message that only the fresh routing table can place, so
it is not an update the reply produced. It never names an id the same batch
removed, because the routing table drops an evicted object first. An object that
the reply moves to another channel is different. Its own `ObjectUpdated` carries
the last value of the new channel, so that value comes before the removals.

An evicted object that later reappears follows the same first-event rule as
initial discovery. The eviction dispatches `ObjectRemoved`. The catalogue reply
that re-creates the id dispatches `ObjectAdded`, not `ObjectUpdated`, because
the store held nothing for that id in between.

## Delivery context

Events dispatch synchronously on the loop that ran `connect()`. Most arrive from
the connection task's message handling. An explicit call such as
`resolve_records()` dispatches from the caller's own task instead. Either way it
is the same loop, so a listener gets the same ordering guarantees on both paths.
