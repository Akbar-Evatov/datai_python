from __future__ import annotations

import datetime as dt
import re
from decimal import Decimal, InvalidOperation

TASHKENT_TZ = dt.timezone(dt.timedelta(hours=5))

EMPTY_TOKENS = {"", "-", "n/a", "na", "null", "none"}
CURRENCY_TOKENS_RE = re.compile(r"(?:so'm|som|uzs|usd|kzt)", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"[\s\u00a0\u202f\u2009]+")
TZ_SUFFIX_RE = re.compile(r"(Z|[+-]\d{2}:?\d{2})$", re.IGNORECASE)
EPOCH_RE = re.compile(r"^\d{9,11}$")
WEIGHT_RE = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*(kg|g)?\s*$", re.IGNORECASE)

DATETIME_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M",
    "%Y-%m-%dT%H:%M:%S",
    "%Y-%m-%dT%H:%M",
    "%d.%m.%Y %H:%M:%S",
    "%d.%m.%Y %H:%M",
    "%m/%d/%Y %H:%M:%S",
    "%m/%d/%Y %H:%M",
)

DATE_FORMATS = ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y")


def _check_grouped(int_part: str, sep: str) -> bool:
    groups = int_part.split(sep)
    if len(groups) < 2:
        return False
    if not (1 <= len(groups[0]) <= 3 and groups[0].isdigit()):
        return False
    return all(len(g) == 3 and g.isdigit() for g in groups[1:])


def parse_amount(value) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"invalid amount: {value!r}")
    if isinstance(value, int):
        return Decimal(value).quantize(Decimal("0.01"))
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError(f"invalid amount: {value!r}")
        q = value.quantize(Decimal("0.01"))
        if value != q:
            raise ValueError(f"too many decimals: {value!r}")
        return q
    if not isinstance(value, str):
        raise ValueError(f"invalid amount type: {type(value).__name__}")

    raw = value.strip()
    if raw.lower() in EMPTY_TOKENS:
        return None

    cleaned = WHITESPACE_RE.sub("", raw)
    cleaned = cleaned.replace("$", "")
    cleaned = CURRENCY_TOKENS_RE.sub("", cleaned)

    negative = False
    if cleaned.startswith("-"):
        negative = True
        cleaned = cleaned[1:]

    if not cleaned or not re.fullmatch(r"[0-9.,]+", cleaned):
        raise ValueError(f"invalid amount: {value!r}")

    has_dot = "." in cleaned
    has_comma = "," in cleaned

    if has_dot and has_comma:
        dec_sep = "." if cleaned.rfind(".") > cleaned.rfind(",") else ","
        thou_sep = "," if dec_sep == "." else "."
        if cleaned.count(dec_sep) != 1:
            raise ValueError(f"invalid amount separators: {value!r}")
        int_part, frac_part = cleaned.split(dec_sep)
        if not int_part or not (1 <= len(frac_part) <= 2) or not frac_part.isdigit():
            raise ValueError(f"invalid amount: {value!r}")
        if thou_sep in int_part:
            if not _check_grouped(int_part, thou_sep):
                raise ValueError(f"invalid thousands grouping: {value!r}")
            int_digits = int_part.replace(thou_sep, "")
        else:
            if not int_part.isdigit():
                raise ValueError(f"invalid amount: {value!r}")
            int_digits = int_part
        normalized = f"{int_digits}.{frac_part}"
    elif has_dot or has_comma:
        sep = "." if has_dot else ","
        cnt = cleaned.count(sep)
        if cnt > 1:
            if not _check_grouped(cleaned, sep):
                raise ValueError(f"invalid thousands grouping: {value!r}")
            normalized = cleaned.replace(sep, "")
        else:
            int_part, frac_part = cleaned.split(sep)
            if not int_part or not frac_part or not int_part.isdigit() or not frac_part.isdigit():
                raise ValueError(f"invalid amount: {value!r}")
            if len(frac_part) in (1, 2):
                normalized = f"{int_part}.{frac_part}"
            elif len(frac_part) == 3:
                if not (1 <= len(int_part) <= 3):
                    raise ValueError(f"invalid thousands grouping: {value!r}")
                normalized = int_part + frac_part
            else:
                raise ValueError(f"too many decimals: {value!r}")
    else:
        normalized = cleaned

    try:
        dec = Decimal(normalized).quantize(Decimal("0.01"))
    except InvalidOperation as exc:
        raise ValueError(f"invalid amount: {value!r}") from exc

    if negative and dec != 0:
        dec = -dec
    return dec


def _parse_tz_offset(token: str) -> dt.timezone:
    if token.upper() == "Z":
        return dt.timezone.utc
    sign = 1 if token[0] == "+" else -1
    digits = token[1:].replace(":", "")
    hours = int(digits[:2])
    minutes = int(digits[2:])
    if hours > 23 or minutes > 59:
        raise ValueError(f"invalid timezone offset: {token!r}")
    return dt.timezone(dt.timedelta(hours=sign * hours, minutes=sign * minutes))


def parse_datetime(value) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"invalid datetime: {value!r}")

    s = str(value).strip()
    if s == "":
        return None

    if EPOCH_RE.fullmatch(s):
        return (
            dt.datetime.fromtimestamp(int(s), tz=dt.timezone.utc)
            .astimezone(TASHKENT_TZ)
            .replace(tzinfo=None)
        )

    tz = None
    m = TZ_SUFFIX_RE.search(s)
    if m:
        tz = _parse_tz_offset(m.group(1))
        s = s[: m.start()].strip()

    parsed = None
    for fmt in DATETIME_FORMATS:
        try:
            parsed = dt.datetime.strptime(s, fmt)
            break
        except ValueError:
            continue

    if parsed is None and ("T" in s or " " in s):
        try:
            iso = dt.datetime.fromisoformat(s)
            if iso.tzinfo is None:
                parsed = iso
        except ValueError:
            parsed = None

    if parsed is None:
        raise ValueError(f"invalid datetime: {value!r}")

    if tz is not None:
        parsed = parsed.replace(tzinfo=tz).astimezone(TASHKENT_TZ).replace(tzinfo=None)
    return parsed


def parse_date(value) -> dt.date | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"invalid date: {value!r}")

    s = value.strip()
    if s == "":
        return None

    for fmt in DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue

    raise ValueError(f"invalid date: {value!r}")


def parse_weight(value) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool):
        raise ValueError(f"invalid weight: {value!r}")
    if isinstance(value, (int, float)):
        return round(float(value), 3)
    if not isinstance(value, str):
        raise ValueError(f"invalid weight: {value!r}")

    s = value.strip()
    if s == "":
        return None

    m = WEIGHT_RE.fullmatch(s)
    if not m:
        raise ValueError(f"invalid weight: {value!r}")

    num = float(m.group(1).replace(",", "."))
    unit = (m.group(2) or "kg").lower()
    if unit == "g":
        num /= 1000.0
    return round(num, 3)


def normalize_phone(value) -> str | None:
    if value is None:
        return None
    digits = "".join(ch for ch in str(value) if ch.isdigit())
    if len(digits) == 12 and digits.startswith("998"):
        return "+" + digits
    if len(digits) == 9:
        return "+998" + digits
    if len(digits) == 10 and digits.startswith("8"):
        return "+998" + digits[1:]
    return None
