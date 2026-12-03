"""Frozen SQL schema used by the initial migration."""

from sqlalchemy import (
    JSON,
    Column,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    String,
    Table,
    Text,
    UniqueConstraint,
)

metadata = MetaData()


def ident():
    return Column("id", String(80), primary_key=True)


def required(name, kind=Text):
    return Column(name, kind, nullable=False)


def ref(name, table):
    return Column(name, String(80), ForeignKey(f"{table}.id"), nullable=False, index=True)


workspaces = Table("workspaces", metadata, ident(), required("name"))
channels = Table(
    "channels",
    metadata,
    ident(),
    ref("workspace_id", "workspaces"),
    required("name"),
    required("niche"),
    required("language"),
    required("timezone"),
    required("config", JSON),
)
topics = Table(
    "topics",
    metadata,
    ident(),
    ref("workspace_id", "workspaces"),
    required("title"),
    required("source"),
    required("url"),
    required("score", Float),
    required("discovered_at"),
    required("country"),
    required("fingerprint", String(64)),
    required("details", JSON),
    UniqueConstraint("workspace_id", "fingerprint"),
)
projects = Table(
    "video_projects",
    metadata,
    ident(),
    ref("workspace_id", "workspaces"),
    ref("channel_id", "channels"),
    required("idea"),
    required("title"),
    required("profile"),
    required("content_type"),
    required("duration_seconds", Integer),
    required("budget_usd", Numeric(12, 4)),
    required("version", Integer),
    required("status", String(40)),
    required("created_at"),
    required("updated_at"),
    Column("error", Text),
    Column("topic_id", String(80), ForeignKey("topics.id")),
    required("request_key", String(128)),
    required("request_hash", String(64)),
    UniqueConstraint("workspace_id", "request_key"),
)
revisions = Table(
    "project_revisions",
    metadata,
    ident(),
    ref("project_id", "video_projects"),
    required("version", Integer),
    required("scenes", JSON),
    required("research", JSON),
    required("quality", JSON),
    required("assets", JSON),
    required("checkpoint", Integer),
    required("regenerations", Integer),
    required("created_at"),
    UniqueConstraint("project_id", "version"),
)
runs = Table(
    "workflow_executions",
    metadata,
    ident(),
    ref("revision_id", "project_revisions"),
    required("status", String(30)),
    required("attempt", Integer),
    required("created_at"),
    UniqueConstraint("revision_id", "attempt"),
)
events = Table(
    "audit_logs",
    metadata,
    Column("id", Integer, primary_key=True),
    ref("project_id", "video_projects"),
    required("version", Integer),
    required("status"),
    required("message"),
    required("created_at"),
)
approvals = Table(
    "approvals",
    metadata,
    ident(),
    ref("revision_id", "project_revisions"),
    required("actor"),
    required("decision"),
    required("reason"),
    required("created_at"),
)
publications = Table(
    "publishing_jobs",
    metadata,
    ident(),
    ref("workspace_id", "workspaces"),
    ref("project_id", "video_projects"),
    required("version", Integer),
    required("platform"),
    required("status"),
    required("scheduled_at"),
    Column("external_id", Text),
    required("metadata", JSON),
    UniqueConstraint("project_id", "version", "platform"),
)
snapshots = Table(
    "analytics_snapshots",
    metadata,
    ident(),
    ref("publication_id", "publishing_jobs"),
    required("observed_at"),
    required("metrics", JSON),
    UniqueConstraint("publication_id", "observed_at"),
)
costs = Table(
    "cost_records",
    metadata,
    ident(),
    ref("workspace_id", "workspaces"),
    ref("revision_id", "project_revisions"),
    required("provider"),
    required("estimated_usd", Numeric(12, 4)),
    required("reserved_usd", Numeric(12, 4)),
    required("actual_usd", Numeric(12, 4)),
    required("created_at"),
    required("usage", JSON),
    UniqueConstraint("revision_id", "provider"),
)
media = Table(
    "media_assets",
    metadata,
    ident(),
    ref("revision_id", "project_revisions"),
    required("name"),
    required("storage_key"),
    required("sha256", String(64)),
    required("size_bytes", Integer),
    required("license"),
    UniqueConstraint("revision_id", "name"),
)
webhooks = Table("webhook_events", metadata, ident(), required("received_at"), required("result", JSON))
Index("ix_publication_due", publications.c.status, publications.c.scheduled_at)
Index("ix_projects_workspace_created", projects.c.workspace_id, projects.c.created_at)
