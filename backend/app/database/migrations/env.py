from alembic import context
from sqlalchemy import create_engine

from app.config import get_settings
from app.database.tables import Base, UTCDateTime

url = context.config.attributes.get("url") or get_settings().database_url


def render_item(kind: str, obj: object, _: object) -> str | bool:
    # Migrations should not depend on application types that may change later.
    return "sa.DateTime(timezone=True)" if kind == "type" and isinstance(obj, UTCDateTime) else False


def run() -> None:
    engine = create_engine(url)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            render_item=render_item,
            render_as_batch=connection.dialect.name == "sqlite",
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


run()
