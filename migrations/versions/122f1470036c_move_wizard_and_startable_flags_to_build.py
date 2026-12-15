"""move wizard and startable flags to build

Revision ID: 122f1470036c
Revises: a31d062ef2ac
Create Date: 2026-12-14 21:20:43.348047

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "122f1470036c"
down_revision: Union[str, Sequence[str], None] = "a31d062ef2ac"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("build", sa.Column("install_wizard", sa.Boolean(), nullable=True))
    op.add_column("build", sa.Column("upgrade_wizard", sa.Boolean(), nullable=True))
    op.add_column("build", sa.Column("startable", sa.Boolean(), nullable=True))

    op.execute(
        """
        UPDATE build
        SET install_wizard = (
                SELECT version.install_wizard FROM version
                WHERE version.id = build.version_id
            ),
            upgrade_wizard = (
                SELECT version.upgrade_wizard FROM version
                WHERE version.id = build.version_id
            ),
            startable = (
                SELECT version.startable FROM version
                WHERE version.id = build.version_id
            )
        """
    )

    op.drop_column("version", "install_wizard")
    op.drop_column("version", "upgrade_wizard")
    op.drop_column("version", "startable")


def downgrade() -> None:
    """Downgrade schema."""
    op.add_column("version", sa.Column("install_wizard", sa.Boolean(), nullable=True))
    op.add_column("version", sa.Column("upgrade_wizard", sa.Boolean(), nullable=True))
    op.add_column("version", sa.Column("startable", sa.Boolean(), nullable=True))

    # Per-build flags may differ after upgrade; collapse to the first build.
    op.execute(
        """
        UPDATE version
        SET install_wizard = (
                SELECT build.install_wizard FROM build
                WHERE build.version_id = version.id
                ORDER BY build.id
                LIMIT 1
            ),
            upgrade_wizard = (
                SELECT build.upgrade_wizard FROM build
                WHERE build.version_id = version.id
                ORDER BY build.id
                LIMIT 1
            ),
            startable = (
                SELECT build.startable FROM build
                WHERE build.version_id = version.id
                ORDER BY build.id
                LIMIT 1
            )
        """
    )

    op.drop_column("build", "install_wizard")
    op.drop_column("build", "upgrade_wizard")
    op.drop_column("build", "startable")
