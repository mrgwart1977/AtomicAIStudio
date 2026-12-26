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
    # Index creation is separate + existence-guarded: a table created
    # via Base.metadata.create_all (model index=True columns) may
    # pre-exist without every index.
    insp = sa.inspect(op.get_bind())
    existing = {ix["name"] for ix in insp.get_indexes("anim_presets")}
    for name, cols in (("ix_anim_presets_project_id", ["project_id"]),
                       ("ix_anim_presets_scope", ["scope"]),
                       ("ix_anim_presets_favorite", ["favorite"])):
        if name not in existing:
            op.create_index(name, "anim_presets", cols)


def downgrade() -> None:
    conn = op.get_bind()
    insp = sa.inspect(conn)
    if insp.has_table("anim_presets"):
        existing = {ix["name"] for ix in insp.get_indexes("anim_presets")}
        for name in ("ix_anim_presets_favorite", "ix_anim_presets_scope",
                     "ix_anim_presets_project_id"):
            if name in existing:
                op.drop_index(name, table_name="anim_presets")
        op.drop_table("anim_presets")
