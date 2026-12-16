"""Time-aware, timezone-aware OSM opening_hours evaluation at estimated passage time."""

from datetime import datetime, timedelta, timezone
import re
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

DAY_TOKENS = ["mo", "tu", "we", "th", "fr", "sa", "su"]
TIME_RANGE_RE = re.compile(r"(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})")


def resolve_timezone(tz_name: str | None) -> timezone | ZoneInfo:
    """Resolve an IANA timezone name safely, falling back to UTC."""
    if not tz_name:
        return timezone.utc
    try:
        return ZoneInfo(tz_name)
    except ZoneInfoNotFoundError:
        return timezone.utc


def parse_departure_datetime(
    departure_iso: str | None,
    tz_name: str | None = None,
) -> datetime:
    """Parse an optional ISO departure string into a timezone-aware local datetime."""
    tz = resolve_timezone(tz_name)
    if not departure_iso:
        return datetime.now(tz)
    raw = departure_iso.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    dt = datetime.fromisoformat(raw)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=tz)
    return dt.astimezone(tz)


def _day_matches_prefix(prefix: str, target_day: str) -> bool | None:
    """Return True/False if day prefix matches target_day, or None if syntax is unsupported."""
    cur_idx = DAY_TOKENS.index(target_day)
    tokens = [t.strip() for t in prefix.replace(" ", "").split(",") if t.strip()]
    if not tokens:
        return True
    for tok in tokens:
        if "-" in tok:
            parts = tok.split("-")
            if (
                len(parts) != 2
                or parts[0] not in DAY_TOKENS
                or parts[1] not in DAY_TOKENS
            ):
                return None
            s_idx = DAY_TOKENS.index(parts[0])
            e_idx = DAY_TOKENS.index(parts[1])
            if s_idx <= e_idx:
                if s_idx <= cur_idx <= e_idx:
                    return True
            else:
                if cur_idx >= s_idx or cur_idx <= e_idx:
                    return True
        elif tok in DAY_TOKENS:
            if tok == target_day:
                return True
        else:
            return None
    return False


def evaluate_opening_hours_at(
    raw_hours: str | None,
    passage_dt: datetime,
    tz_name: str | None = None,
) -> tuple[Literal["open", "closed", "unknown"], bool]:
    """Evaluate OSM opening_hours at the estimated local passage time.

    Returns (status, is_verified_24_7). Handles overnight schedules across midnight
    and treats missing, holiday-dependent, or ambiguous strings as 'unknown'.
    """
    if not raw_hours:
        return "unknown", False
    cleaned = raw_hours.strip()
    if not cleaned:
        return "unknown", False

    lower = cleaned.lower()
    if lower in ("24/7", "mo-su 00:00-24:00", "00:00-24:00"):
        return "open", True
    if lower in ("closed", "off"):
        return "closed", False

    tz = resolve_timezone(tz_name)
    local_dt = (
        passage_dt.astimezone(tz)
        if passage_dt.tzinfo is not None
        else passage_dt.replace(tzinfo=tz)
    )
    current_day = DAY_TOKENS[local_dt.weekday()]
    yesterday_day = DAY_TOKENS[(local_dt - timedelta(days=1)).weekday()]
    current_minutes = local_dt.hour * 60 + local_dt.minute

    rules = [r.strip() for r in lower.split(";") if r.strip()]
    matched_any_rule = False

    for rule in rules:
        if any(tok in rule for tok in ("ph", "sunrise", "sunset", "off", "appointment")):
            return "unknown", False

        matches = list(TIME_RANGE_RE.finditer(rule))
        if not matches:
            continue

        matched_any_rule = True
        prefix = rule[: matches[0].start()].strip()

        for m in matches:
            start_min = int(m.group(1)) * 60 + int(m.group(2))
            end_min = int(m.group(3)) * 60 + int(m.group(4))
            if start_min > 1440 or end_min > 1440:
                return "unknown", False

            if end_min >= start_min:
                day_ok = True if not prefix else _day_matches_prefix(prefix, current_day)
                if day_ok is None:
                    return "unknown", False
                if day_ok and start_min <= current_minutes < end_min:
                    return "open", False
            else:
                # Overnight window e.g. 20:00-04:00: check today's evening portion OR yesterday's post-midnight tail
                today_ok = True if not prefix else _day_matches_prefix(prefix, current_day)
                yest_ok = True if not prefix else _day_matches_prefix(prefix, yesterday_day)
                if today_ok is None or yest_ok is None:
                    return "unknown", False
                if (today_ok and current_minutes >= start_min) or (
                    yest_ok and current_minutes < end_min
                ):
                    return "open", False

    return ("closed", False) if matched_any_rule else ("unknown", False)
