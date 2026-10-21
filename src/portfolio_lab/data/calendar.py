"""Shared exchange-session ranges for downloads and return preparation."""

from datetime import date, timedelta

import exchange_calendars
import pandas as pd


def trading_sessions(start: date, end: date, calendar: str) -> pd.DatetimeIndex:
    """Return expected session labels in [start, end), including holiday edges."""
    if start >= end:
        raise ValueError("Start date must be before the exclusive end date")
    try:
        market_calendar = exchange_calendars.get_calendar(
            calendar, start=start - timedelta(days=7), end=end + timedelta(days=7)
        )
    except Exception as error:
        raise ValueError(f"Cannot load calendar {calendar}: {error}") from error
    all_sessions = market_calendar.sessions
    sessions = all_sessions[(all_sessions >= str(start)) & (all_sessions < str(end))]
    if sessions.empty:
        raise ValueError("The requested range contains no trading sessions")
    return sessions
