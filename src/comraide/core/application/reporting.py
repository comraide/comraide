"""Owner-facing report rendering: /list and /stats output composition."""

from comraide.core.domain.reporting import ListedEvent, StatsSummary
from comraide.core.shared.i18n import catalog_plural, catalog_text
from comraide.core.shared.number_format import decimal_text


def format_stats(summary: StatsSummary, *, locale: str) -> str:
    if summary.count == 0:
        return catalog_text(locale, "stats.no_records")
    lines = [catalog_plural(locale, "stats.records", "stats.records_plural", summary.count)]
    for key_sum in summary.sums:
        rendered = decimal_text(key_sum.total, locale=locale)
        value = catalog_plural(
            locale,
            "stats.coverage",
            "stats.coverage_plural",
            summary.count,
            rendered=rendered,
            present=key_sum.count,
            total=summary.count,
        )
        lines.append(catalog_text(locale, "stats.key_line", key=key_sum.key, value=value))
    return "\n".join(lines)


def format_list(
    events: list[ListedEvent],
    total: int,
    *,
    max_chars: int,
    locale: str,
) -> str:
    if total == 0:
        return catalog_text(locale, "stats.no_records")
    header = catalog_plural(locale, "list.found_records", "list.found_records_plural", total)
    if len(events) < total:
        header += " " + catalog_text(locale, "list.showing_latest", shown=len(events))
    lines = [header]
    for event in events:
        compact_body = " ".join(event.body.split())
        lines.append(f"{event.event_date.isoformat()} - {compact_body}")
    rendered = "\n".join(lines)
    if len(rendered) <= max_chars:
        return rendered
    suffix = catalog_text(locale, "format.list_truncation_suffix")
    return rendered[: max_chars - len(suffix)].rstrip() + suffix
