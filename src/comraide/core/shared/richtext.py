"""Rich HTML presentation primitives shared by every delivery channel.

One outbound message kind - currently only the reminder notification - carries
a channel-independent HTML fragment template plus the canonical stylesheet for
it. The telegram shell embeds both in the fixed widget document and hydrates
the dynamic values from widget state; the user shell renders the fragment
server-side into the transcript, so the template exists exactly once and the
user interface stylesheet mirrors the canonical CSS defined here (see
user-ui/src/index.css, which must stay in sync with REMINDER_NOTIFICATION_CSS).
"""

import html
import re
from textwrap import dedent

# The fragment is self-contained: its root is the container element the
# channels style under the .reminder-notification class. It uses {{title}} and
# {{content}} as substitution tokens. Dynamic values must always be
# HTML-escaped before substitution; see the render function below.
REMINDER_NOTIFICATION_TEMPLATE = dedent(
    """
    <div class="reminder-notification">
      <svg class="rn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor"
        stroke-width="1.8" stroke-linecap="round">
        <circle cx="12" cy="12" r="8.5"/>
        <path d="M12 7.5v4.7l3.2 1.9"/>
      </svg>
      <div class="rn-text">
        <header>{{title}}</header>
        <section>{{content}}</section>
      </div>
    </div>
    """
).strip()

# Canonical styling for the fragment. Sizes are proportional: the channel
# defines --rn-base-size (the channel's user-message font size) and the title
# renders slightly bigger than it, the content bigger still. The user interface
# stylesheet carries a synchronized copy keyed under .reminder-notification.
REMINDER_NOTIFICATION_CSS = dedent(
    """
    .reminder-notification {
      display: flex;
      align-items: center;
      gap: 0.6em;
      font-size: var(--rn-base-size, 1rem);
      line-height: 1.3;
      user-select: text;
      -webkit-user-select: text;
    }
    .reminder-notification .rn-icon {
      width: 2.1em;
      height: 2.1em;
      flex: none;
      opacity: 0.85;
    }
    .reminder-notification .rn-text {
      min-width: 0;
    }
    .reminder-notification header {
      font-size: 1.11em;
      font-weight: 600;
    }
    .reminder-notification section {
      font-size: 1.28em;
      overflow-wrap: break-word;
    }
    """
).strip()


_TOKEN = re.compile(r"\{\{(title|content)\}\}")


def render_reminder_notification(*, title: str, content: str) -> str:
    """Instantiate the reminder-notification fragment with escaped dynamic values.

    Substitution runs in a single pass so a dynamic value containing a literal
    token is never rescanned and re-substituted.
    """
    values = {"title": title, "content": content}
    return _TOKEN.sub(
        lambda match: html.escape(values[match.group(1)]),
        REMINDER_NOTIFICATION_TEMPLATE,
    )
