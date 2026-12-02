"""Small transaction helpers for durable receipt/dispatch deduplication."""

from __future__ import annotations

from sqlalchemy.orm import Session


def serialize_writes(session: Session) -> None:
    """Acquire SQLite's writer lock before reading a mutable receipt/guard.

    Authentication may already have read using the caller's Session.  SQLite's
    legacy SELECT behaviour has not started a DBAPI transaction in that case.
    Other databases use row locks at the query site.  Never commit a caller's
    business transaction here.
    """
    connection = session.connection()
    if connection.dialect.name == "sqlite":
        driver = connection.connection.driver_connection
        if not driver.in_transaction:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
