"""Independent short transactions; never commit or roll back a business Session."""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session, sessionmaker

SessionFactory = Callable[[], Session]


def independent_factory(session: Session | None = None) -> SessionFactory:
    if session is None:
        from ..db import SessionLocal

        return SessionLocal
    bind = session.get_bind()
    # Binding to the caller's Connection would accidentally share its transaction.
    engine = bind.engine if isinstance(bind, Connection) else bind
    return sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

