"""Small SQLAlchemy type for pgvector with a JSON-text SQLite test adapter."""
import json

from sqlalchemy.types import UserDefinedType
from sqlalchemy.ext.compiler import compiles


class Vector(UserDefinedType):
    cache_ok = True

    def __init__(self, dimensions: int):
        self.dimensions = dimensions

    def get_col_spec(self, **kw):
        return f"vector({self.dimensions})"

    def bind_processor(self, dialect):
        def process(value):
            if value is None:
                return None
            if len(value) != self.dimensions:
                raise ValueError(f"Expected {self.dimensions}-dimensional embedding")
            return "[" + ",".join(format(float(item), ".9g") for item in value) + "]"
        return process

    def result_processor(self, dialect, coltype):
        def process(value):
            if value is None or isinstance(value, list):
                return value
            try:
                return json.loads(value)
            except (TypeError, json.JSONDecodeError):
                return [float(item) for item in value.strip("[]").split(",")]
        return process


@compiles(Vector, "sqlite")
def compile_vector_sqlite(type_, compiler, **kw):
    return "TEXT"
