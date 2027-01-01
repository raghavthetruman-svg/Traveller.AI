"""Date-derived trip duration helpers used by the Streamlit request form."""
from datetime import date
from typing import Optional


def calculate_trip_duration(start_date: Optional[date], end_date: Optional[date]) -> Optional[int]:
    """Return inclusive calendar days when both dates are valid, else None.

    A trip from 10 September through 19 September is 10 calendar days
    (and ordinarily 9 nights). Invalid/reversed ranges return None.
    """
    if not isinstance(start_date, date) or not isinstance(end_date, date):
        return None
    days = (end_date - start_date).days + 1
    return days if days >= 1 else None
