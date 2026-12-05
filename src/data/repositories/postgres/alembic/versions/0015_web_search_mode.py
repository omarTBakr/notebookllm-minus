"""chats.web_search: an on/off switch becomes off, auto or always

"Ground with web search" was a boolean that searched every question. It now
has three modes (shared.enums.WebSearchMode): off, auto (the query planner
decides per question) and always. A notebook that had it on keeps searching
every question, so true becomes 'always' and false 'off'.

Both directions check the column's current type first, so running one twice
(or on a database created after the change) does nothing.

Revision ID: 0015_web_search_mode
Revises: 0014_app_settings
Create Date: 2026-12-05
"""

from typing import Sequence, Union

from alembic import op

revision: str = "0015_web_search_mode"
down_revision: Union[str, Sequence[str], None] = "0014_app_settings"
branch_labels = None
depends_on = None


def _column_type_is(data_type: str) -> str:
    return (
        "EXISTS (SELECT 1 FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = 'chats' "
        f"AND column_name = 'web_search' AND data_type = '{data_type}')"
    )


def upgrade() -> None:
    op.execute(f"""
        DO $$
        BEGIN
            IF {_column_type_is('boolean')} THEN
                ALTER TABLE chats ALTER COLUMN web_search DROP DEFAULT;
                ALTER TABLE chats ALTER COLUMN web_search TYPE VARCHAR(10)
                    USING CASE WHEN web_search THEN 'always' ELSE 'off' END;
                ALTER TABLE chats ALTER COLUMN web_search SET DEFAULT 'off';
            END IF;
        END $$;
        """)


def downgrade() -> None:
    # 'auto' has no boolean equivalent; it searched some questions, so it
    # comes back as on.
    op.execute(f"""
        DO $$
        BEGIN
            IF {_column_type_is('character varying')} THEN
                ALTER TABLE chats ALTER COLUMN web_search DROP DEFAULT;
                ALTER TABLE chats ALTER COLUMN web_search TYPE BOOLEAN
                    USING web_search <> 'off';
                ALTER TABLE chats ALTER COLUMN web_search SET DEFAULT false;
            END IF;
        END $$;
        """)
