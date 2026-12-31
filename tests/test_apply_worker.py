from __future__ import annotations

import asyncio
import unittest

from src.apply.models import SUBMITTED, ApplyResult
from src.apply.worker import ApplyWorker


class ApplyWorkerTests(unittest.IsolatedAsyncioTestCase):
    async def until(self, predicate) -> None:
        while not predicate():
            await asyncio.sleep(0.01)

    async def stop(self, task: asyncio.Task) -> None:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def test_jobs_run_in_order_and_survive_errors(self):
        seen = []

        def run_job(i):
            if i == 2:
                raise RuntimeError("boom")
            return ApplyResult(SUBMITTED, f"ok {i}")

        async def on_result(i, r):
            seen.append((i, r.state))

        worker = ApplyWorker(run_job, on_result)
        task = worker.start()
        for i in (1, 2, 3):
            worker.enqueue(i)
        await asyncio.wait_for(self.until(lambda: len(seen) == 2), 2)
        await self.stop(task)
        self.assertEqual(seen, [(1, SUBMITTED), (3, SUBMITTED)])

    async def test_on_result_error_does_not_stop_loop(self):
        seen = []

        async def on_result(i, r):
            if i == 1:
                raise RuntimeError("discord down")
            seen.append(i)

        worker = ApplyWorker(lambda i: ApplyResult(SUBMITTED, ""), on_result)
        task = worker.start()
        worker.enqueue(1)
        worker.enqueue(2)
        await asyncio.wait_for(self.until(lambda: seen == [2]), 2)
        await self.stop(task)

    async def test_queue_length_counts_waiting_ids(self):
        async def on_result(i, r):
            pass

        worker = ApplyWorker(lambda i: ApplyResult(SUBMITTED, ""), on_result)
        worker.enqueue(1)
        worker.enqueue(2)
        self.assertEqual(worker.queue_length, 2)


if __name__ == "__main__":
    unittest.main()
