"""Cooperative control-flow exceptions must never be swallowed as page errors."""


class StageAborted(Exception):
    pass


class CancelledException(StageAborted):
    pass


class InterruptedException(StageAborted):
    pass


class AuditGap(InterruptedException):
    """A returned response is retained, but its audit is not durably closed."""
