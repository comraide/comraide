import uvicorn

from comraide.core.shared.logformat import configure_logging
from comraide.userweb.config import get_userweb_settings


def main() -> None:
    settings = get_userweb_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "comraide.userweb.app:create_app",
        factory=True,
        host=settings.web_host,
        port=settings.web_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
