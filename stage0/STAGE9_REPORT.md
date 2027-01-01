# Stage 9 — the adviser gates the autos. Demo only.

Base: 646da15, on top of the Telegram block. VERSION is 2026.12.31-stage9.
MANAGER_MODE stays the literal "shadow". The desk switch in manager_mode.txt defaults off.
A missing file is off. A restart does not turn it on. Live sends the same decision the log already writes.

The adviser does not send. Fast pairs use the 5-minute swing and the 15-minute day. Slow pairs, including US30, use the 15-minute swing. The last five minutes are not the side.
An auto against the adviser, or with an unknown adviser, does not send. No book, a quiet book, a spread wider than the stop, an unknown brief, or a brief against the side does not send.
A click still sends. A symbol with no terminal match does not raise, and it does not send.

SWING is on the page with a switch. A send is horizon SWING, one SENT line, auto true. A finished swing is not re-armed. A tight stop that is hit does not fall back, and a stop is not widened.
Structure rows are not cut by the 30-second rule. Fast rows still are. The desk auto stays unarmed. Telegram is unchanged.

Not the running desk until Install_ZEUS_Stage0.bat is run.
