import uvicorn

from comraide.admin.config import get_admin_settings
from comraide.core.shared.logformat import configure_logging


def main() -> None:
    settings = get_admin_settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "comraide.admin.app:create_app",
        factory=True,
        host=settings.web_host,
        port=settings.web_port,
        log_config=None,
    )


if __name__ == "__main__":
    main()
