# Stage 7 — the old launcher cannot overwrite the desk

Base: 1ec6865. VERSION is 2026.12.31-stage7. MANAGER_MODE stays shadow.
No auto switch was turned on. No risk number was changed. The manager rules were not changed.

Every .bat at the root of the branch that downloaded or unpacked source now prints
"This launcher is old. Use Install_ZEUS_Stage0.bat from the stage zip." and exits.
None of those files were deleted. Install_ZEUS_Stage0.bat was not turned into that refusal.

The installer file list now includes src/zeus3/v19/report.py. The desk header reads
ZEUS 2026.12.31-stage7 · MANAGER shadow.

The report still does not send.
