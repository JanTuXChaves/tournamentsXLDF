from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker
import os

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "kudow.db").replace("\\", "/")
SQLALCHEMY_DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DB_PATH}")

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False} if SQLALCHEMY_DATABASE_URL.startswith("sqlite") else {}
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def ensure_schema_columns(target_engine=engine):
    """Aplica ajustes incrementais compatíveis em bancos existentes (ex: token_version, indices únicos)."""
    inspector = inspect(target_engine)
    existing_tables = set(inspector.get_table_names())

    with target_engine.begin() as conn:
        if "usuario" in existing_tables:
            cols = {c["name"] for c in inspector.get_columns("usuario")}
            if "token_version" not in cols:
                conn.execute(text("ALTER TABLE usuario ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"))
            if "refresh_jti" not in cols:
                conn.execute(text("ALTER TABLE usuario ADD COLUMN refresh_jti VARCHAR(64)"))

        if "password_reset_tokens" in existing_tables:
            cols = {c["name"] for c in inspector.get_columns("password_reset_tokens")}
            if "code_hash" not in cols:
                conn.execute(text("ALTER TABLE password_reset_tokens ADD COLUMN code_hash VARCHAR(64)"))
            if "attempts" not in cols:
                conn.execute(text("ALTER TABLE password_reset_tokens ADD COLUMN attempts INTEGER NOT NULL DEFAULT 0"))

        if "colaboradores" in existing_tables:
            cols = {c["name"] for c in inspector.get_columns("colaboradores")}
            if "entidade_id" not in cols:
                conn.execute(text("ALTER TABLE colaboradores ADD COLUMN entidade_id INTEGER"))

        if "inscricao" in existing_tables:
            dups = conn.execute(text(
                "SELECT evento_id, atleta_id FROM inscricao GROUP BY evento_id, atleta_id HAVING COUNT(*) > 1"
            )).fetchall()
            if not dups:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_inscricao_evento_atleta ON inscricao (evento_id, atleta_id)"
                ))

        if "mensalidade_atleta" in existing_tables:
            dups_m = conn.execute(text(
                "SELECT entidade_id, atleta_id, mes_referencia FROM mensalidade_atleta "
                "GROUP BY entidade_id, atleta_id, mes_referencia HAVING COUNT(*) > 1"
            )).fetchall()
            if not dups_m:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_mensalidade_entidade_atleta_mes "
                    "ON mensalidade_atleta (entidade_id, atleta_id, mes_referencia)"
                ))

        if "pagamentos" in existing_tables:
            dups_p = conn.execute(text(
                "SELECT inscricao_id FROM pagamentos GROUP BY inscricao_id HAVING COUNT(*) > 1"
            )).fetchall()
            if not dups_p:
                conn.execute(text(
                    "CREATE UNIQUE INDEX IF NOT EXISTS uq_pagamento_inscricao ON pagamentos (inscricao_id)"
                ))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
