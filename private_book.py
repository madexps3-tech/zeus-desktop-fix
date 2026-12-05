"""Private account. Not an FTMO book. Gold is the measured book. Bitcoin is the weekend test."""

from __future__ import annotations

import json
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

ROWS = {("RESPONSIVE", "RESPONSIVE"), ("UNFINISHED", "REVISIT")}
BANK = 0.90
NZ = ZoneInfo("Pacific/Auckland")
SPECS = {
    "XAUUSD": ("GOLD", 2.0, 2.0),
    "BTCUSD": ("BITCOIN", 20.0, 20.0),
    "XAGUSD": ("SILVER", 0.20, 0.20),
    "NAS100": ("NASDAQ", 20.0, 20.0),
    "EURUSD": ("EURO", 0.0020, 0.0020),
    "USDJPY": ("USDJPY", 0.20, 0.20),
    "WTI": ("OIL", 0.20, 0.20),
    "NG-C": ("GAS", 0.05, 0.05),
    "GER40": ("DAX", 20.0, 20.0),
}

def marker():
    return "PRIVATE_PAGE_OK"
