# Stage 2 — one auto trader

Base: edb3a0b. VERSION 2026.12.31-stage2. MANAGER_MODE shadow.
No auto switch was turned on. Risk 200 and max 400 are unchanged. Private daily loss is unchanged.

The only automatic sender left is signals_page._auto_pass. It is off unless zeus_auto.json says armed. Its chooser still returns no row, so it does not pick a trade by itself. When a row is chosen, it still refuses if one trade is larger than the max, if that symbol already has a position, or if open risk is already at the max.

These used to send with no click. They now write advice and do not call the broker:

- signals_page._scalp_auto_send (off unless scalp_auto.txt says on)
- signals_page._switch_send, used by _switch_pass, _switch_adds, and _sweep_switch (row switches default off)
- telegram_alert.announce via _submit for "Scalp auto." and "Iceberg auto." (off unless telegram.txt says on)
- native_auto_dispatcher.V19NativeAutoDispatcher.tick (even if acceptance is armed)
- v1_demo_execution_bridge.V1DemoExecutionBridge.tick

Still send, because a person or the private book asked:

- the row click and the send box: submitOrder -> /api/v19/owner-order/submit
- a Telegram CONFIRM
- the fast-lot button
- private_book, when its own arm is on (default off)

The manager does not send.

One SENT line per ticket in signal_live.jsonl. auto is true only for the desk auto. A second write of the same ticket is dropped.

Not changed, and not new-order autos: _sweep_restop, a scratch close, cancelling a working switch limit, extreme break-even after a manual extreme click, and a trail that was already armed. This tree has no magic 900001.

Not the running desk. Do not run Open_ZEUS_Desktop.bat.
Header must read ZEUS 2026.12.31-stage2 · MANAGER shadow.
