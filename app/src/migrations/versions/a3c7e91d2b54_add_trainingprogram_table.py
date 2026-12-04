"""add trainingprogram table (#749)

Revision ID: a3c7e91d2b54
Revises: 5c1e8a2f9d47
Create Date: 2026-12-03 00:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3c7e91d2b54'
down_revision = '5c1e8a2f9d47'
branch_labels = None
depends_on = None


def upgrade(engine_name):
    globals()["upgrade_%s" % engine_name]()


def downgrade(engine_name):
    globals()["downgrade_%s" % engine_name]()




def upgrade_():
    op.create_table('trainingprogram',
    sa.Column('id', sa.Integer(), nullable=False),
    sa.Column('interest_id', sa.Integer(), nullable=True),
    sa.Column('rsu_race_id', sa.Integer(), nullable=False),
    sa.Column('name', sa.String(length=128), nullable=False),
    sa.Column('openbehavior', sa.Enum('auto', 'open', 'closed'), nullable=False),
    sa.Column('opendate', sa.Date(), nullable=False),
    sa.Column('closedate', sa.Date(), nullable=False),
    sa.Column('version_id', sa.Integer(), nullable=False),
    sa.ForeignKeyConstraint(['interest_id'], ['localinterest.id'], ),
    sa.PrimaryKeyConstraint('id')
    )


def downgrade_():
    op.drop_table('trainingprogram')


def upgrade_users():
    pass


def downgrade_users():
    pass
