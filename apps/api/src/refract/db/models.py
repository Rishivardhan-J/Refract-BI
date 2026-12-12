"""Relational schema. Dialect-neutral types only (JSON, String, Integer) so Postgres and SQLite share one definition.
Every tenant-owned table carries `workspace_id`; the API scopes every query by it."""
import sqlalchemy as sa
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Workspace(Base):
    __tablename__ = "workspaces"
    id: Mapped[str] = mapped_column(sa.String(64), primary_key=True)
    owner_user_id: Mapped[str] = mapped_column(sa.String(128), unique=True)
    created_at: Mapped[str] = mapped_column(sa.String(32))


class DatasetRow(Base):
    __tablename__ = "datasets"
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(sa.ForeignKey("workspaces.id"), index=True)
    name: Mapped[str] = mapped_column(sa.String(255))
    table_name: Mapped[str] = mapped_column(sa.String(128))
    version: Mapped[int] = mapped_column(sa.Integer, default=0)  # head
    semantic: Mapped[dict] = mapped_column(sa.JSON)
    created_at: Mapped[str] = mapped_column(sa.String(32))
    updated_at: Mapped[str] = mapped_column(sa.String(32))
    expires_at: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)  # upload expiry (P6); None = keep
    privacy: Mapped[dict] = mapped_column(sa.JSON, default=dict)  # column -> {"share_examples": bool} (P6)


class DatasetVersionRow(Base):
    __tablename__ = "dataset_versions"
    dataset_id: Mapped[str] = mapped_column(sa.ForeignKey("datasets.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    entry: Mapped[dict] = mapped_column(sa.JSON)  # HistoryEntry: kind, op, counts, raw contract, refresh report
    profile: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)
    parquet_key: Mapped[str] = mapped_column(sa.String(255))


class RunRow(Base):
    __tablename__ = "runs"
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(sa.ForeignKey("workspaces.id"), index=True)
    dataset_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    question: Mapped[str] = mapped_column(sa.String(600))
    status: Mapped[str] = mapped_column(sa.String(16))  # running | done | error
    events: Mapped[list] = mapped_column(sa.JSON)
    candidates: Mapped[list] = mapped_column(sa.JSON)
    ambiguous_term: Mapped[str | None] = mapped_column(sa.String(128), nullable=True)
    created_at: Mapped[str] = mapped_column(sa.String(32))
    kind: Mapped[str] = mapped_column(sa.String(8), default="ask")  # ask | why (how to re-run after a crash)
    request: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)  # inputs needed to re-run a why run
    worker_id: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    heartbeat_at: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)
    attempts: Mapped[int] = mapped_column(sa.Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(sa.Float, default=0.0)
    tokens: Mapped[int] = mapped_column(sa.Integer, default=0)


class LlmUsageRow(Base):
    """One row per model call: the cost ledger behind per-run budgets and the per-workspace daily cap."""
    __tablename__ = "llm_usage"
    id: Mapped[int] = mapped_column(sa.Integer, primary_key=True, autoincrement=True)
    workspace_id: Mapped[str] = mapped_column(sa.String(64), index=True)
    run_id: Mapped[str | None] = mapped_column(sa.String(32), nullable=True, index=True)
    node: Mapped[str] = mapped_column(sa.String(32))
    model: Mapped[str] = mapped_column(sa.String(64))
    tokens_in: Mapped[int] = mapped_column(sa.Integer, default=0)
    tokens_out: Mapped[int] = mapped_column(sa.Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(sa.Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(sa.Integer, default=0)
    ok: Mapped[bool] = mapped_column(sa.Boolean, default=True)
    created_at: Mapped[str] = mapped_column(sa.String(32), index=True)


class DashboardRow(Base):
    __tablename__ = "dashboards"
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(sa.ForeignKey("workspaces.id"), index=True)
    dataset_id: Mapped[str] = mapped_column(sa.ForeignKey("datasets.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(sa.String(120))
    version: Mapped[int] = mapped_column(sa.Integer, default=0)  # head
    seen_dataset_version: Mapped[int] = mapped_column(sa.Integer, default=0)  # last data version the user acknowledged
    created_at: Mapped[str] = mapped_column(sa.String(32))
    updated_at: Mapped[str] = mapped_column(sa.String(32))


class DashboardVersionRow(Base):
    __tablename__ = "dashboard_versions"
    dashboard_id: Mapped[str] = mapped_column(sa.ForeignKey("dashboards.id", ondelete="CASCADE"), primary_key=True)
    version: Mapped[int] = mapped_column(sa.Integer, primary_key=True)
    spec: Mapped[dict] = mapped_column(sa.JSON)
    description: Mapped[str] = mapped_column(sa.String(255))
    created_at: Mapped[str] = mapped_column(sa.String(32))


class ShareLinkRow(Base):
    __tablename__ = "share_links"
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(sa.ForeignKey("workspaces.id"), index=True)
    dashboard_id: Mapped[str] = mapped_column(sa.ForeignKey("dashboards.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(sa.String(64), unique=True, index=True)
    dashboard_version: Mapped[int] = mapped_column(sa.Integer)
    dataset_version: Mapped[int] = mapped_column(sa.Integer)
    # Immutable snapshot: dataset version numbers are reused after undo + a new edit, so the link owns a copy of the
    # Parquet (parquet_key) and of the spec + semantic layer it was created from.
    snapshot: Mapped[dict] = mapped_column(sa.JSON)
    parquet_key: Mapped[str] = mapped_column(sa.String(255))
    created_at: Mapped[str] = mapped_column(sa.String(32))
    expires_at: Mapped[str] = mapped_column(sa.String(32))
    revoked_at: Mapped[str | None] = mapped_column(sa.String(32), nullable=True)


class FeedbackRow(Base):
    """A 👍/👎 on an answer or a "Why?" result, with a server-side snapshot of what the user saw, plus triage state.
    Accepted rows can be exported as eval cases; nothing reaches the eval set without a human accepting it."""

    __tablename__ = "feedback"
    __table_args__ = (sa.UniqueConstraint("workspace_id", "run_id", name="uq_feedback_workspace_run"),)
    id: Mapped[str] = mapped_column(sa.String(32), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(sa.ForeignKey("workspaces.id"), index=True)
    dataset_id: Mapped[str] = mapped_column(sa.String(32), index=True)
    dataset_name: Mapped[str] = mapped_column(sa.String(255))
    run_id: Mapped[str] = mapped_column(sa.String(32))
    dataset_version: Mapped[int] = mapped_column(sa.Integer, default=0)
    kind: Mapped[str] = mapped_column(sa.String(16))  # answer | why
    verdict: Mapped[str] = mapped_column(sa.String(8))  # up | down
    question: Mapped[str] = mapped_column(sa.String(600))
    reasons: Mapped[list] = mapped_column(sa.JSON)
    comment: Mapped[str] = mapped_column(sa.String(1000), default="")
    snapshot: Mapped[dict] = mapped_column(sa.JSON)
    triage: Mapped[str] = mapped_column(sa.String(16), default="new")  # new | accepted | rejected
    expected: Mapped[dict | None] = mapped_column(sa.JSON, nullable=True)  # {kind: sql|clarify|abstain, sql?, category?}
    created_at: Mapped[str] = mapped_column(sa.String(32))
    updated_at: Mapped[str] = mapped_column(sa.String(32))
