"""Check runs and their trials. Reads take the workspace id, which routes pass only for a workspace
the user owns. Every change of a trial's status is conditional on the status it leaves, so a trial is
claimed once and a stopped run's trials cannot be finished as passed afterwards."""

from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from core.db import metadata

check_runs = sa.Table(
    "check_runs", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("agent_id", sa.String),
    sa.Column("user_id", sa.String),
    sa.Column("credential_id", sa.String),
    sa.Column("model", sa.String),
    sa.Column("effort", sa.String),
    sa.Column("status", sa.String),
    sa.Column("max_cost_micros", sa.BigInteger),
    sa.Column("max_tokens", sa.BigInteger),
    sa.Column("spent_cost_micros", sa.BigInteger),
    sa.Column("tokens", sa.JSON),
    sa.Column("check_versions", sa.JSON),
    sa.Column("mcp_confirmed", sa.JSON),
    sa.Column("error", sa.Text),
    sa.Column("created_at", sa.DateTime(timezone=True)),
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("ended_at", sa.DateTime(timezone=True)),
    sa.Column("trigger", sa.String),
    sa.Column("proposal_id", sa.String),
)

check_trials = sa.Table(
    "check_trials", metadata,
    sa.Column("id", sa.String, primary_key=True),
    sa.Column("run_id", sa.String),
    sa.Column("check_id", sa.String),
    sa.Column("title", sa.String),
    sa.Column("arm", sa.String),
    sa.Column("n", sa.Integer),
    sa.Column("seq", sa.Integer),
    sa.Column("status", sa.String),
    sa.Column("workspace_id", sa.String),
    sa.Column("grades", sa.JSON),
    sa.Column("answer", sa.Text),
    sa.Column("tokens", sa.JSON),
    sa.Column("cost_micros", sa.BigInteger),
    sa.Column("error", sa.Text),
    sa.Column("started_at", sa.DateTime(timezone=True)),
    sa.Column("ended_at", sa.DateTime(timezone=True)),
)

ACTIVE = ("queued", "running")
RUN_STATUSES = (*ACTIVE, "done", "stopped", "over_budget", "failed")
FINISHED = ("passed", "failed", "error", "skipped")


async def add(db: AsyncSession, run: dict, trials: list[dict]) -> None:
    await db.execute(check_runs.insert().values(**run))
    if trials:
        await db.execute(check_trials.insert(), trials)


async def list_for(db: AsyncSession, agent_id: str, limit: int) -> list[dict]:
    query = sa.select(check_runs).where(check_runs.c.agent_id == agent_id).order_by(check_runs.c.created_at.desc()).limit(limit)
    return [dict(r) for r in (await db.execute(query)).mappings()]


async def get(db: AsyncSession, agent_id: str, run_id: str) -> dict | None:
    row = (await db.execute(sa.select(check_runs).where(check_runs.c.agent_id == agent_id, check_runs.c.id == run_id))).mappings().first()
    return dict(row) if row else None


async def run_by_id(db: AsyncSession, run_id: str) -> dict | None:
    row = (await db.execute(sa.select(check_runs).where(check_runs.c.id == run_id))).mappings().first()
    return dict(row) if row else None


async def trials_of(db: AsyncSession, run_id: str) -> list[dict]:
    query = sa.select(check_trials).where(check_trials.c.run_id == run_id).order_by(check_trials.c.seq)
    return [dict(r) for r in (await db.execute(query)).mappings()]


async def active(db: AsyncSession, agent_id: str) -> bool:
    query = sa.select(check_runs.c.id).where(check_runs.c.agent_id == agent_id, check_runs.c.status.in_(ACTIVE))
    return (await db.execute(query)).first() is not None


async def has_model(db: AsyncSession, agent_id: str, model: str) -> bool:
    query = sa.select(check_runs.c.id).where(check_runs.c.agent_id == agent_id, check_runs.c.model == model).limit(1)
    return (await db.execute(query)).first() is not None


async def next_pending(db: AsyncSession, skip: set[str]) -> dict | None:
    """The next trial to start: the oldest active run's first pending trial, leaving out runs in `skip`."""
    query = (
        sa.select(check_trials).join(check_runs, check_runs.c.id == check_trials.c.run_id)
        .where(check_runs.c.status.in_(ACTIVE), check_trials.c.status == "pending", check_trials.c.run_id.not_in(skip))
        .order_by(check_runs.c.created_at, check_trials.c.seq).limit(1)
    )
    row = (await db.execute(query)).mappings().first()
    return dict(row) if row else None


