"""Manual photo uploads; existing image files are never overwritten."""
from contextlib import nullcontext
import os
import tempfile
import time
import uuid
from pathlib import Path

from images import Catalog, ImageProblem, inspect_image


class UploadError(Exception):
    def __init__(self, status, message):
        self.status, self.message = status, message
        super().__init__(message)


class UploadStore:
    def __init__(self, folder, limit=32 * 1024 * 1024, *, catalog=None):
        folder = Path(folder).absolute()
        if catalog is None:
            folder.mkdir(parents=True, exist_ok=True)
        self.root = folder.resolve(strict=True)
        self.limit = limit
        if catalog is not None and catalog.root != self.root:
            raise ValueError("upload and gallery directories must match")
        self.catalog = catalog if catalog is not None else Catalog(self.root, limit=limit)
        self.owns_catalog = catalog is None

    def receive(self, stream, length, connection, *, publish_guard=None):
        """Keep incomplete files invisible; publish only fully validated bytes."""
        if not 0 < length <= self.limit:
            raise UploadError(413, f"单张照片需大于 0 字节且不超过 {self.limit // (1024 * 1024)} MiB。")
        if self.root.resolve(strict=True) != self.root:
            raise OSError("upload directory was replaced")
        fd, temporary = tempfile.mkstemp(prefix="incoming-", suffix=".part", dir=self.root)
        try:
            with os.fdopen(fd, "w+b") as f:
                remaining, deadline = length, time.monotonic() + 120
                while remaining:
                    seconds = deadline - time.monotonic()
                    if seconds <= 0:
                        raise UploadError(408, "上传超时，请保持网页在前台，检查图库后再重试。")
                    connection.settimeout(min(30, seconds))
                    block = stream.read(min(65536, remaining))
                    if not block:
                        raise UploadError(400, "照片没有传输完整，请重新选择上传。")
                    f.write(block)
                    remaining -= len(block)
                f.flush()
                f.seek(0)
                data = f.read(self.limit + 1)
                if data.startswith(b"\x89PNG\r\n\x1a\n"):
                    extension = ".png"
                elif data.startswith(b"\xff\xd8"):
                    extension = ".jpg"
                elif data[:4] == b"RIFF" and data[8:12] == b"WEBP":
                    extension = ".webp"
                else:
                    raise UploadError(415, "请选择 JPG、PNG 或 WEBP 图片。HEIC/HEIF 请从“照片图库”选择，或先导出为 JPG。")
                try:
                    inspect_image(data, extension)
                except ImageProblem as exc:
                    raise UploadError(422, str(exc)) from exc
                except ValueError as exc:
                    kind = {".jpg": "JPEG", ".png": "PNG", ".webp": "WebP"}[extension]
                    raise UploadError(422, f"{kind} 文件结构校验失败，请重新导出图片后再试。") from exc
                os.fsync(f.fileno())
            # The server keeps a folder change and the final publication atomic.
            # An upload started before a folder switch must be retried, not
            # silently saved into the old directory after the UI has switched.
            with publish_guard() if publish_guard else nullcontext():
                self.publish(temporary, extension)
            return {"ok": True, "bytes": length}
        finally:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass

    def publish(self, temporary, extension):
        for _ in range(8):
            target = self.root / ("photo-" + uuid.uuid4().hex + extension)
            try:
                if os.name == "nt":
                    # Windows rename fails if the destination already exists.
                    os.rename(temporary, target)
                else:
                    # POSIX rename replaces files, so use an exclusive link.
                    os.link(temporary, target)
                    os.unlink(temporary)
                return
            except FileExistsError:
                continue
        raise FileExistsError("could not allocate a unique photo filename")

    def start(self):
        if self.owns_catalog:
            self.catalog.start()

    def close(self):
        if self.owns_catalog:
            self.catalog.close()
