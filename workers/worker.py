import asyncio
import gc
import logging
import time
from pathlib import Path
from typing import Callable, Optional

from aiogram.types import FSInputFile

from config.settings import settings
from database.database import get_database
from services.manga_downloader import MangaDownloader, DownloadError, ChapterNotFoundError
from services.temple_downloader import TempleDownloader, TempleDownloadError, TempleChapterNotFoundError
from services.webtoon_downloader import WebtoonDownloader, WebtoonDownloadError, WebtoonChapterNotFoundError
from services.nyxscans_downloader import NyxScansDownloader, NyxScansDownloadError, NyxScansChapterNotFoundError
from services.rokari_downloader import RokariDownloader, RokariDownloadError, RokariChapterNotFoundError
from services.bbato_downloader import BbatoDownloader, BbatoDownloadError, BbatoChapterNotFoundError
from services.luacomic_downloader import LuaComicDownloader, LuaComicDownloadError, LuaComicChapterNotFoundError
from services.ezmanga_downloader import EZMangaDownloader, EZMangaDownloadError, EZMangaChapterNotFoundError
from services.mangadex_downloader import MangaDexDownloader, MangaDexDownloadError, MangaDexChapterNotFoundError
from services.divascans_downloader import DivaScansDownloader, DivaScansDownloadError, DivaScansChapterNotFoundError
from services.erisscans_downloader import ErisScansDownloader, ErisScansDownloadError, ErisScansChapterNotFoundError
from services.mangafire_downloader import MangaFireDownloader, MangaFireDownloadError, MangaFireChapterNotFoundError
from services.mangalib_downloader import MangaLibDownloader, MangaLibDownloadError, MangaLibChapterNotFoundError
from services.heavenmanga_downloader import HeavenMangaDownloader, HeavenMangaDownloadError, HeavenMangaChapterNotFoundError
from services.remanga_downloader import ReMangaDownloader, ReMangaDownloadError, ReMangaChapterNotFoundError
from services.azorafly_downloader import AzoraFlyDownloader, AzoraFlyDownloadError, AzoraFlyChapterNotFoundError
from services.manhuaplus_downloader import ManhuaPlusDownloader, ManhuaPlusDownloadError, ManhuaPlusChapterNotFoundError
from services.coffeemanga_downloader import CoffeeMangaDownloader, CoffeeMangaDownloadError, CoffeeMangaChapterNotFoundError
from services.violetscans_downloader import VioletScansDownloader, VioletScansDownloadError, VioletScansChapterNotFoundError
from services.rinkocomics_downloader import RinkoComicsDownloader, RinkoComicsDownloadError, RinkoComicsChapterNotFoundError
from services.valirscans_downloader import ValirScansDownloader, ValirScansDownloadError, ValirScansChapterNotFoundError
from services.kaliscan_downloader import KaliscanDownloader, KaliscanDownloadError, KaliscanChapterNotFoundError
from services.mangaball_downloader import MangaBallDownloader, MangaBallDownloadError, MangaBallChapterNotFoundError
from services.image_processor import ImageProcessor
from services.zip_manager import ZipManager
from workers.queue import JobQueue, Job, JobStatus
from bot.translations import get_text

logger = logging.getLogger(__name__)


