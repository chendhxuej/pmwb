"""问题台账接入 AI 真实问题锚点。

- pmwb_complaint_problem 新增 real_problem_code（RPxx）列与索引；
  与既有 rootcause_no / module_problem_id 三锚共存，不迁移存量、不改状态流。
- 显式 revision，规避库内坏壳造成的 multiple heads。
"""
from alembic import op
import sqlalchemy as sa

revision = "20261208000002"
down_revision = "20261208000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "pmwb_complaint_problem",
        sa.Column("real_problem_code", sa.String(16), nullable=True,
                  comment="AI 主体真实问题锚点（RPxx，批量投诉候选入账用）"),
    )
    op.create_index(
        "idx_cp_real_problem", "pmwb_complaint_problem", ["real_problem_code"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_cp_real_problem", table_name="pmwb_complaint_problem")
    op.drop_column("pmwb_complaint_problem", "real_problem_code")
