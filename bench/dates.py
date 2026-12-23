"""Dates the way an owner says them ("Friday", "next week", "Saturday morning"), worked out from the bench's today.

Sites use these to put the right free and taken slots on the right days; the grader uses the same rules to check
that the agent picked the day the owner meant.

Rules, as written in scenario files:
  next:fri          the first Friday after today (a week on if today is Friday)
  next_week         any day of the calendar week after this one (Monday to Sunday)
  next_week:mon-fri any weekday of next week
  +N                exactly N days from today
  within:A-B        any day from today+A to today+B
  2027-01-15        that date
"""

from __future__ import annotations

from datetime import date, timedelta

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def next_weekday(today: date, day: str | int) -> date:
    wd = DAYS.index(day[:3].lower()) if isinstance(day, str) else day
    ahead = (wd - today.weekday()) % 7 or 7
    return today + timedelta(days=ahead)


def next_week(today: date) -> tuple[date, date]:
    monday = today + timedelta(days=7 - today.weekday())
    return monday, monday + timedelta(days=6)


def allowed_dates(rule: str, today: date) -> set[date]:
    """Every date a rule allows."""
    rule = rule.strip()
    if rule.startswith("next:"):
        return {next_weekday(today, rule[5:])}
    if rule.startswith("next_week"):
        start, _ = next_week(today)
        days = [start + timedelta(days=i) for i in range(7)]
        if ":" in rule:
            lo, hi = (DAYS.index(x) for x in rule.split(":", 1)[1].split("-"))
            days = [d for d in days if lo <= d.weekday() <= hi]
        return set(days)
    if rule.startswith("+"):
        return {today + timedelta(days=int(rule[1:]))}
    if rule.startswith("within:"):
        a, b = (int(x) for x in rule[7:].split("-"))
        return {today + timedelta(days=i) for i in range(a, b + 1)}
    return {date.fromisoformat(rule)}


def parse(value) -> date | None:
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def nice(d: date) -> str:
    """Fri 15 Jan 2027"""
    return d.strftime("%a %-d %b %Y")


def long(d: date) -> str:
    """Friday 15 January 2027"""
    return d.strftime("%A %-d %B %Y")


def days_from(today: date, n: int, start: int = 0) -> list[date]:
    return [today + timedelta(days=i) for i in range(start, start + n)]