async def claim(db: AsyncSession, trial_id: str, workspace_id: str, at: datetime) -> bool:
    query = check_trials.update().where(check_trials.c.id == trial_id, check_trials.c.status == "pending").values(status="running", workspace_id=workspace_id, started_at=at)
    return (await db.execute(query)).rowcount == 1


async def finish(db: AsyncSession, trial_id: str, **values) -> bool:
    """Ends a running trial; false when it was no longer running (its run was stopped)."""
    query = check_trials.update().where(check_trials.c.id == trial_id, check_trials.c.status == "running").values(**values)
    return (await db.execute(query)).rowcount == 1


async def set_usage(db: AsyncSession, trial_id: str, tokens: dict, cost_micros: int | None) -> None:
    await db.execute(check_trials.update().where(check_trials.c.id == trial_id).values(tokens=tokens, cost_micros=cost_micros))


async def skip_pending(db: AsyncSession, run_id: str, reason: str, at: datetime, check_id: str | None = None) -> int:
    query = check_trials.update().where(check_trials.c.run_id == run_id, check_trials.c.status == "pending")
    if check_id:
        query = query.where(check_trials.c.check_id == check_id)
    return (await db.execute(query.values(status="skipped", error=reason, ended_at=at))).rowcount


async def stop_running(db: AsyncSession, run_id: str, reason: str, at: datetime) -> list[str]:
    """Marks a run's running trials skipped; returns their workspaces, to delete."""
    query = sa.select(check_trials.c.workspace_id).where(check_trials.c.run_id == run_id, check_trials.c.status == "running")
    spaces = [w for (w,) in (await db.execute(query)) if w]
    await db.execute(check_trials.update().where(check_trials.c.run_id == run_id, check_trials.c.status == "running").values(status="skipped", error=reason, ended_at=at))
    return spaces


async def update_run(db: AsyncSession, run_id: str, only_if: tuple[str, ...] = ACTIVE, **values) -> bool:
    query = check_runs.update().where(check_runs.c.id == run_id, check_runs.c.status.in_(only_if)).values(**values)
    return (await db.execute(query)).rowcount == 1


async def pending_left(db: AsyncSession, run_id: str) -> int:
    query = sa.select(sa.func.count()).select_from(check_trials).where(check_trials.c.run_id == run_id, check_trials.c.status.in_(("pending", "running")))
    return (await db.execute(query)).scalar_one()


async def interrupt(db: AsyncSession, at: datetime) -> list[str]:
    """After a restart: running trials become errors and running runs go back to queued. Returns the
    workspaces of every trial that may still have a copy: interrupted ones, and finished ones whose
    copy was never confirmed deleted."""
    # shortcut: an interrupted trial's spend is lost, as its usage is written when it ends; write usage per model call if restarts mid-run turn out common.
    query = sa.select(check_trials.c.workspace_id).where(check_trials.c.workspace_id.is_not(None))
    spaces = [w for (w,) in await db.execute(query)]
    await db.execute(check_trials.update().where(check_trials.c.status == "running").values(status="error", error="The run was interrupted by a restart of Echo.", ended_at=at))
    await db.execute(check_runs.update().where(check_runs.c.status == "running").values(status="queued"))
    return spaces


async def forget_workspace(db: AsyncSession, workspace_id: str) -> None:
    """A trial's copy is deleted; nothing is left to clean up for it."""
    await db.execute(check_trials.update().where(check_trials.c.workspace_id == workspace_id).values(workspace_id=None))


async def delete(db: AsyncSession, agent_id: str, run_id: str) -> bool:
    found = await db.execute(check_runs.select().where(check_runs.c.agent_id == agent_id, check_runs.c.id == run_id, check_runs.c.status.not_in(ACTIVE)))
    if found.first() is None:
        return False
    await db.execute(check_trials.delete().where(check_trials.c.run_id == run_id))
    await db.execute(check_runs.delete().where(check_runs.c.id == run_id))
    return True


async def prune(db: AsyncSession, agent_id: str, keep: int) -> None:
    """Deletes the workspace's finished runs past the newest `keep`."""
    query = (
        sa.select(check_runs.c.id).where(check_runs.c.agent_id == agent_id, check_runs.c.status.not_in(ACTIVE))
        .order_by(check_runs.c.created_at.desc()).offset(keep)
    )
    old = [r for (r,) in await db.execute(query)]
    if old:
        await db.execute(check_trials.delete().where(check_trials.c.run_id.in_(old)))
        await db.execute(check_runs.delete().where(check_runs.c.id.in_(old)))
