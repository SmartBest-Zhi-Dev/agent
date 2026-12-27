"""Shared assistant configuration and per-run knowledge scope."""
from alembic import op
import sqlalchemy as sa

revision = "af83d624b151"
down_revision = "b321a42ec837"


def upgrade():
    op.create_table("assistant_settings", sa.Column("id", sa.Integer(), primary_key=True),
                    sa.Column("config", sa.JSON(), nullable=False))
    op.add_column("chat_runs", sa.Column("kb_ids", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("chat_runs", "kb_ids")
    op.drop_table("assistant_settings")
