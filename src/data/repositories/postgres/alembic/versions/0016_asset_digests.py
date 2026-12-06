"""each document's digest: its key points, made once, read by Studio

Studio used to walk every chunk summary of a notebook for every tile -- a
694-chunk book was seventy generation calls per deck or quiz. A digest is made
once per document (at ingest, by the last summary batch, or by Studio for a
document without one) and every tile generates from it.

One row per document, keyed by asset_id: the primary key is what lets the
summary batches of one document race to build it with exactly one winner (an
insert that does nothing on conflict). `points` is a JSONB array of
{text, chunk_order, chunk_kind, linked_image}; `chunk_count` is the document's
chunk count when it was made, so a changed document reads as stale.

Revision ID: 0016_asset_digests
Revises: 0015_web_search_mode
Create Date: 2026-12-06

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016_asset_digests"
down_revision: Union[str, Sequence[str], None] = "0015_web_search_mode"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "asset_digests",
        sa.Column("id", sa.String(length=24), nullable=False),
        sa.Column("asset_id", sa.String(length=200), nullable=False),
        sa.Column("project_id", sa.String(length=200), nullable=False),
        sa.Column("language", sa.String(length=10), nullable=False, server_default=""),
        sa.Column("chunk_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column(
            "points",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("asset_id"),
        if_not_exists=True,
    )
    op.create_index(
        "ix_asset_digests_project_id",
        "asset_digests",
        ["project_id"],
        unique=False,
        if_not_exists=True,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_asset_digests_project_id", table_name="asset_digests", if_exists=True)
    op.drop_table("asset_digests", if_exists=True)
