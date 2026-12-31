Stage 1 logging. VERSION 2026.12.31-stage1. MANAGER_MODE stays shadow.

Diff against 5943815: zeus_stage0/stage1_vs_5943815.diff
Tests: python -m pytest tests/test_stage1_logging.py tests/test_manager_replacement.py -v
46 passed (14 stage 1, 32 stage 0). Output is pytest-v.txt.

Paper is a new log, signal_paper.jsonl, written by note_paper. It is not log_desk and not state_tape. log_desk marks a replaced level watch as REPLACED and does not score a fill, a spread, or an expiry. state_tape does not take the spread off and it banks on structure plus the book, not on the stop, the target, or the 24 hour clock.

Real CLOSED waits while history is not ready. A cancelled limit (history was read, no exit deal) is written at once as order cancelled, fill false. A position with no exit deal retries for 10 minutes, then CLOSED with price null and note "history not ready after retries". An entry deal is never the exit price. Backfill: python -m zeus3.v19.backfill_closes from the ZEUS folder. It does not overwrite a line that already has a price.

No auto switch was turned on. No risk number was changed. This is not the running desk. Do not run Open_ZEUS_Desktop.bat. After Install_ZEUS_Stage0.bat the header must read ZEUS 2026.12.31-stage1 · MANAGER shadow.
