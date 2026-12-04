"""Temporary seasonal decorations. Delete this file (and its callers) once unused."""
from datetime import date


def xmas_tree_showing(today: date, enabled: bool, until: str) -> bool:
    """True from 1 Dec up to and including `until` (an ISO date, e.g. "2027-01-06")."""
    end = date.fromisoformat(until)
    start = date(end.year if end.month == 12 else end.year - 1, 12, 1)
    return enabled and start <= today <= end
