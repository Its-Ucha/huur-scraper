from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

from src.apply.models import ApplyResult

LOGGER = logging.getLogger(__name__)


class ApplyWorker:
    """Runs queued applications one at a time, keeping blocking work off the event loop."""

    def __init__(
        self,
        run_job: Callable[[int], ApplyResult],
        on_result: Callable[[int, ApplyResult], Awaitable[None]],
    ) -> None:
        self._run_job = run_job
        self._on_result = on_result
        self._queue: asyncio.Queue[int] = asyncio.Queue()

    def enqueue(self, application_id: int) -> None:
        self._queue.put_nowait(application_id)

    @property
    def queue_length(self) -> int:
        return self._queue.qsize()

    def start(self) -> asyncio.Task:
        return asyncio.create_task(self.run())

    async def run(self) -> None:
        while True:
            application_id = await self._queue.get()
            try:
                result = await asyncio.to_thread(self._run_job, application_id)
                await self._on_result(application_id, result)
            except Exception as error:
                LOGGER.error(
                    "apply worker failed application_id=%s error=%s",
                    application_id, type(error).__name__,
                )
