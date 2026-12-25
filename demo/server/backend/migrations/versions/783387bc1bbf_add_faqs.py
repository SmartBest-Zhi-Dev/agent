"""Add knowledge base FAQs."""

import sqlalchemy as sa
from alembic import op

revision = "783387bc1bbf"
down_revision = "4dc3ffc33a7e"


def upgrade():
    op.create_table(
        "faqs",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kb_id", sa.Integer(), sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.String(500), nullable=False),
        sa.Column("aliases", sa.JSON(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("revision", sa.String(36), nullable=False),
    )
    op.create_index("ix_faqs_kb_id", "faqs", ["kb_id"])


def downgrade():
    op.drop_index("ix_faqs_kb_id", table_name="faqs")
    op.drop_table("faqs")
