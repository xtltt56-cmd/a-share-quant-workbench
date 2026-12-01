"""Cash-equity settlement calendars, independent of trading-day availability."""

from datetime import date

from a_share_quant.market.foreign_sessions import schedule

# NSCC A#9648, A#9660, A#9824, A#9837 and the annual clearing notices.
# HKEX SEHK CT/075/25 and CT/186/26: half days settle from 2027-01-29.
_CLOSED = {
    ("US", 2025): {"2025-10-13", "2025-11-11"},
    ("US", 2026): {"2026-10-12", "2026-11-11"},
    ("US", 2027): set(),
    ("HK", 2025): {"2025-01-28", "2025-12-24", "2025-12-31"},
    ("HK", 2026): {"2026-02-16", "2026-12-24", "2026-12-31"},
    ("HK", 2027): set(),
}
# A#9854 leaves these open with restrictions to be specified in later notices.
_UNCONFIRMED = {"US": {"2027-10-11", "2027-11-11"}}


def equity_settlement_date(market: str, trade_day: date) -> str | None:
    """Return an estimate only inside the reviewed years and rule coverage."""
    remaining = 1 if market == "US" else 2
    sessions = schedule(market, trade_day.year)
    for session in sessions.loc[trade_day.isoformat():].index[1:]:
        closed = _CLOSED.get((market, session.year))
        day = session.date().isoformat()
        if closed is None or day in _UNCONFIRMED.get(market, ()):
            return None
        if day not in closed:
            remaining -= 1
            if remaining == 0:
                return day
    return None
