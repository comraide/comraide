"""Acceptance: log hygiene — content only at debug level, truncated and categorized."""

import logging

# The monkeypatch targets the journal submodule: the repository wrapper
# resolves the function through its own module globals at call time.
from comraide.telegram.polling import dispatch_update
from tests.helpers import (
    event_result,
    make_update,
    utc_datetime,
)


async def test_debug_logging_emits_truncated_colored_categories(
    application, sender, extractor, caplog
) -> None:
    long_text = "x" * 250
    extractor.when(long_text, event_result(["journal"], {}))
    with caplog.at_level(logging.DEBUG):
        await dispatch_update(
            application,
            make_update(
                update_id=1,
                message_id=1,
                text=long_text,
                sent_at=utc_datetime(2026, 1, 1),
            ),
        )

    inbound = [r for r in caplog.records if r.name == "comraide.telegram.in"]
    assert len(inbound) == 1
    inbound_message = inbound[0].getMessage()
    assert "message received" in inbound_message
    assert "edited=False" in inbound_message
    assert "x" * 100 + "..." in inbound_message
    assert "x" * 101 not in inbound_message

    outbound = [r for r in caplog.records if r.name == "comraide.telegram.out"]
    assert len(outbound) == 1
    assert "answer sent" in outbound[0].getMessage()

    sql = [r for r in caplog.records if r.name.startswith("comraide.sql")]
    assert sql
    assert any("params=" in r.getMessage() for r in sql)
    # Data-changing statements route to the write logger, reads to the read logger.
    writes = [r for r in caplog.records if r.name == "comraide.sql.write"]
    reads = [r for r in caplog.records if r.name == "comraide.sql.read"]
    assert any("INSERT INTO messages" in r.getMessage() for r in writes)
    assert not any("INSERT" in r.getMessage() for r in reads)
    assert any("SELECT" in r.getMessage() for r in reads)



async def test_info_level_does_not_emit_content_entries(
    application, sender, extractor, caplog
) -> None:
    extractor.when("Ran 5 km", event_result(["running"], {"distance_km": 5}))
    with caplog.at_level(logging.INFO):
        await dispatch_update(
            application,
            make_update(
                update_id=1,
                message_id=1,
                text="Ran 5 km",
                sent_at=utc_datetime(2026, 1, 1),
            ),
        )

    content_loggers = {
        "comraide.telegram.in",
        "comraide.telegram.out",
        "comraide.sql",
    }
    assert not [r for r in caplog.records if r.name in content_loggers]
