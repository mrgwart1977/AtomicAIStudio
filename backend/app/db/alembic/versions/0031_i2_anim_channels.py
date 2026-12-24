"""AVEP-1-I2 — anim_channels: durable per-clip animation channels.

Additive + idempotent. One new table only; nothing existing is
touched. clip_id cascades to timeline_clips so a deleted clip can
never leave orphan animation rows; project_id cascades for project
deletion. The (clip_id, param) unique constraint enforces one channel
per parameter per clip. Unanimated clips simply have no rows —
existing projects migrate with no visible transform change.

Downgrade drops only this table. It is lossy by construction: I2
animation state cannot be represented in the predecessor schema, so
downgrading removes it — no lossless claim is made.
"""

import sqlalchemy as sa
from alembic import op

revision = "0031_i2"
down_revision = "0030_u4"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table("anim_channels"):
        op.create_table(
            "anim_channels",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("clip_id", sa.String(36),
                      sa.ForeignKey("timeline_clips.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("param", sa.String(40), nullable=False),
            sa.Column("time_domain", sa.String(20), nullable=False,
                      server_default="clip_local"),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default="1"),
            sa.Column("static_value", sa.Float(), nullable=True),
            sa.Column("origin_tl_frames", sa.Integer(), nullable=False,
                      server_default="0"),
            sa.Column("keys_json", sa.Text(), nullable=False,
                      server_default="[]"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.UniqueConstraint("clip_id", "param",
                                name="uq_anim_channel"),
        )
        op.create_index("ix_anim_channels_project_id", "anim_channels",
                        ["project_id"])
        op.create_index("ix_anim_channels_clip_id", "anim_channels",
                        ["clip_id"])


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("anim_channels"):
        op.drop_index("ix_anim_channels_clip_id", table_name="anim_channels")
        op.drop_index("ix_anim_channels_project_id", table_name="anim_channels")
        op.drop_table("anim_channels")
