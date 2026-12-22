"""Unit tests of the shared rich-text primitives and the widget document assembly."""

import zlib

from comraide.core.domain.ports import RichContent
from comraide.core.shared.richtext import (
    REMINDER_NOTIFICATION_CSS,
    REMINDER_NOTIFICATION_TEMPLATE,
    render_reminder_notification,
)
from comraide.telegram.widgets import widget_document, widget_state_data


def _reminder_rich(content: str = "do stretching") -> RichContent:
    return RichContent(
        template=REMINDER_NOTIFICATION_TEMPLATE,
        css=REMINDER_NOTIFICATION_CSS,
        state={"title": "Reminder:", "content": content},
    )


def test_render_substitutes_title_and_content() -> None:
    rendered = render_reminder_notification(title="Reminder:", content="do stretching")

    assert "<header>Reminder:</header>" in rendered
    assert "<section>do stretching</section>" in rendered
    assert rendered.startswith('<div class="reminder-notification">')
    assert "{{" not in rendered


def test_render_escapes_dynamic_values() -> None:
    rendered = render_reminder_notification(
        title='<script>alert("x")</script>',
        content="5 < 6 & 'quotes'",
    )

    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "5 &lt; 6 &amp; &#x27;quotes&#x27;" in rendered


def test_render_does_not_rescan_substituted_values() -> None:
    # A dynamic value containing a literal token must survive untouched: the
    # substitution is a single pass, never recursive.
    rendered = render_reminder_notification(title="{{content}}", content="actual content")

    assert "<header>{{content}}</header>" in rendered
    assert "<section>actual content</section>" in rendered


def test_widget_document_embeds_template_css_and_state_hydration() -> None:
    document = widget_document(_reminder_rich())

    assert REMINDER_NOTIFICATION_CSS in document
    assert "chatDataChanged" in document
    assert "TelegramWidget.chatData" in document
    assert "--tg-text-font-size" in document
    # The template appears both as the static initial content and embedded in
    # the hydration script as a JSON string literal.
    assert document.count("reminder-notification") >= 2
    assert "\x00" not in document


def test_widget_document_stays_within_the_bot_api_limits() -> None:
    document = widget_document(_reminder_rich())
    encoded = document.encode("utf-8")

    assert len(encoded) <= 32768
    assert len(zlib.compress(encoded, 9)) <= 4096


def test_widget_state_data_is_compact_utf8_json() -> None:
    state = widget_state_data(_reminder_rich("estiramientos eñe"))

    assert state is not None
    assert '"title":"Reminder:"' in state
    assert "eñe" in state
    assert "\\u" not in state


def test_widget_state_data_beyond_the_limit_degrades_to_none() -> None:
    state = widget_state_data(_reminder_rich("x" * 2000))

    assert state is None
