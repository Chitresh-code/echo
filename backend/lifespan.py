import asyncio
import logging
import os
import tempfile
from contextlib import asynccontextmanager

from fastapi import FastAPI

from apps.chat.repositories import chats
from apps.chat.services import turn_service
from apps.chat.services.legacy_import import import_older_chats
from apps.chat.services.recorder import Writer
from apps.learning.services import run_loop, scheduler
from apps.usage.services import tracing
from core.config import get_settings
from sqlalchemy.ext.asyncio import async_sessionmaker

from core.db import create_engine, migrate
from sandbox.runner_sandbox import raise_for_runner_error, runner_client

logger = logging.getLogger(__name__)
# How long shutdown waits for the review and check run loops to unwind; a trial deleting its copy is the slow part.
SHUTDOWN_SECONDS = 15


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail at startup, not on the first request, when the environment or the data volume is wrong.
    settings = get_settings()
    # Before any agent exists: the SDK reads its trace settings once.
    tracing.configure()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=settings.data_dir):
        pass
    # Migrating before serving means no request ever sees an old schema.
    await asyncio.to_thread(migrate, settings.data_dir)
    # Models now come from each user's own keys; an old deployment's setting would otherwise look like it still did something.
    if "ECHO_MODELS" in os.environ:
        logger.warning("ECHO_MODELS is set but ignored: each user picks a model from their own provider keys")
    # Nothing works without the runner, so a missing or unanswering socket stops startup.
    try:
        async with runner_client(settings.runner_socket) as client:
            await raise_for_runner_error(await client.get("/health"))
    except Exception as exc:
        raise RuntimeError(f"The runner at {settings.runner_socket} did not answer its health check") from exc
    logger.info("Echo api started")
    app.state.db_engine = create_engine(settings.data_dir)
    # Whatever was running when the api last stopped is not running now; said before any page asks.
    async with async_sessionmaker(app.state.db_engine)() as db:
        if interrupted := await chats.interrupt_running(db):
            logger.warning("Marked %s turns interrupted by the last shutdown", interrupted)
        await db.commit()
    if imported := await import_older_chats(app.state.db_engine, settings.data_dir):
        logger.info("Imported %s chats from before chats were stored", imported)
    app.state.chat_writer = Writer(app.state.db_engine)
    app.state.chat_writer.start()
    reviews = asyncio.create_task(scheduler.loop(settings, app.state.db_engine))
    check_runs = asyncio.create_task(run_loop.loop(settings, app.state.db_engine))
    try:
        yield
    finally:
        # A review cut off here is running in the database and runs again at the next start.
        reviews.cancel()
        # A trial cut off here is marked interrupted at the next start and its run goes on.
        check_runs.cancel()
        # Both must have unwound before the engine is disposed, or a database call cut off mid-way never returns.
        await asyncio.wait([reviews, check_runs], timeout=SHUTDOWN_SECONDS)
        # Turns first, so their interrupted state is queued before the writer drains.
        await turn_service.shutdown()
        await app.state.chat_writer.stop()
        await app.state.db_engine.dispose()
