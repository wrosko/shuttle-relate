"""Pure text helpers: content words, numbers and dates found in a question.

Everything here is deterministic and local. The candidates these functions return are offered
to a decision model as options; nothing here decides anything.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass

STOPWORDS = frozenset(
    """a an the of in on at to for from by with and or is are was were be been which who whom whose
    what when where how many much does do did has have had that this these those it its their there
    any all list show give me find tell name names number count most top least more than less over
    under after before between per each every one ones about into only also some same other us our
    we they them please can you i my not no""".split()  # noqa: SIM905
)
NUMBER_WORDS = {
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "twenty": 20,
}
MONTHS = {
    name: index
    for index, names in enumerate(
        (
            ("january", "jan"),
            ("february", "feb"),
            ("march", "mar"),
            ("april", "apr"),
            ("may",),
            ("june", "jun"),
            ("july", "jul"),
            ("august", "aug"),
            ("september", "sep", "sept"),
            ("october", "oct"),
            ("november", "nov"),
            ("december", "dec"),
        ),
        start=1,
    )
    for name in names
}
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_ISO = re.compile(r"(?<!\d)(\d{4})-(\d{2})-(\d{2})(?!\d)")
_DAY_MONTH_YEAR = re.compile(rf"\b(\d{{1,2}})(?:st|nd|rd|th)? ({_MONTH})\.? (\d{{4}})\b", re.I)
_MONTH_DAY_YEAR = re.compile(rf"\b({_MONTH})\.? (\d{{1,2}})(?:st|nd|rd|th)?,? (\d{{4}})\b", re.I)
_MONTH_YEAR = re.compile(rf"\b({_MONTH})\.?,? (\d{{4}})\b", re.I)
_QUARTER = re.compile(r"\bQ([1-4])[ -]?(\d{4})\b", re.I)
_YEAR = re.compile(r"(?<![\w-])((?:19|20)\d{2})(?![\w-])")
_NUMBER = re.compile(r"(?<![\w.-])-?\d+(?:\.\d+)?(?![\w-]|\.\d)")
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9.\-_'@/]*")
_QUOTED = re.compile(r"[\"“']([^\"”']{2,80})[\"”']")


def words(text: str) -> list[str]:
    """Lower-cased alphanumeric words, for keyword overlap."""
    return re.findall(r"[a-z0-9]+", text.lower())


def whole_words(value: str, text: str) -> bool:
    """`value` occurs in `text` as whole words (both lower-cased); values under 2 characters
    never match."""
    if len(value) < 2:
        return False
    return re.search(rf"(?<![a-z0-9]){re.escape(value)}(?![a-z0-9])", text) is not None


def content_tokens(question: str) -> tuple[str, ...]:
    """Quoted phrases first, then content words, in order of appearance, without duplicates."""
    phrases = [m.strip() for m in _QUOTED.findall(question)]
    found = [w.strip("'.-_/") for w in _WORD.findall(question)]
    found = [w for w in found if len(w) > 1 and w.lower() not in STOPWORDS]
    out: list[str] = []
    for token in phrases + found:
        if token and token not in out:
            out.append(token)
    return tuple(out)


def numbers_in(question: str) -> tuple[int | float, ...]:
    """Numbers written as digits or as small number words. Parts of ISO dates are skipped."""
    out: list[int | float] = []
    without_dates = _ISO.sub(" ", question)
    for match in _NUMBER.findall(without_dates):
        value: int | float = float(match) if "." in match else int(match)
        if value not in out:
            out.append(value)
    for word in re.findall(r"[a-z]+", question.lower()):
        if word in NUMBER_WORDS and NUMBER_WORDS[word] not in out:
            out.append(NUMBER_WORDS[word])
    return tuple(out)


@dataclass(frozen=True)
class DateCandidate:
    """An ISO date a question may mean, with a description of how it was derived."""

    iso: str
    description: str


def dates_in(question: str) -> tuple[DateCandidate, ...]:
    """ISO dates the question states or implies.

    A stated day gives that day and the day after (the exclusive end of a range that includes
    it). A month, quarter or year gives its first day and the first day after it. Relative
    phrases ("last month") give nothing: they depend on today's date.
    """
    out: list[DateCandidate] = []
    seen: set[str] = set()

    def add(day: dt.date, description: str) -> None:
        iso = day.isoformat()
        if iso not in seen:
            seen.add(iso)
            out.append(DateCandidate(iso, description))

    def add_day(day: dt.date) -> None:
        add(day, f"the day {day.isoformat()} itself")
        add(
            day + dt.timedelta(days=1),
            f"the day after {day.isoformat()} (exclusive end of a period that includes it)",
        )

    def add_span(start: dt.date, end: dt.date, label: str) -> None:
        add(start, f"the first day of {label}")
        add(end, f"the first day after {label} (exclusive end of {label})")

    rest = question
    for pattern, order in ((_ISO, "ymd"), (_DAY_MONTH_YEAR, "dmy"), (_MONTH_DAY_YEAR, "mdy")):
        for match in pattern.finditer(rest):
            a, b, c = match.groups()
            try:
                if order == "ymd":
                    day = dt.date(int(a), int(b), int(c))
                elif order == "dmy":
                    day = dt.date(int(c), MONTHS[b.lower()], int(a))
                else:
                    day = dt.date(int(c), MONTHS[a.lower()], int(b))
            except ValueError:
                continue
            add_day(day)
        rest = pattern.sub(" ", rest)
    for match in _MONTH_YEAR.finditer(rest):
        month, year = MONTHS[match.group(1).lower()], int(match.group(2))
        end = dt.date(year + (month == 12), month % 12 + 1, 1)
        add_span(dt.date(year, month, 1), end, f"{match.group(1).capitalize()} {year}")
    rest = _MONTH_YEAR.sub(" ", rest)
    for match in _QUARTER.finditer(rest):
        quarter, year = int(match.group(1)), int(match.group(2))
        start = dt.date(year, 3 * quarter - 2, 1)
        end = dt.date(year + (quarter == 4), (3 * quarter) % 12 + 1, 1)
        add_span(start, end, f"Q{quarter} {year}")
    rest = _QUARTER.sub(" ", rest)
    for match in _YEAR.finditer(rest):
        year = int(match.group(1))
        add_span(dt.date(year, 1, 1), dt.date(year + 1, 1, 1), f"the year {year}")
    return tuple(out)
