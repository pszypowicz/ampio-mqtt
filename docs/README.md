# ampio-mqtt protocol notes

These notes are for the reader who needs more than the source comments. They
answer "what shape comes back", "which id is replacement-stable", and "what else
is reachable". Each file covers one subject.

Wire behavior documented here is verified against the baseline install (see the
README's supported versions). Claims that are still open are the marked case -
the text says in place exactly what is unverified.

| File                                               | Subject                                                                                                                                                                                                      |
| -------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [`protocol.md`](protocol.md)                       | Topic map: the two trees, discovery requests, response topics, the description-record pair, and live state.                                                                                                  |
| [`commands.md`](commands.md)                       | The `/api` verb vocabulary, the client method behind each verb, the state-echo confirmation, and the cover and scene notes.                                                                                  |
| [`panel-writes.md`](panel-writes.md)               | The raw CAN output frame for panel status LEDs, relays, and open-collector outputs. Also the panel buzzer, the panel colors, the touch lock, module identify, the module restart, and the cover roller lock. |
| [`designer-surfaces.md`](designer-surfaces.md)     | The legacy CAN bridge endpoints and every surface the Designer itself uses, the flag write frames and the save of the logic included.                                                                        |
| [`bus-events.md`](bus-events.md)                   | Bus events: how to raise one, how to receive one, and which tier gets which.                                                                                                                                 |
| [`events.md`](events.md)                           | The typed event stream: subscription patterns, what each event announces per tier, ordering, and the terminal signals.                                                                                       |
| [`account-tiers.md`](account-tiers.md)             | The two client classes, what each serves, and the M-SERV facts behind the split.                                                                                                                             |
| [`identity.md`](identity.md)                       | Which id is which - `mac` vs `mac_global`, `id` vs `funkcja` vs `address`, replacement-stable vs hardware-ordered.                                                                                           |
| [`visibility.md`](visibility.md)                   | Hidden rows and the door, the `params` bit enum, the read-only and bell markers, and deletion on the wire.                                                                                                   |
| [`description-records.md`](description-records.md) | The description record in each module: the Matter tag, the location pointer, the list reply, the join rule, the sweep, the module record, capabilities, panel settings, and cover parameters.                |
| [`classification.md`](classification.md)           | The classification model, the wire notes the code tables cannot carry, the consumer-CI key contract.                                                                                                         |
| [`raw-channel-bridge.md`](raw-channel-bridge.md)   | The `ampio/from/<MAC>/state/...` parallel topic surface. What is bridged today and what is not.                                                                                                              |
| [`discovery-flow.md`](discovery-flow.md)           | What `connect()` does, what runs automatically vs on demand, LAN discovery, and the connection liveness counters.                                                                                            |
| [`lan-discovery.md`](lan-discovery.md)             | What the M-SERV publishes over mDNS and DHCP, and why the config flow's unique id comes from a probe of the broker instead.                                                                                  |
| [`command-line.md`](command-line.md)               | The `ampio-mqtt` command: each command, flag, default and exit code, the credentials, and the compatibility rule.                                                                                            |
| [`designer-logic.md`](designer-logic.md)           | The logic an installer builds in Designer: the snapshot, the graph, the masking, the findings, and where the graph differs from Designer's view.                                                             |
| [`logic-changes.md`](logic-changes.md)             | A change of the Designer logic: the list of leaves, the change file, each writable form, the preview, the write, the restore and each refusal.                                                               |
| [`untapped-surfaces.md`](untapped-surfaces.md)     | Reachable but unconsumed surfaces, each with a self-contained description and a link to its work-tracking notes.                                                                                             |
