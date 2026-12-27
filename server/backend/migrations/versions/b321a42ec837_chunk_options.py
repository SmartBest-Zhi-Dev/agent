"""Nullable options preserve existing documents and point IDs."""
from alembic import op
import sqlalchemy as sa

revision = "b321a42ec837"
down_revision = "783387bc1bbf"

columns = {
    "knowledge_bases": {"chunk_config": sa.JSON(), "retrieval_config": sa.JSON()},
    "documents": {"chunk_config": sa.JSON(), "applied_config": sa.JSON(),
                  "index_version": sa.String(36), "reembed": sa.Boolean()},
    "document_chunks": {"heading_path": sa.JSON(), "question": sa.Text()},
}


def upgrade():
    for table, fields in columns.items():
        for key, kind in fields.items():
            op.add_column(table, sa.Column(key, kind, nullable=True))


def downgrade():
    for table, fields in reversed(columns.items()):
        for key in fields:
            op.drop_column(table, key)
