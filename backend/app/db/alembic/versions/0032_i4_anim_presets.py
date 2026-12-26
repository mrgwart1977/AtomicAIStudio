"""AVEP-2-I4 — anim_presets: durable user animation preset definitions.

Additive + idempotent. One new table only; nothing existing is
touched. project_id is NULLABLE: a NULL row is a shared-scope preset
(visible to all projects, untouched by project lifecycle); a non-NULL
row is project-scoped and cascades on project deletion. Built-in
presets are code-registry definitions, never rows.

Downgrade drops only this table. It is lossy by construction: I4
preset definitions cannot be represented in the predecessor schema,
so downgrading removes them — no lossless claim is made.
"""

import sqlalchemy as sa
from alembic import op

revision = "0032_i4"
down_revision = "0031_i2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if not insp.has_table("anim_presets"):
        op.create_table(
            "anim_presets",
            sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("project_id", sa.String(36),
                      sa.ForeignKey("projects.id", ondelete="CASCADE"),
                      nullable=True),
            sa.Column("scope", sa.String(10), nullable=False,
                      server_default="project"),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("description", sa.Text(), nullable=False,
                      server_default=""),
            sa.Column("category", sa.String(40), nullable=False,
                      server_default="general"),
            sa.Column("schema_version", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("template_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("provenance_json", sa.Text(), nullable=False,
                      server_default="{}"),
            sa.Column("favorite", sa.Boolean(), nullable=False,
                      server_default="0"),
            sa.Column("revision", sa.Integer(), nullable=False,
                      server_default="1"),
            sa.Column("created_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True),
                      nullable=False),
            sa.CheckConstraint("scope IN ('project','shared')",
                               name="ck_anim_preset_scope"),
        )
        op.create_index("ix_anim_presets_project_id", "anim_presets",
                        ["project_id"])
        op.create_index("ix_anim_presets_scope", "anim_presets",
                        ["scope"])
        op.create_index("ix_anim_presets_favorite", "anim_presets",
                        ["favorite"])


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("anim_presets"):
        op.drop_index("ix_anim_presets_favorite", table_name="anim_presets")
        op.drop_index("ix_anim_presets_scope", table_name="anim_presets")
        op.drop_index("ix_anim_presets_project_id", table_name="anim_presets")
        op.drop_table("anim_presets")
