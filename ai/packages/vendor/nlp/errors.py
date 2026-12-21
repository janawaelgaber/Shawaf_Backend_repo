"""Stable errors crossing the SHAWAF wrapper boundary."""


class IndexFailure(RuntimeError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


class SpaceMismatch(RuntimeError):
    """A stored vector cannot be compared with this text tower."""
