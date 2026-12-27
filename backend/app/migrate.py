"""Apply database migrations: python -m app.migrate"""

from alembic import command

from app.config import get_settings
from app.database.session import Database
from app.logging import configure_logging, get_logger


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    database = Database(settings.database_url)
    command.upgrade(database.alembic_config(), "head")
    get_logger("migrate").info("migrations_applied")


if __name__ == "__main__":
    main()
