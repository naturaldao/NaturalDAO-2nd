class Pol2IRException(Exception):
    """Base exception carrying a stable machine-readable code."""

    code = "E_POL2_IR"

    def __init__(self, message: str, *, code: str | None = None):
        super().__init__(message)
        self.code = code or self.code


class SchemaError(Pol2IRException):
    code = "E_SCHEMA"


class SpanError(Pol2IRException):
    code = "E_SPAN"


class RelationPresenceError(Pol2IRException):
    code = "E_RELATION_PRESENCE_CONFLICT"


class MatrixError(Pol2IRException):
    code = "E_MATRIX"


class FreezeError(Pol2IRException):
    code = "E_FREEZE_GATE"
