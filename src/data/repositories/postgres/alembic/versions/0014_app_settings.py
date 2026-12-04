"""App-wide settings: one row per key, a JSON value, who changed it and when.

The first key is ``guardrails_enabled``, the global guardrails switch in chat
settings. A key with no row falls back to its .env value.

Revision ID: 0014_app_settings
Revises: 0013_auth
Create Date: 2026-12-04
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0014_app_settings"
down_revision: Union[str, Sequence[str], None] = "0013_auth"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE IF NOT EXISTS app_settings (
            key VARCHAR(100) PRIMARY KEY,
            value JSONB NOT NULL,
            updated_by VARCHAR(200),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
        )
        """)


def downgrade() -> None:
    op.execute("DROP TABLE IF EXISTS app_settings")
