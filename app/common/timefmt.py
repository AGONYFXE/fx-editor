"""Time formatting."""


def format_time(seconds: float | None) -> str:
    """75.9 -> '00:01:15.900'"""
    total = round(max(0.0, seconds or 0.0) * 1000)
    ms = total % 1000
    total //= 1000
    return f"{total // 3600:02d}:{total // 60 % 60:02d}:{total % 60:02d}.{ms:03d}"


def parse_time(text: str) -> float | None:
    """'00:01:15.900', '1:15.9' or '75.9' -> 75.9. None if it isn't a time."""
    parts = text.strip().replace(",", ".").split(":")
    if not 1 <= len(parts) <= 3:
        return None
    if not all(part.isascii() and part.isdigit() for part in parts[:-1]):
        return None
    whole, _, fraction = parts[-1].partition(".")
    digits = whole + fraction
    if not (digits.isascii() and digits.isdigit()):
        return None
    total = 0.0
    for part in parts:
        total = total * 60 + float(part)
    return total
