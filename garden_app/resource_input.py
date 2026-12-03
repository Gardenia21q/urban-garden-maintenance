"""Validate data shared by resource creation and change requests."""

from datetime import UTC, datetime
from decimal import Decimal
import re

from flask import abort


def required_text(value, length: int) -> str:
    if not isinstance(value, str):
        abort(422)
    value = value.strip()
    if not 1 <= len(value) <= length:
        abort(422)
    return value


def fixed(value, precision: int, scale: int, *, minimum: Decimal, maximum: Decimal | None = None) -> Decimal:
    if not isinstance(value, str) or not re.fullmatch(rf"-?[0-9]{{1,{precision - scale}}}(?:\.[0-9]{{1,{scale}}})?", value):
        abort(422)
    number = Decimal(value)
    if number < minimum or (maximum is not None and number > maximum):
        abort(422)
    return number


def unsigned(value, limit: int) -> int:
    if type(value) is not int or not 0 <= value <= limit:
        abort(422)
    return value


def choice(value, choices: tuple[str, ...]) -> str:
    if value not in choices:
        abort(422)
    return value


def timestamp(value) -> datetime:
    if not isinstance(value, str) or len(value) > 40 or "T" not in value:
        abort(422)
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None or parsed.microsecond % 1000:
            abort(422)
        return parsed.astimezone(UTC).replace(tzinfo=None)
    except (ValueError, OverflowError):
        abort(422)
