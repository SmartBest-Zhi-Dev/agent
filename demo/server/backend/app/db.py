from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session

from .config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")


class Base(DeclarativeBase):
    pass


def database():
    with Session(engine, expire_on_commit=False) as session:
        yield session
