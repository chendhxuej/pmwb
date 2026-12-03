"""市场资讯收集表

pmwb_market_intel：政策/规划/指标/宣传，原文快照 + 溯源锚点。

⚠ 项目 alembic 存在多 head（坏壳 20260908105939），执行须显式指定：
  alembic upgrade 20261203000001

Revision ID: 20261203000001
Revises: 20261126000001
Create Date: 2026-12-03
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import mysql

revision = "20261203000001"
down_revision = "20261126000001"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "pmwb_market_intel",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("title", sa.String(500), nullable=False),
        sa.Column("category", sa.String(32), nullable=False, server_default="promo"),
        sa.Column("org_level", sa.String(32), server_default="other"),
        sa.Column("biz_line", sa.String(32), server_default="general"),
        sa.Column("origin", sa.String(16), nullable=False, server_default="oa"),
        sa.Column("source_id", sa.String(128)),
        sa.Column("source_url", sa.String(1024)),
        sa.Column("source_name", sa.String(512)),
        sa.Column("publish_date", sa.Date()),
        sa.Column("captured_at", sa.DateTime()),
        sa.Column("summary", sa.Text()),
        sa.Column("raw_text", sa.Text().with_variant(mysql.LONGTEXT, "mysql")),
        sa.Column("quote", sa.Text()),
        sa.Column("ai_summary", sa.Text()),
        sa.Column("metric_name", sa.String(255)),
        sa.Column("baseline_value", sa.String(128)),
        sa.Column("target_value", sa.String(128)),
        sa.Column("target_period", sa.String(128)),
        sa.Column("snapshot_path", sa.String(1024)),
        sa.Column("attachments", sa.Text()),
        sa.Column("domain_code", sa.String(64)),
        sa.Column("tags", sa.String(512)),
        sa.Column("process_status", sa.String(16), server_default="raw"),
        sa.Column("relevance_hit", sa.String(512)),
        sa.Column("is_starred", sa.Boolean(), server_default=sa.false()),
        sa.Column("note", sa.Text()),
        sa.Column("dedup_key", sa.String(64), nullable=False),
        sa.Column("created_at", sa.DateTime()),
        sa.Column("updated_at", sa.DateTime()),
        sa.UniqueConstraint("dedup_key", name="uk_mi_dedup"),
        mysql_charset="utf8mb4",
        comment="市场资讯收集表（政策/规划/指标/宣传）",
    )
    op.create_index("idx_mi_cat_date", "pmwb_market_intel", ["category", "publish_date"])
    op.create_index("idx_mi_org", "pmwb_market_intel", ["org_level", "biz_line"])
    op.create_index("idx_mi_status", "pmwb_market_intel", ["process_status"])
    op.create_index("idx_mi_source", "pmwb_market_intel", ["source_id"])


def downgrade():
    op.drop_table("pmwb_market_intel")
