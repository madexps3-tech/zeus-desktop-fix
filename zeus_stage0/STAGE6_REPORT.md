# Stage 6 — a report, and the old launcher cannot overwrite this

Base: 607c5f0. VERSION stays 2026.12.31-stage5. MANAGER_MODE shadow.
The stage installer was not changed. No auto switch was turned on. No risk number was changed. No row was hidden.

The report is `python -m zeus3.v19.report`. It reads signal_live.jsonl CLOSED lines and signal_paper.jsonl PAPER lines. It does not read WIN or LOSS. An empty log prints "no results yet". It does not send and it does not change a ticket.

Open_ZEUS_Desktop.bat no longer downloads commit 3e3f7485. It prints "This launcher is old. Use Install_ZEUS_Stage0.bat from the stage zip." and exits. The file was not deleted.

Not the running desk. Do not run Open_ZEUS_Desktop.bat.
