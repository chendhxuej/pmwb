"""客诉工单 AI 主体真实问题识别字段

⚠ 项目 alembic 存在多 head，执行须显式指定：
  alembic upgrade 20261208000001

Revision ID: 20261208000001
Revises: 20261203000001
Create Date: 2026-12-08
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208000001"
down_revision = "20261203000001"
branch_labels = None
depends_on = None

COLS = (
    ("real_problem_code", sa.String(16)),
    ("real_problem", sa.String(64)),
    ("real_problem_intent", sa.String(32)),
    ("real_problem_object", sa.String(32)),
    ("real_problem_mechanism", sa.String(32)),
    ("real_problem_evidence", sa.Text()),
    ("real_problem_confidence", sa.Float()),
    ("real_problem_status", sa.String(8)),
    ("real_problem_source", sa.String(16)),
    ("real_problem_version", sa.String(32)),
)


def upgrade():
    for name, typ in COLS:
        op.add_column("pmwb_complaint_ticket", sa.Column(name, typ, nullable=True))
    op.create_index("idx_ct_real_problem", "pmwb_complaint_ticket", ["real_problem_code"])
    op.create_index("idx_ct_rp_source", "pmwb_complaint_ticket", ["real_problem_source"])


def downgrade():
    op.drop_index("idx_ct_rp_source", table_name="pmwb_complaint_ticket")
    op.drop_index("idx_ct_real_problem", table_name="pmwb_complaint_ticket")
    for name, _ in reversed(COLS):
        op.drop_column("pmwb_complaint_ticket", name)
