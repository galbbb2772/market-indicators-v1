"""Exchange clock for the live input adapter. Session labels are New York dates."""
from functools import lru_cache
from datetime import datetime, timezone
import pandas as pd

@lru_cache(maxsize=1)
def calendar():
    import exchange_calendars as xcals
    return xcals.get_calendar("XNYS")

def release_window(now=None):
    """Allow twenty minutes for the daily close. Never use an intraday bar."""
    ts = pd.Timestamp(now if now is not None else datetime.now(timezone.utc)).tz_convert("UTC")
    market = calendar()
    today = pd.Timestamp(ts.tz_convert("America/New_York").date())
    day = market.date_to_session(today, direction="previous")
    margin = pd.Timedelta(minutes=20)
    if ts < market.session_close(day) + margin:
        day = market.previous_session(day)
    following = market.next_session(day)
    return {
        "target_session": str(day.date()),
        "next_session": str(following.date()),
        "next_check_utc": (market.session_close(following) + margin).isoformat(),
    }
