"""插件收件人：sa_info 增加 role_hint，支持默认只展示常用 SA。

- 全量同步人员中台后，插件弹窗 105 人平铺不便选择；
  role_hint 取自人员中台，前端据此分层（常用 SA vs 其他人员折叠）。
- 手工联系人 role_hint 为空，归入「其他人员」，搜索仍可命中。
- 显式 revision，规避库内坏壳造成的 multiple heads。
"""
from alembic import op
import sqlalchemy as sa

revision = "20261228000001"
down_revision = "20261209000001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sa_info",
        sa.Column(
            "role_hint",
            sa.String(length=64),
            nullable=True,
            comment="人员中台身份(如SA/产品经理)；空=手工联系人",
        ),
    )


def downgrade() -> None:
    op.drop_column("sa_info", "role_hint")
