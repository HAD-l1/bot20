import asyncio
import logging
import sys
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

from config.settings import settings
from database.database import get_database
from bot.handlers import router, set_bot, set_worker, set_job_queue, notify_job_status
from workers.queue import JobQueue
from workers.worker import JobWorker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)]
)
logger = logging.getLogger(__name__)


async def cleanup_loop(worker_instance: JobWorker):
    while True:
        try:
            db = get_database()
            deleted = await db.cleanup_stale_jobs(settings.STALE_JOB_TIMEOUT)
            if deleted > 0:
                logger.info(f"Cleaned up {deleted} stale jobs")
        except Exception as e:
            logger.error(f"Cleanup error: {e}")
        await asyncio.sleep(settings.CLEANUP_INTERVAL)


async def main():
    if not settings.BOT_TOKEN:
        logger.error("BOT_TOKEN environment variable is not set")
        sys.exit(1)

    logger.info("Starting ManhwaTools Bot...")

    db = get_database()
    await db.initialize()
    logger.info("Database initialized")

    if settings.ADMIN_ID:
        try:
            admin_id = int(settings.ADMIN_ID)
            await db.add_approved_user(admin_id, admin_id)
            logger.info(f"Admin user {admin_id} auto-approved")
        except (ValueError, TypeError):
            logger.warning("Invalid ADMIN_ID, skipping auto-approve")

    from aiogram import Bot, Dispatcher

    bot = Bot(token=settings.BOT_TOKEN)
    dp = Dispatcher()

    dp.include_router(router)

    set_bot(bot)

    job_queue = JobQueue()
    set_job_queue(job_queue)

    worker_instance = JobWorker(queue=job_queue, on_status_change=notify_job_status, bot=bot)
    set_worker(worker_instance)

    background_tasks = [
        asyncio.create_task(worker_instance.run()),
        asyncio.create_task(cleanup_loop(worker_instance)),
    ]

    logger.info("Bot is running. Press Ctrl+C to stop.")

    try:
        await dp.start_polling(bot)
    finally:
        worker_instance.stop()
        for task in background_tasks:
            task.cancel()
        await asyncio.gather(*background_tasks, return_exceptions=True)
        await bot.session.close()
        logger.info("Bot stopped.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Bot stopped by user.")
