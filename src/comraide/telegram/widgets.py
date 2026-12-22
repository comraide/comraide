"""Telegram widget document assembly for richly presented outbound messages.

A widget is one fixed HTML document plus changeable state: the document embeds
the channel-generic template and canonical stylesheet unchanged, and a small
hydration script substitutes the ``{{key}}`` tokens from the chat state on
first paint and again on every ``chatDataChanged`` push, so a later
``editMessageWidgetData`` re-renders the delivered message in place. The
assembly is generic over the shared-kernel RichContent payload: new rich
message kinds need no changes here.

Two hard limits come from the Bot API: the document must stay within 32768
bytes of UTF-8 and within 4096 bytes after zlib level-9 compression - the
unit tests pin both for the documents this module produces.
"""

import json
from textwrap import dedent

from comraide.core.domain.ports import RichContent

WIDGET_STATE_LIMIT_BYTES = 1024

# The script substitutes state values into the template in one pass per key.
# Dynamic values are HTML-escaped before joining; the template itself is fixed
# trusted markup. Split-join rather than replace so every occurrence of a
# token is substituted.
_HYDRATION_SCRIPT_TEMPLATE = dedent(
    """
    <script>
    var TEMPLATE = __TEMPLATE_JSON__;
    function esc(s) {
      return String(s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
    }
    function fill() {
      var raw = TelegramWidget.chatData;
      if (!raw) { return; }
      var state;
      try { state = JSON.parse(raw); } catch (e) { return; }
      var fragment = TEMPLATE;
      for (var key in state) {
        fragment = fragment.split("{{" + key + "}}").join(esc(state[key]));
      }
      document.getElementById("rw").innerHTML = fragment;
    }
    fill();
    TelegramWidget.onEvent("chatDataChanged", fill);
    TelegramWidget.ready();
    </script>
    """
).strip()

# The canonical stylesheet sizes everything relative to --rn-base-size, the
# channel's user-message font size; in a widget that is the chat text size the
# app exposes. The default body margin is kept so the document matches the
# native message insets.
_WIDGET_CHANNEL_CSS = ":root { --rn-base-size: var(--tg-text-font-size); }"


def widget_document(rich: RichContent) -> str:
    """Assemble the fixed widget document for one rich content payload."""
    script = _HYDRATION_SCRIPT_TEMPLATE.replace("__TEMPLATE_JSON__", json.dumps(rich.template))
    return (
        f"<style>{_WIDGET_CHANNEL_CSS}{rich.css}</style>"
        + f'<div id="rw">{rich.template}</div>'
        + script
    )


def widget_state_data(rich: RichContent) -> str | None:
    """Serialize the state for the widget's chat_data, or None when it cannot fit.

    The state is a UTF-8 JSON text of at most 1024 bytes; a payload beyond the
    limit would be refused by the server, so the caller degrades to the plain
    text delivery instead of failing the send outright.
    """
    encoded = json.dumps(rich.state, ensure_ascii=False, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > WIDGET_STATE_LIMIT_BYTES:
        return None
    return encoded
