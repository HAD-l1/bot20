import logging
import shutil
import zipfile
from pathlib import Path

from config.settings import settings

logger = logging.getLogger(__name__)


class ZipManager:
    def __init__(self):
        self.max_file_size = settings.TELEGRAM_MAX_FILE_SIZE

    def create_zip(self, files: list[Path], output_path: Path) -> Path:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for file_path in files:
                if file_path.exists():
                    zf.write(file_path, arcname=file_path.name)
        logger.info(f"Created ZIP: {output_path} ({output_path.stat().st_size} bytes)")
        return output_path

    def check_file_size(self, file_path: Path) -> bool:
        if not file_path.exists():
            return False
        return file_path.stat().st_size <= self.max_file_size

    def get_file_size_mb(self, file_path: Path) -> float:
        if not file_path.exists():
            return 0.0
        return file_path.stat().st_size / (1024 * 1024)

    def cleanup_directory(self, directory: Path):
        if directory.exists():
            try:
                shutil.rmtree(directory)
                logger.debug(f"Cleaned up: {directory}")
            except Exception as e:
                logger.warning(f"Failed to cleanup {directory}: {e}")

    def cleanup_job_files(self, user_id: int, job_id: str):
        job_dir = settings.STORAGE_DIR / str(user_id) / job_id
        self.cleanup_directory(job_dir)

    def split_zip(self, zip_path: Path) -> list[Path]:
        size_mb = self.get_file_size_mb(zip_path)
        if size_mb <= self.max_file_size / (1024 * 1024):
            return [zip_path]

        logger.info(f"[ZIP] Splitting {zip_path.name} ({size_mb:.1f} MB)")

        with zipfile.ZipFile(zip_path, "r") as zf:
            members = [(info, info.file_size) for info in zf.infolist()]

        members.sort(key=lambda x: x[1], reverse=True)
        total_size = sum(s for _, s in members)
        half_size = total_size / 2

        part1_members = []
        part2_members = []
        part1_size = 0

        for info, size in members:
            if part1_size < half_size:
                part1_members.append(info)
                part1_size += size
            else:
                part2_members.append(info)

        stem = zip_path.stem
        parent = zip_path.parent

        parts = []
        for part_idx, member_list in enumerate([part1_members, part2_members], 1):
            if not member_list:
                continue
            part_path = parent / f"{stem}_Part{part_idx}.zip"
            with zipfile.ZipFile(part_path, "w", zipfile.ZIP_DEFLATED) as zf_out:
                with zipfile.ZipFile(zip_path, "r") as zf_in:
                    for info in member_list:
                        data = zf_in.read(info.filename)
                        zf_out.writestr(info, data)
            parts.append(part_path)
            logger.info(f"[ZIP] Created {part_path.name} ({self.get_file_size_mb(part_path):.1f} MB)")

        return parts
