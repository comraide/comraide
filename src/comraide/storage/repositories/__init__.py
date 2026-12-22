"""SQLAlchemy implementations of the persistence ports.

The package splits the storage layer by aggregate; the module-level functions
carry the intricate intake and concurrency logic, thin repository classes adapt
them to the domain port protocols, and SqlUnitOfWork scopes one atomic
operation. Public names are re-exported here so consumers import from the
package root.
"""

from comraide.storage.repositories.admins import (
    count_admins,
    create_admin,
    delete_admin,
    get_admin,
    get_admin_by_email,
    list_admins,
    update_admin_password,
)
from comraide.storage.repositories.journal import (
    allocate_external_id,
    apply_extraction_failure,
    apply_extraction_result,
    current_ongoing,
    delete_message_and_artifacts,
    distinct_tags_since,
    find_owned_inbound,
    find_owned_message,
    finish_event,
    latest_answer_for,
    next_pending,
    record_outbound,
    update_outbound_body,
    upsert_inbound,
)
from comraide.storage.repositories.memory import list_facts, upsert_facts
from comraide.storage.repositories.reminders import (
    advance_reminder,
    cancel_reminder,
    due_reminders,
    list_active_reminders,
    replace_reminders_for_message,
)
from comraide.storage.repositories.reporting import (
    list_events,
    list_users_with_counts,
    stats_events,
    transcript_after,
    transcript_batch,
    transcript_page,
    user_exists,
    user_summary,
)
from comraide.storage.repositories.uow import SqlUnitOfWork, uow_factory
from comraide.storage.repositories.users import (
    delete_user_and_artifacts,
    fill_language_if_empty,
    set_user_language,
    upsert_user_identity,
)

__all__ = [
    "SqlUnitOfWork",
    "advance_reminder",
    "allocate_external_id",
    "apply_extraction_failure",
    "apply_extraction_result",
    "cancel_reminder",
    "count_admins",
    "create_admin",
    "current_ongoing",
    "delete_admin",
    "delete_message_and_artifacts",
    "delete_user_and_artifacts",
    "distinct_tags_since",
    "due_reminders",
    "fill_language_if_empty",
    "find_owned_inbound",
    "find_owned_message",
    "finish_event",
    "get_admin",
    "get_admin_by_email",
    "latest_answer_for",
    "list_active_reminders",
    "list_admins",
    "list_events",
    "list_facts",
    "list_users_with_counts",
    "next_pending",
    "record_outbound",
    "replace_reminders_for_message",
    "set_user_language",
    "stats_events",
    "transcript_after",
    "transcript_batch",
    "transcript_page",
    "uow_factory",
    "update_admin_password",
    "update_outbound_body",
    "upsert_facts",
    "upsert_inbound",
    "upsert_user_identity",
    "user_exists",
    "user_summary",
]