class JobWorker:
    def __init__(
        self,
        queue: JobQueue,
        on_status_change: Optional[Callable] = None,
        bot=None
    ):
        self.queue = queue
        self.downloader = MangaDownloader()
        self.temple_downloader = TempleDownloader()
        self.webtoon_downloader = WebtoonDownloader()
        self.nyxscans_downloader = NyxScansDownloader()
        self.rokari_downloader = RokariDownloader()
        self.bbato_downloader = BbatoDownloader()
        self.luacomic_downloader = LuaComicDownloader()
        self.ezmanga_downloader = EZMangaDownloader()
        self.mangadex_downloader = MangaDexDownloader()
        self.divascans_downloader = DivaScansDownloader()
        self.erisscans_downloader = ErisScansDownloader()
        self.mangafire_downloader = MangaFireDownloader()
        self.mangalib_downloader = MangaLibDownloader()
        self.heavenmanga_downloader = HeavenMangaDownloader()
        self.remanga_downloader = ReMangaDownloader()
        self.azorafly_downloader = AzoraFlyDownloader()
        self.manhuaplus_downloader = ManhuaPlusDownloader()
        self.coffeemanga_downloader = CoffeeMangaDownloader()
        self.violetscans_downloader = VioletScansDownloader()
        self.rinkocomics_downloader = RinkoComicsDownloader()
        self.valirscans_downloader = ValirScansDownloader()
        self.kaliscan_downloader = KaliscanDownloader()
        self.mangaball_downloader = MangaBallDownloader()
        self.processor = ImageProcessor()
        self.zip_manager = ZipManager()
        self.db = get_database()
        self.on_status_change = on_status_change
        self.bot = bot
        self._running = False

    async def notify_status(self, job: Job, message: str):
        if self.on_status_change:
            try:
                await self.on_status_change(job, message)
            except Exception as e:
                logger.error(f"[WORKER] Failed to notify status for {job.job_id}: {e}")

    async def _get_user_lang(self, user_id: int) -> str:
        lang = await self.db.get_user_language(user_id)
        return lang if lang else "en"

    def _get_downloader(self, url: str):
        if "nyxscans.com" in url:
            return self.nyxscans_downloader
        elif "templetoons.com" in url:
            return self.temple_downloader
        elif "webtoons.com" in url:
            return self.webtoon_downloader
        elif "rokaricomics.com" in url:
            return self.rokari_downloader
        elif "bbato.com" in url:
            return self.bbato_downloader
        elif "luacomic.org" in url:
            return self.luacomic_downloader
        elif "ezmanga.org" in url:
            return self.ezmanga_downloader
        elif "mangadex.org" in url:
            return self.mangadex_downloader
        elif "divascans.org" in url:
            return self.divascans_downloader
        elif "erisscans.com" in url:
            return self.erisscans_downloader
        elif "mangafire.to" in url:
            return self.mangafire_downloader
        elif "mangalib.me" in url:
            return self.mangalib_downloader
        elif "heavenmanga.com" in url:
            return self.heavenmanga_downloader
        elif "remanga.org" in url:
            return self.remanga_downloader
        elif "azorafly.com" in url:
            return self.azorafly_downloader
        elif "manhuaplus.com" in url:
            return self.manhuaplus_downloader
        elif "coffeemanga.net" in url:
            return self.coffeemanga_downloader
        elif "violetscans.org" in url:
            return self.violetscans_downloader
        elif "rinkocomics.com" in url:
            return self.rinkocomics_downloader
        elif "valirscans.org" in url:
            return self.valirscans_downloader
        elif "kaliscan.com" in url:
            return self.kaliscan_downloader
        elif "mangaball.net" in url:
            return self.mangaball_downloader
        else:
            return self.downloader

    def _cleanup_chapter_files(self, chapter_path: Path, processed_dir: Optional[Path], zip_path: Path):
        self.zip_manager.cleanup_directory(chapter_path)
        if processed_dir and processed_dir.exists():
            self.zip_manager.cleanup_directory(processed_dir)
        if zip_path.exists():
            zip_path.unlink(missing_ok=True)

    async def process_job(self, job: Job):
        start_time = time.time()
        job_dir = settings.STORAGE_DIR / str(job.user_id) / job.job_id
        lang = await self._get_user_lang(job.user_id)

        logger.info(
            f"[WORKER] Starting job: {job.job_id} | "
            f"User: {job.user_id} | Chapters: {job.start_chapter}-{job.end_chapter} | "
            f"Mode: {job.image_mode}"
        )

        try:
            logger.info(f"[WORKER] Status -> DOWNLOADING: {job.job_id}")
            await self.db.update_job_status(job.job_id, JobStatus.DOWNLOADING.value)
            self.queue.update_job_status(job.job_id, JobStatus.DOWNLOADING)
            await self.notify_status(job, get_text("downloading", lang).format(start=job.start_chapter, end=job.end_chapter))

            async def download_progress(msg: str):
                if job.is_cancelled:
                    raise DownloadError("Job cancelled")
                await self.notify_status(job, get_text("downloading_progress", lang).format(msg=msg))

            logger.info(f"[DOWNLOADER] Starting chapter download: {job.manga_url}")
            downloader = self._get_downloader(job.manga_url)

            download_result = await downloader.download_chapters(
                job.manga_url,
                job.start_chapter,
                job.end_chapter,
                str(job_dir / "downloads"),
                progress_callback=lambda msg: asyncio.ensure_future(download_progress(msg))
            )

            if job.is_cancelled:
                raise DownloadError("Job cancelled")

            if not download_result["chapter_paths"]:
                raise DownloadError("No chapters could be downloaded")

            title = download_result["title"]
            total_chapters = len(download_result["chapter_paths"])
            logger.info(f"[DOWNLOADER] Download completed: {total_chapters} chapters")

            skipped_locked = download_result.get("skipped_locked", [])
            if skipped_locked:
                skipped_msg = get_text("skipped_locked", lang).format(count=len(skipped_locked))
                await self.notify_status(job, skipped_msg)

            sent_count = 0
            for chapter_idx, chapter_path in enumerate(download_result["chapter_paths"]):
                if job.is_cancelled:
                    raise DownloadError("Job cancelled")

                chapter_num = chapter_path.name
                logger.info(f"[WORKER] Processing chapter {chapter_num} ({chapter_idx+1}/{total_chapters})")

                await self.db.update_job_status(job.job_id, JobStatus.PROCESSING.value)
                self.queue.update_job_status(job.job_id, JobStatus.PROCESSING)
                await self.notify_status(job, get_text("processing", lang).format(num=chapter_num, current=chapter_idx+1, total=total_chapters))

                chapter_name = f"chapter_{chapter_num}"
                zip_name = f"chapter_{chapter_num}.zip"
                zip_path = job_dir / zip_name
                processed_dir = None

                if job.image_mode == "original":
                    original_files = self.processor.get_sorted_images(chapter_path)
                    if not original_files:
                        logger.warning(f"[WORKER] No images found for chapter {chapter_num}, skipping")
                        continue

                    await self.db.update_job_status(job.job_id, JobStatus.COMPRESSING.value)
                    self.queue.update_job_status(job.job_id, JobStatus.COMPRESSING)
                    await self.notify_status(job, get_text("compressing", lang).format(num=chapter_num))

                    logger.info(f"[ZIP] Creating archive (original): {zip_name}")
                    self.zip_manager.create_zip(original_files, zip_path)
                else:
                    processed_dir = job_dir / "processed"
                    output_files = self.processor.process_chapter(
                        chapter_path, processed_dir, chapter_name
                    )

                    if not output_files:
                        logger.warning(f"[PROCESSOR] No output for chapter {chapter_num}, skipping")
                        continue

                    logger.info(f"[PROCESSOR] Chapter {chapter_num} -> {len(output_files)} output files")

                    await self.db.update_job_status(job.job_id, JobStatus.COMPRESSING.value)
                    self.queue.update_job_status(job.job_id, JobStatus.COMPRESSING)
                    await self.notify_status(job, get_text("compressing", lang).format(num=chapter_num))

                    logger.info(f"[ZIP] Creating archive (merged): {zip_name}")
                    self.zip_manager.create_zip(output_files, zip_path)

                zip_size_mb = self.zip_manager.get_file_size_mb(zip_path)
                logger.info(f"[ZIP] Archive created: {zip_name} ({zip_size_mb:.1f} MB)")

                await self.db.update_job_status(job.job_id, JobStatus.UPLOADING.value)
                self.queue.update_job_status(job.job_id, JobStatus.UPLOADING)
                await self.notify_status(job, get_text("sending", lang).format(num=chapter_num, current=chapter_idx+1, total=total_chapters))

                logger.info(f"[TELEGRAM] Sending {zip_path.name} to user: {job.user_id}")

                if zip_size_mb > self.zip_manager.max_file_size / (1024 * 1024):
                    parts = self.zip_manager.split_zip(zip_path)
                    for part_idx, part_path in enumerate(parts, 1):
                        document = FSInputFile(part_path)
                        await self.bot.send_document(
                            chat_id=job.user_id,
                            document=document,
                            caption=get_text("chapter_sent_part", lang).format(
                                num=chapter_num, part=part_idx, total=len(parts)
                            )
                        )
                    logger.info(f"[ZIP] Sent {zip_path.name} as {len(parts)} parts")
                else:
                    document = FSInputFile(zip_path)
                    await self.bot.send_document(
                        chat_id=job.user_id,
                        document=document,
                        caption=get_text("chapter_sent", lang).format(num=chapter_num)
                    )
                    logger.info(f"[ZIP] Sent {zip_path.name} ({zip_size_mb:.1f} MB)")

                sent_count += 1

                self._cleanup_chapter_files(chapter_path, processed_dir, zip_path)
                gc.collect()
                logger.debug(f"[WORKER] Cleaned up chapter {chapter_num} files, memory freed")

            if sent_count == 0:
                raise DownloadError("No chapters could be processed")

            elapsed = time.time() - start_time
            logger.info(f"[WORKER] Status -> COMPLETED: {job.job_id}")
            await self.db.update_job_status(job.job_id, JobStatus.COMPLETED.value)
            await self.db.update_job_manga_title(job.job_id, title)
            self.queue.update_job_status(job.job_id, JobStatus.COMPLETED)
            await self.notify_status(
                job,
                get_text("completed", lang).format(
                    elapsed=f"{elapsed:.1f}",
                    title=title,
                    start=job.start_chapter,
                    end=job.end_chapter,
                    total=sent_count
                )
            )

            logger.info(f"[WORKER] Job completed: {job.job_id} in {elapsed:.1f}s")
            return {"job": job}

        except (DownloadError, ChapterNotFoundError, TempleDownloadError, TempleChapterNotFoundError,
                WebtoonDownloadError, WebtoonChapterNotFoundError,
                NyxScansDownloadError, NyxScansChapterNotFoundError,
                RokariDownloadError, RokariChapterNotFoundError,
                BbatoDownloadError, BbatoChapterNotFoundError,
                LuaComicDownloadError, LuaComicChapterNotFoundError,
                EZMangaDownloadError, EZMangaChapterNotFoundError,
                MangaDexDownloadError, MangaDexChapterNotFoundError,
                DivaScansDownloadError, DivaScansChapterNotFoundError,
                ErisScansDownloadError, ErisScansChapterNotFoundError,
                MangaFireDownloadError, MangaFireChapterNotFoundError,
                MangaLibDownloadError, MangaLibChapterNotFoundError,
                HeavenMangaDownloadError, HeavenMangaChapterNotFoundError,
                ReMangaDownloadError, ReMangaChapterNotFoundError,
                AzoraFlyDownloadError, AzoraFlyChapterNotFoundError,
                ManhuaPlusDownloadError, ManhuaPlusChapterNotFoundError,
                CoffeeMangaDownloadError, CoffeeMangaChapterNotFoundError,
                VioletScansDownloadError, VioletScansChapterNotFoundError,
                RinkoComicsDownloadError, RinkoComicsChapterNotFoundError,
                ValirScansDownloadError, ValirScansChapterNotFoundError,
                KaliscanDownloadError, KaliscanChapterNotFoundError,
                MangaBallDownloadError, MangaBallChapterNotFoundError) as e:
            logger.error(f"[WORKER] Job {job.job_id} failed: {e}")
            await self.db.update_job_status(job.job_id, JobStatus.FAILED.value, error_message=str(e))
            self.queue.update_job_status(job.job_id, JobStatus.FAILED, error=str(e))
            await self.notify_status(job, get_text("download_failed", lang).format(error=e))
            return None

        except Exception as e:
            logger.exception(f"[WORKER] Job {job.job_id} unexpected error: {e}")
            await self.db.update_job_status(job.job_id, JobStatus.FAILED.value, error_message=str(e))
            self.queue.update_job_status(job.job_id, JobStatus.FAILED, error=str(e))
            await self.notify_status(job, get_text("unexpected_error", lang).format(error=e))
            return None

        finally:
            self.zip_manager.cleanup_directory(job_dir)

    async def run(self):
        self._running = True
        logger.info("[WORKER] Worker started, waiting for jobs...")
        while self._running:
            try:
                logger.debug("[WORKER] Waiting for next job...")
                job = await self.queue.get_next_job()
                if job is None:
                    continue
                if job.is_cancelled:
                    logger.info(f"[WORKER] Skipping cancelled job: {job.job_id}")
                    self.queue.task_done()
                    continue
                logger.info(f"[WORKER] Job received: {job.job_id}")
                try:
                    await self.process_job(job)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    logger.exception(f"[WORKER] Unhandled exception processing job: {job.job_id}")
                    await self.db.update_job_status(
                        job.job_id, JobStatus.FAILED.value,
                        error_message="Internal worker error"
                    )
                    self.queue.update_job_status(
                        job.job_id, JobStatus.FAILED,
                        error="Internal worker error"
                    )
                finally:
                    self.queue.task_done()
            except asyncio.CancelledError:
                logger.info("[WORKER] Worker task cancelled")
                raise
            except Exception:
                logger.exception("[WORKER] Unexpected error in worker loop")
                await asyncio.sleep(1)

    def stop(self):
        self._running = False
