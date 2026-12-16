"""Add vector embeddings to document chunks."""

from alembic import op


revision = "b35d47728f31"
down_revision = "151e8f4b523a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.execute(
        "ALTER TABLE document_chunks ADD COLUMN embedding vector(1536)"
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE documents AS d
        SET status = 'extracted'
        WHERE d.status = 'ready'
          AND EXISTS (
              SELECT 1
              FROM document_chunks AS c
              WHERE c.document_id = d.id
                AND c.embedding IS NOT NULL
          )
        """
    )
    op.drop_column("document_chunks", "embedding")