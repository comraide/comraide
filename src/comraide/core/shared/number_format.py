from decimal import Decimal

from comraide.core.shared.i18n import catalog_text


def decimal_text(value: Decimal, *, locale: str) -> str:
    normalized = value.normalize()
    if normalized == normalized.to_integral():
        rendered = str(normalized.quantize(Decimal("1")))
    else:
        rendered = format(normalized, "f").rstrip("0").rstrip(".")
    separator = catalog_text(locale, "format.decimal_separator")
    if separator != ".":
        rendered = rendered.replace(".", separator)
    return rendered
