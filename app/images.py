"""Read-only, non-recursive stable image catalog; no third-party packages."""
import hashlib
import os
import stat
import struct
import threading
import time
import zlib
from dataclasses import dataclass
from pathlib import Path

EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp"}
MAX_SIDE = 32768
SKIP_REASONS = {
    "linked": "链接或特殊文件",
    "empty": "文件尚无内容",
    "too_large": "超过单张图片大小限制",
    "read_failed": "无法读取，请检查权限或文件占用",
    "changed": "文件状态变化，等待重新读取",
    "invalid_format": "图片格式或完整性校验未通过",
}


class ImageProblem(ValueError):
    """A validation error with a user-facing message safe to send to the browser."""


def dimensions(w, h):
    if w <= 0 or h <= 0:
        raise ImageProblem("图片的宽度或高度为零，请重新导出图片。")
    if max(w, h) > MAX_SIDE:
        raise ImageProblem(f"图片尺寸为 {w} × {h}，宽和高均不能超过 {MAX_SIDE} 像素。")
    return w, h


def inspect_png(data):
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError("not PNG")
    pos, header, ended, compressed = 8, None, False, []
    idat_done = False
    palette = False
    while pos + 12 <= len(data):
        length = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        end = pos + length + 12
        if end > len(data):
            raise ValueError("incomplete PNG chunk")
        payload = data[pos + 8:end - 4]
        crc = struct.unpack_from(">I", data, end - 4)[0]
        if zlib.crc32(kind + payload) & 0xffffffff != crc:
            raise ValueError("PNG CRC mismatch")
        if header is None and kind != b"IHDR":
            raise ValueError("missing IHDR")
        if kind == b"IHDR":
            if header is not None or length != 13:
                raise ValueError("invalid IHDR")
            header = struct.unpack(">IIBBBBB", payload)
        elif kind == b"PLTE":
            palette = 0 < length <= 768 and length % 3 == 0
        elif kind == b"IDAT":
            if idat_done:
                raise ValueError("noncontiguous IDAT")
            compressed.append(payload)
        elif kind == b"IEND":
            if length or end != len(data):
                raise ValueError("invalid IEND")
            ended = True
            break
        elif compressed:
            idat_done = True
        pos = end
    if not ended or not header or not compressed:
        raise ValueError("unfinished PNG")
    w, h, depth, color, comp, filt, interlace = header
    dimensions(w, h)
    allowed = {0: (1, 2, 4, 8, 16), 2: (8, 16), 3: (1, 2, 4, 8), 4: (8, 16), 6: (8, 16)}
    if depth not in allowed.get(color, ()) or comp or filt or interlace not in (0, 1):
        raise ImageProblem("暂不支持此 PNG 编码，请重新导出为标准 PNG 或 JPG。")
    if color == 3 and not palette:
        raise ValueError("missing PNG palette")
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color]
    passes = [(0, 0, 1, 1)] if interlace == 0 else [
        (0, 0, 8, 8), (4, 0, 8, 8), (0, 4, 4, 8), (2, 0, 4, 4),
        (0, 2, 2, 4), (1, 0, 2, 2), (0, 1, 1, 2)]
    expected = 0
    for x, y, dx, dy in passes:
        pw, ph = max(0, (w - x + dx - 1) // dx), max(0, (h - y + dy - 1) // dy)
        if pw and ph:
            expected += ph * (1 + (pw * channels * depth + 7) // 8)
    # Bound decompression memory and reject truncated streams/decompression bombs.
    decoder, count = zlib.decompressobj(), 0
    for payload in compressed:
        # Limit both the output buffer and zlib's copies of unconsumed input.
        for offset in range(0, len(payload), 65536):
            part = payload[offset:offset + 65536]
            while part:
                chunk = decoder.decompress(part, min(1024 * 1024, expected - count + 1))
                count += len(chunk)
                if count > expected:
                    raise ValueError("oversized PNG stream")
                part = decoder.unconsumed_tail
    if not decoder.eof or decoder.unused_data or count != expected:
        raise ValueError("incomplete PNG pixel stream")
    return "image/png", w, h


def inspect_jpeg(data):
    # Multi-picture JPEGs can contain an additional JPEG after the main image.
    # Validate each frame, keep all original bytes and display the primary size.
    primary, pos = _jpeg_frame(data, 0)
    while pos < len(data):
        while pos < len(data) and data[pos] == 0:
            pos += 1
        if pos == len(data):
            break
        if not data.startswith(b"\xff\xd8", pos):
            raise ImageProblem("JPEG 主图后含有无法识别的附加数据，请导出为普通 JPG 后重试。")
        _, pos = _jpeg_frame(data, pos)
    return "image/jpeg", *primary


def _jpeg_frame(data, start):
    if not data.startswith(b"\xff\xd8", start):
        raise ValueError("not JPEG")
    pos, size, scans = start + 2, None, 0
    while pos < len(data):
        if data[pos] != 255:
            raise ValueError("invalid JPEG marker")
        while pos < len(data) and data[pos] == 255:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1
        if marker == 0xd9:
            if size and scans:
                return size, pos
            raise ValueError("invalid JPEG EOI")
        if marker in (0, 0xd8) or 0xd0 <= marker <= 0xd7:
            raise ValueError("unexpected JPEG marker")
        if marker == 1:
            continue
        if pos + 2 > len(data):
            break
        length = int.from_bytes(data[pos:pos + 2], "big")
        if length < 2 or pos + length > len(data):
            break
        if marker in (0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf):
            raise ImageProblem("暂不支持此 JPEG 编码，请导出为普通 JPG 后重试。")
        if marker in (0xc0, 0xc1, 0xc2):
            if length < 8:
                raise ValueError("invalid JPEG SOF")
            h, w = struct.unpack_from(">HH", data, pos + 3)
            size = dimensions(w, h)
        pos += length
        if marker == 0xda:
            scans += 1
            # Scan entropy-coded bytes, skipping stuffed bytes/restart markers.
            while pos < len(data):
                at = data.find(b"\xff", pos)
                if at < 0 or at + 1 >= len(data):
                    raise ImageProblem("JPEG 的图像数据不完整，请重新导出或选择原图。")
                nxt = at + 1
                while nxt < len(data) and data[nxt] == 255:
                    nxt += 1
                if nxt >= len(data):
                    raise ImageProblem("JPEG 的结束标记不完整，请重新导出或选择原图。")
                if data[nxt] == 0 or 0xd0 <= data[nxt] <= 0xd7:
                    pos = nxt + 1
                else:
                    pos = at
                    break
    raise ImageProblem("JPEG 文件不完整，未找到有效的结束标记，请重新选择原图。")


def inspect_webp(data):
    if len(data) < 20 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("not WEBP")
    if int.from_bytes(data[4:8], "little") + 8 != len(data):
        raise ValueError("unfinished WEBP")
    pos, size, picture = 12, None, False
    while pos + 8 <= len(data):
        kind = data[pos:pos + 4]
        n = int.from_bytes(data[pos + 4:pos + 8], "little")
        end = pos + 8 + n
        if end + (n & 1) > len(data):
            raise ValueError("unfinished WEBP chunk")
        p = data[pos + 8:end]
        if kind == b"VP8X" and n == 10:
            size = dimensions(1 + int.from_bytes(p[4:7], "little"), 1 + int.from_bytes(p[7:10], "little"))
        elif kind == b"VP8 " and n >= 10 and p[3:6] == b"\x9d\x01\x2a":
            size = size or dimensions(int.from_bytes(p[6:8], "little") & 0x3fff, int.from_bytes(p[8:10], "little") & 0x3fff)
            picture = True
        elif kind == b"VP8L" and n >= 5 and p[0] == 0x2f:
            bits = int.from_bytes(p[1:5], "little")
            size = size or dimensions((bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1)
            picture = True
        elif kind == b"ANMF" and n >= 24:
            picture = True
        pos = end + (n & 1)
    if pos != len(data) or not picture or not size:
        raise ValueError("invalid WEBP")
    return "image/webp", *size


def inspect_image(data, extension):
    try:
        if extension == ".png":
            return inspect_png(data)
        if extension in (".jpg", ".jpeg"):
            return inspect_jpeg(data)
        if extension == ".webp":
            return inspect_webp(data)
    except (struct.error, zlib.error, IndexError) as e:
        raise ValueError("invalid image structure") from e
    raise ValueError("unsupported file type")


def fingerprint(s):
    # Windows Python 3.12+ exposes birth time consistently, but stat() may
    # report creation time in st_ctime while fstat() reports metadata change
    # time (CPython #157671). Do not compare those different clocks. Keep
    # device/file identity, size, mtime and birth time checks on every read.
    identity_time = getattr(s, "st_birthtime_ns", s.st_ctime_ns)
    return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, identity_time)


def require_stamp(s, expected, stage):
    actual = fingerprint(s)
    if actual != expected:
        fields = ("device", "file_id", "size", "mtime_ns", "identity_time_ns")
        changed = ", ".join(f"{key}: {old} -> {new}" for key, old, new in
                            zip(fields, expected, actual) if old != new)
        # This detail is available only through the local I command.
        raise ValueError(f"{stage} ({changed})")


def regular(s):
    return stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and not (getattr(s, "st_file_attributes", 0) & 0x400)


def safe_read(root, path, expected, limit):
    """No file paths arrive from HTTP. Verify the opened handle, not just the name."""
    if path.parent != root or path.resolve(strict=True) != path or root.resolve(strict=True) != root:
        raise ValueError("outside selected directory")
    before = path.lstat()
    if not regular(before) or before.st_size > limit:
        raise ValueError("file is a link, special file or exceeds size limit")
    require_stamp(before, expected, "file changed before opening")
    if os.name == "nt":
        from windows import open_image
        f = open_image(path)
    else:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        f = os.fdopen(fd, "rb")
    with f:
        current = os.fstat(f.fileno())
        if not regular(current):
            raise ValueError("opened file is a link or special file")
        require_stamp(current, expected, "file replaced while opening")
        data = f.read(limit + 1)
        after = os.fstat(f.fileno())
        if len(data) > limit or not regular(after):
            raise ValueError("file exceeded limit or became a link while reading")
        require_stamp(after, expected, "file changed while reading")
        if path.resolve(strict=True) != path:
            raise ValueError("path replaced while reading")
        final = path.lstat()
        if not regular(final):
            raise ValueError("path became a link while reading")
        require_stamp(final, expected, "path replaced while reading")
    return data


@dataclass(frozen=True)
class Entry:
    id: str
    path: Path
    stamp: tuple
    mime: str
    width: int
    height: int
    digest: str

    def public(self):
        return {"id": self.id, "url": "/image/" + self.id,
                "time": self.stamp[3] // 1_000_000, "width": self.width,
                "height": self.height, "mime": self.mime}


class Catalog:
    def __init__(self, folder, interval=0.5, settle=0.35, maximum=0, limit=32*1024*1024):
        self.root = Path(folder).resolve(strict=True)
        self.interval, self.settle, self.maximum, self.limit = interval, settle, maximum, limit
        self.lock = threading.RLock()
        self.condition = threading.Condition(self.lock)
        self.entries, self.seen, self.cache, self.invalid = {}, {}, {}, {}
        self.version, self.error, self.skipped = 0, "", 0
        self.skip_reasons, self.issues = {}, {}
        self.stop = threading.Event()

    def scan(self, now=None):
        now = time.monotonic() if now is None else now
        seen, cache, entries, invalid = {}, {}, {}, {}
        skipped, error, files = 0, "", []
        reasons, issues = {}, {}
        def reject(path, category, detail=None):
            nonlocal skipped
            skipped += 1
            label = SKIP_REASONS[category]
            reasons[label] = reasons.get(label, 0) + 1
            # File names and native error text stay in the local console only.
            issues[path.name] = {"category": label, "reason": detail or label}
        try:
            if self.root.resolve(strict=True) != self.root:
                raise OSError("所选目录已被替换为链接")
            with os.scandir(self.root) as children:
                for child in children:
                    if Path(child.name).suffix.lower() not in EXTENSIONS:
                        continue
                    path = Path(child.path)
                    try:
                        # Windows DirEntry.stat() caches st_dev/st_ino/st_nlink as
                        # zero. Use a real, non-following stat for identity/link
                        # checks; otherwise every ordinary Windows file is rejected.
                        s = path.lstat()
                        if not regular(s):
                            reject(path, "linked")
                        elif s.st_size == 0:
                            reject(path, "empty")
                        elif s.st_size > self.limit:
                            reject(path, "too_large")
                        else:
                            files.append((path, s))
                    except OSError as e:
                        reject(path, "read_failed", str(e))
        except OSError:
            error = "截图目录暂时无法访问，正在自动重试。也可在电脑窗口点击“更换目录”。"
        files.sort(key=lambda x: (x[1].st_mtime_ns, x[0].name), reverse=True)
        # Zero means the whole folder, including older images. Sorting only
        # affects display order. A finite cap remains an explicit opt-in.
        for path, s in (files if self.maximum == 0 else files[:self.maximum]):
            stamp = fingerprint(s)
            previous = self.seen.get(path)
            since = previous[1] if previous and previous[0] == stamp else now
            seen[path] = (stamp, since)
            if now - since < self.settle:
                continue
            rejected = self.invalid.get(path)
            if rejected and rejected[0] == stamp:
                invalid[path] = rejected
                reject(path, "invalid_format", rejected[1])
                continue
            old = self.cache.get(path)
            if old and old.stamp == stamp:
                entry = old
            else:
                try:
                    data = safe_read(self.root, path, stamp, self.limit)
                except OSError as e:
                    reject(path, "read_failed", str(e))
                    continue
                except ValueError as e:
                    reject(path, "changed", str(e))
                    continue
                try:
                    mime, w, h = inspect_image(data, path.suffix.lower())
                except ValueError as e:
                    invalid[path] = (stamp, str(e))
                    reject(path, "invalid_format", str(e))
                    continue
                digest = hashlib.sha256(data).hexdigest()
                identity = hashlib.sha256((path.name + repr(stamp) + digest).encode()).hexdigest()[:32]
                entry = Entry(identity, path, stamp, mime, w, h, digest)
            cache[path], entries[entry.id] = entry, entry
        self.seen, self.cache, self.invalid = seen, cache, invalid
        with self.condition:
            self.issues = issues
            if (list(entries) != list(self.entries) or error != self.error or
                    skipped != self.skipped or reasons != self.skip_reasons):
                self.entries, self.error, self.skipped = entries, error, skipped
                self.skip_reasons = reasons
                self.version += 1
                self.condition.notify_all()

    def snapshot(self):
        with self.lock:
            return {"version": self.version, "images": [e.public() for e in self.entries.values()],
                    "error": self.error, "skipped": self.skipped, "max_images": self.maximum,
                    "skip_reasons": dict(self.skip_reasons)}

    def diagnostics(self):
        """Local console diagnostics; never returned by an HTTP endpoint."""
        with self.lock:
            return {"folder": str(self.root), "visible_images": len(self.entries),
                    "skipped": self.skipped, "error": self.error,
                    "files": [{"file": name, **details} for name, details in sorted(self.issues.items())]}

    def read(self, identity):
        with self.lock:
            e = self.entries.get(identity)
        if e is None:
            raise FileNotFoundError(identity)
        data = safe_read(self.root, e.path, e.stamp, self.limit)
        if hashlib.sha256(data).hexdigest() != e.digest:
            raise ValueError("image changed")
        return e, data

    def run(self):
        while not self.stop.is_set():
            self.scan()
            self.stop.wait(self.interval)

    def start(self):
        self.thread = threading.Thread(target=self.run, daemon=True, name="image-scanner")
        self.thread.start()

    def close(self):
        self.stop.set()
        with self.condition:
            self.condition.notify_all()
        if hasattr(self, "thread"):
            self.thread.join(timeout=5)
