# Stage 3 — no other path moves a ticket the manager owns

Base: a2e46f0. VERSION 2026.12.31-stage3. MANAGER_MODE shadow.
No auto switch was turned on. No risk number was changed.

These refuse a ticket in signal_tickets.json whose owner is manager, or an allow-list chart that still has no owner field. Manual, private, blank, and a ticket that is not in the file are not the manager's. The line, once per ticket per reason, is: Advice. The manager owns this ticket. Nothing was sent.

- signals_page._sweep_restop
- signals_page._sweep_scratch_fill
- signals_page.protect_extreme_tickets
- the leave trail (reason LEAVE TRAIL, including its close)
- the page sweepRestop (reason SWEEP on a modify)
- trailing_runtime, when the lifecycle has a ticket id. An armed trail is not disarmed.

A stop farther from the entry than the current stop is refused everywhere, including the manager when it is later turned live. The line is: Refused. The stop would be wider. Nothing was sent.

Still send: a row click, the send box, a clicked partial, break-even, or close, a Telegram CONFIRM, and private_book on its own tickets. A wider stop is still refused on those stop edits.

Not the running desk. Do not run Open_ZEUS_Desktop.bat.
Header must read ZEUS 2026.12.31-stage3 · MANAGER shadow.
