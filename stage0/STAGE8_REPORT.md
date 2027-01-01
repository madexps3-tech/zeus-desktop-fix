# Stage 8 — row switches send again, on demo

Base: 443f0c0. VERSION stays 2026.12.31-stage7. MANAGER_MODE stays shadow.
The desk auto stays unarmed. No risk number was changed.

_switch_send places the order again when that symbol and chart are on, and the row rules already passed. Off writes advice and does not send. One SENT line per ticket, auto true, with the chart name.

_scalp_auto_send sends when scalp_auto.txt is on. Off stays off.
The Telegram scalp and iceberg path does not send. On or off in telegram.txt makes no difference. It says "Advice. Not sent. Only the desk auto sends."

The manager does not send. _auto_choose still returns nothing. A finished sweep is not sent again. A wider stop is still refused. Another path still does not move a ticket the manager owns.

Not the running desk until Install_ZEUS_Stage0.bat is run.
