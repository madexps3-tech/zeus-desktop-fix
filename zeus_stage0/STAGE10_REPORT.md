# Stage 10 — the 30-second rule has to last 30 seconds

Base: 44e3cf4. VERSION stays 2026.12.31-stage9. MANAGER_MODE stays shadow.
The header stays ZEUS 2026.12.31-stage9 · MANAGER off.
The desk auto stays unarmed. No risk number was changed. Telegram was not touched.

flow_against is true only when the samples cover 30 seconds, there are at least two, every delta in that window is against, and the window has an opposing flip or a sided pull. One sample does not confirm. A zero, a missing delta, or a sample with the trade breaks it. The clock starts again from the next against sample.

manager_flow.json is read on start. Samples older than 30 seconds are dropped.

An add uses its base row. UNFINISHED ADD, PULLBACK ADD and SWING ADD are structure rows. A fast add stays fast.

tend passes a real structure fail: the adviser flipped against, a close back through the level (4-hour for SWING and INTERDAY, 15-minute for UNFINISHED, PULLBACK and SWEEP), or half the best open profit was given back and the adviser is no longer with the trade. In profit that banks. Under 0.5R the original stop stays. The switch still does not send while it is off.

Not the running desk until Install_ZEUS_Stage0.bat is run.
