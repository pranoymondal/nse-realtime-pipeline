"""
Instruments to stream, read from watchlist.csv (built by build_watchlist.py).
Angel One identifies each instrument by a token + exchange type (NSE cash = 1).
"""
import csv
import os

EXCHANGE_TYPES = {1: "NSE", 2: "NFO", 3: "BSE", 4: "BFO", 5: "MCX"}

WATCHLIST_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "watchlist.csv")


def _load() -> list[tuple[str, str, int, float]]:
    with open(WATCHLIST_FILE, newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise SystemExit("watchlist.csv is empty - run build_watchlist.py")
    # (token, symbol, exchange_type, seed price for mock mode)
    return [(r["token"], r["symbol"], int(r["exchange_type"]),
             20000.0 if r["group"] == "INDEX" else 1000.0) for r in rows]


WATCHLIST = _load()
TOKEN_TO_SYMBOL = {t: s for t, s, _, _ in WATCHLIST}


def subscription_list():
    """Group tokens by exchange type, the shape SmartWebSocketV2.subscribe() expects."""
    grouped: dict[int, list[str]] = {}
    for token, _, ex_type, _ in WATCHLIST:
        grouped.setdefault(ex_type, []).append(token)
    return [{"exchangeType": ex, "tokens": toks} for ex, toks in grouped.items()]