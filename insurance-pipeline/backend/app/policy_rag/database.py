"""A physically separate database for approved policy knowledge."""
import os
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.shared.database import engine as claims_engine


class PolicyBase(DeclarativeBase):
    pass


PROJECT_ROOT = Path(os.getenv("PIPELINE_ROOT", Path(__file__).resolve().parents[3])).resolve()
DEFAULT_POLICY_DB = (PROJECT_ROOT / "database" / "policy_knowledge.db").as_posix()
POLICY_DATABASE_URL = os.getenv("POLICY_DATABASE_URL", f"sqlite:///{DEFAULT_POLICY_DB}")
if os.getenv("DATABASE_URL", "").startswith(("postgresql:", "postgresql+")) and not os.getenv("POLICY_DATABASE_URL"):
    raise RuntimeError("POLICY_DATABASE_URL is required; policy knowledge must not share the claims database")

policy_engine = create_engine(POLICY_DATABASE_URL, future=True, pool_pre_ping=True)
PolicySession = sessionmaker(bind=policy_engine, autoflush=False, expire_on_commit=False)


def get_policy_db():
    db = PolicySession()
    try:
        yield db
    finally:
        db.close()


def init_policy_db(database_engine=policy_engine):
    """Initialize isolated policy tables and PostgreSQL vector/full-text indexes."""
    from app.policy_rag import models  # noqa: F401
    if make_url(str(database_engine.url)).render_as_string(hide_password=False) == make_url(str(claims_engine.url)).render_as_string(hide_password=False):
        raise RuntimeError("Policy knowledge database must be isolated from claim data")
    if database_engine.dialect.name == "postgresql":
        with database_engine.begin() as connection:
            connection.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        migration_dir = PROJECT_ROOT / "database" / "policy_migrations"
        with database_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS policy_schema_migrations "
                "(version VARCHAR(64) PRIMARY KEY, applied_at TIMESTAMPTZ NOT NULL DEFAULT now())"
            )
        for migration in sorted(migration_dir.glob("*.sql")):
            with database_engine.begin() as connection:
                seen = connection.exec_driver_sql(
                    "SELECT 1 FROM policy_schema_migrations WHERE version=%s", (migration.stem,)
                ).first()
                if seen:
                    continue
                sql = migration.read_text(encoding="utf-8")
                for statement in sql.split(";"):
                    if statement.strip():
                        connection.exec_driver_sql(statement.strip())
                connection.exec_driver_sql(
                    "INSERT INTO policy_schema_migrations(version) VALUES (%s)", (migration.stem,)
                )
    else:
        PolicyBase.metadata.create_all(database_engine)
    if database_engine.dialect.name == "postgresql":
        with database_engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_policy_chunks_embedding_hnsw "
                "ON policy_chunks USING hnsw (embedding vector_cosine_ops)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX IF NOT EXISTS ix_policy_chunks_fts "
                "ON policy_chunks USING gin (to_tsvector('english', content))"
            )
