import uvicorn

from journal_bot.shared.config import get_settings
from journal_bot.shared.logformat import configure_logging


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "journal_bot.interfaces.web.app:create_app",
        factory=True,
        host=settings.web_host,
        port=settings.web_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
