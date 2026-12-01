"""rsuclubsyncstate add failure_reported_at (#757)

Revision ID: 5c1e8a2f9d47
Revises: 0f0275e26661
Create Date: 2026-12-01 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '5c1e8a2f9d47'
down_revision = '0f0275e26661'
branch_labels = None
depends_on = None


def upgrade(engine_name):
    globals()["upgrade_%s" % engine_name]()


def downgrade(engine_name):
    globals()["downgrade_%s" % engine_name]()




def upgrade_():
    op.add_column('rsuclubsyncstate', sa.Column('failure_reported_at', sa.DateTime(), nullable=True))


def downgrade_():
    op.drop_column('rsuclubsyncstate', 'failure_reported_at')


def upgrade_users():
    pass


def downgrade_users():
    pass
