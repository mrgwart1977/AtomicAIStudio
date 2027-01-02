"""AVEP-4-I5 — integrated compositing: composite_layers.

Additive + idempotent. One new table only; nothing existing is
touched.

composite_layers: clip-scoped ``composite/v1`` state — one row per
clip (UNIQUE clip_id, CASCADE like anim_channels/spatial_bindings):
committed enabled flag, blend mode, composite-property lock and the
track-matte binding document (``matte_json``). The matte source is a
plain clip identity inside the JSON — no FK, so a deleted/absent
source is a declared evaluation/admission state, never a referential
violation (the trackcamera target-identity precedent).

Downgrade drops only this table. Lossy by construction: compositing
state cannot be represented in the predecessor schema.
"""

import sqlalchemy as sa
from alembic import op

revision = "0042_w4i5"
down_revision = "0041_w4i3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table("composite_layers"):
        op.create_table(
            "composite_layers",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"),
                      nullable=False),
            sa.Column("clip_id", sa.String(36),
                      sa.ForeignKey("timeline_clips.id",
                                    ondelete="CASCADE"),
                      nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False,
                      server_default="1"),
            sa.Column("blend_mode", sa.String(20), nullable=False,
                      server_default="normal"),
            sa.Column("locked", sa.Boolean(), nullable=False,
                      server_default="0"),
            sa.Column("matte_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("revision", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.UniqueConstraint("clip_id",
                                name="uq_composite_layers_clip"),
        )
        op.create_index("ix_composite_layers_project_id",
                        "composite_layers", ["project_id"])


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("composite_layers"):
        op.drop_index("ix_composite_layers_project_id",
                      table_name="composite_layers")
        op.drop_table("composite_layers")
