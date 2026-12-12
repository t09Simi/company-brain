"""Store extracted document pages and chunks."""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "151e8f4b523a"
down_revision = "bbfd2f759489"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("failure_reason", sa.Text(), nullable=True))
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('pending', 'extracted', 'ready', 'failed')",
    )

    op.create_table(
        "document_pages",
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("page_number", sa.Integer(), primary_key=True),
        sa.Column("has_extractable_text", sa.Boolean(), nullable=False),
        sa.CheckConstraint("page_number > 0", name="ck_document_pages_page_number"),
    )

    op.create_table(
        "document_chunks",
        sa.Column(
            "document_id",
            sa.Integer(),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("ordinal", sa.Integer(), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("page_spans", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("ordinal > 0", name="ck_document_chunks_ordinal"),
        sa.CheckConstraint(
            "jsonb_typeof(page_spans) = 'array' AND page_spans <> '[]'::jsonb",
            name="ck_document_chunks_page_spans",
        ),
    )


def downgrade() -> None:
    op.drop_table("document_chunks")
    op.drop_table("document_pages")

    op.execute(
        """
        UPDATE documents
        SET status = CASE WHEN pdf_bytes IS NULL THEN 'failed' ELSE 'pending' END
        WHERE status = 'extracted'
        """
    )
    op.drop_constraint("ck_documents_status", "documents", type_="check")
    op.create_check_constraint(
        "ck_documents_status",
        "documents",
        "status IN ('pending', 'ready', 'failed')",
    )
    op.drop_column("documents", "failure_reason")