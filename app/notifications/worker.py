import asyncio
import logging

from app.notifications.dispatcher import NotificationDispatcher

logger = logging.getLogger(__name__)


class NotificationWorker:

    def __init__(
        self,
        session_factory,
        poll_interval: int = 5,
        batch_size: int = 20,
    ):
        self.dispatcher = NotificationDispatcher(session_factory)
        self.poll_interval = poll_interval
        self.batch_size = batch_size
        self._running = True

    def stop(self):
        self._running = False

    async def run_forever(self):
        logger.info("Notification worker started.")

        while self._running:
            try:
                await self.dispatcher.dispatch_batch(self.batch_size)
            except Exception:
                logger.exception("Notification worker iteration failed.")

            await asyncio.sleep(self.poll_interval)

        logger.info("Notification worker stopped.")
