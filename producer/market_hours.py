"""NSE cash-market hours (Mon-Fri, 09:15-15:30 IST). Holidays are not modelled."""
from datetime import datetime, time
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
OPEN = time(9, 15)
CLOSE = time(15, 30)


def now_ist() -> datetime:
    return datetime.now(IST)


def is_market_open(ts: datetime | None = None) -> bool:
    ts = ts or now_ist()
    return ts.weekday() < 5 and OPEN <= ts.time() <= CLOSE