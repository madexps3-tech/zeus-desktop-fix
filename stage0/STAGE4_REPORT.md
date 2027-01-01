# Stage 4 — the desk knows the market

Base: c0859ef. VERSION 2026.12.31-stage4. MANAGER_MODE shadow.
No auto switch was turned on. No risk number was changed. A row is not hidden and its button is not changed. Against the M15 is recorded. It does not refuse a trade and it does not change the size.

One brief per symbol per session (Asia, London, New York) in market_brief.json. The same session is not written again. The weekly brief is kept until the next week. A missing book is "unknown". No flip and no pull in five minutes is "no one confirmed".

Every row's market field is the M15 headline the manager reads. Older than 120 seconds is unknown. Alignment is with, against, or unknown, from the manager's rule. It is shown on the row.

A ready row stores context.reason on the SENT line and the paper line: "with the M15", "against the M15", or "M15 unknown", plus buyers, sellers, wall, flip, or none.

Not the running desk. Do not run Open_ZEUS_Desktop.bat.
Header must read ZEUS 2026.12.31-stage4 · MANAGER shadow.
