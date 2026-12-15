"""Move install_wizard, upgrade_wizard and startable from version to build

Revision ID: 475b0c1312c8
Revises: a31d062ef2ac
Create Date: 2026-12-15 00:00:00.000000

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "475b0c1312c8"
down_revision: Union[str, Sequence[str], None] = "a31d062ef2ac"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

FLAGS = ("install_wizard", "upgrade_wizard", "startable")


def upgrade() -> None:
    with op.batch_alter_table("build") as batch_op:
        for flag in FLAGS:
            batch_op.add_column(sa.Column(flag, sa.Boolean(), nullable=True))

    for flag in FLAGS:
        op.execute(
            f"""
            UPDATE build
            SET {flag} = (
                SELECT {flag} FROM version WHERE version.id = build.version_id
            )
            """
        )

    with op.batch_alter_table("version") as batch_op:
        for flag in FLAGS:
            batch_op.drop_column(flag)


def downgrade() -> None:
    with op.batch_alter_table("version") as batch_op:
        for flag in FLAGS:
            batch_op.add_column(sa.Column(flag, sa.Boolean(), nullable=True))

    # A version keeps one value: its first build's
    for flag in FLAGS:
        op.execute(
            f"""
            UPDATE version
            SET {flag} = (
                SELECT {flag} FROM build
                WHERE build.version_id = version.id
                ORDER BY build.id
                LIMIT 1
            )
            """
        )

    with op.batch_alter_table("build") as batch_op:
        for flag in FLAGS:
            batch_op.drop_column(flag)
