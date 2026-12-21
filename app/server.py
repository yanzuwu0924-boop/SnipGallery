import json
import re
import socket
import threading
import time
import uuid
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from uploads import UploadError

WEB = Path(__file__).resolve().parent / "web"


class GalleryServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 16

    def __init__(self, address, catalog, network, uploads=None):
        self.catalog, self.network = catalog, network
        self.uploads = uploads
        self.target_lock = threading.RLock()
        self.upload_slots = threading.BoundedSemaphore(2)
        self.session = uuid.uuid4().hex
        self.stopping = threading.Event()
        self.slots = threading.BoundedSemaphore(32)
        self.streams = threading.BoundedSemaphore(8)
        self.image_reads = threading.BoundedSemaphore(4)
        self.assets = {
            "/": ("text/html; charset=utf-8", (WEB / "index.html").read_bytes()),
            "/app.js": ("text/javascript; charset=utf-8", (WEB / "app.js").read_bytes()),
            "/style.css": ("text/css; charset=utf-8", (WEB / "style.css").read_bytes()),
        }
        super().__init__(address, Handler, bind_and_activate=False)
        try:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.server_bind()
            self.server_activate()
        except BaseException:
            self.server_close()
            raise

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()

    def handle_error(self, request, client_address):
        # Short LAN disconnects are expected, and never log screenshot identifiers.
        pass

    def snapshot(self):
        catalog, uploads = self.current_target()
        result = catalog.snapshot()
        result["upload"] = {"enabled": uploads is not None,
                            "max_bytes": uploads.limit if uploads else 0}
        if uploads and uploads.catalog is not catalog:
            photos = uploads.catalog.snapshot()
            images = {item["id"]: item for item in result["images"] + photos["images"]}
            result["images"] = sorted(images.values(), key=lambda item: item["time"], reverse=True)
            if result["max_images"]:
                result["images"] = result["images"][:result["max_images"]]
            result["version"] += photos["version"]
            result["skipped"] += photos["skipped"]
            for reason, count in photos["skip_reasons"].items():
                result["skip_reasons"][reason] = result["skip_reasons"].get(reason, 0) + count
            if photos["error"]:
                result["error"] += " 上传照片目录暂时无法读取；电脑截图仍会继续更新。"
        return {**result, "session": self.session + str(id(catalog)),
                "network": self.network.public()}

    def read_image(self, identity):
        catalog, uploads = self.current_target()
        try:
            return catalog.read(identity)
        except FileNotFoundError:
            if uploads and uploads.catalog is not catalog:
                return uploads.catalog.read(identity)
            raise

    def current_target(self):
        with self.target_lock:
            return self.catalog, self.uploads

    def replace_target(self, catalog, uploads):
        with self.target_lock:
            old = (self.catalog, self.uploads)
            self.catalog, self.uploads = catalog, uploads
            return old

    @contextmanager
    def upload_destination(self, uploads):
        with self.target_lock:
            if self.uploads is not uploads or self.stopping.is_set():
                raise UploadError(409, "保存目录已更换或服务正在停止，本张照片尚未保存，请重试。")
            yield

    def close(self):
        self.stopping.set()
        self.shutdown()
        self.server_close()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "SnipGallery/1.0"
    sys_version = ""

    def setup(self):
        self.request.settimeout(10)
        super().setup()

    def log_message(self, *args):
        pass

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Content-Security-Policy", "default-src 'none'; img-src 'self' blob:; style-src 'self'; script-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.close_connection = True
        super().end_headers()

    def reply(self, code, data=b"", mime="text/plain; charset=utf-8", headers=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(data)

    def send_error(self, code, message=None, explain=None):
        self.reply(code, f"请求失败 ({code})".encode())

    def do_GET(self):
        try:
            if self.headers.get("Transfer-Encoding") or self.headers.get("Content-Length", "0") != "0":
                self.reply(400)
                return
            if not self.path.startswith("/") or self.path.startswith("//") or "\\" in self.path:
                self.reply(404)
                return
            parsed = urlsplit(self.path)
            path = parsed.path
            if parsed.query or parsed.fragment:
                self.reply(404)
            elif path in self.server.assets:
                mime, data = self.server.assets[path]
                self.reply(200, data, mime)
            elif path == "/api/state":
                self.reply(200, json.dumps(self.server.snapshot(), ensure_ascii=False).encode(), "application/json; charset=utf-8")
            elif path == "/events" and self.command != "HEAD":
                self.events()
            elif re.fullmatch(r"/image/[a-f0-9]{32}", path):
                self.serve_image(path[7:])
            else:
                self.reply(404)
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass

    def serve_image(self, identity):
        # Keep the memory bound for large originals, but let short bursts queue.
        if not self.server.image_reads.acquire(timeout=5):
            self.reply(503, b"Image reader busy", headers={"Retry-After": "1"})
            return
        try:
            try:
                entry, data = self.server.read_image(identity)
            except (OSError, ValueError):
                self.reply(404, "图片已删除、正在写入或无法读取。".encode())
                return
            ext = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[entry.mime]
            self.reply(200, data, entry.mime, {"Content-Disposition": f'inline; filename="screenshot.{ext}"'})
        finally:
            self.server.image_reads.release()

    def events(self):
        if not self.server.streams.acquire(blocking=False):
            self.reply(503, b"Too many live streams", headers={"Retry-After": "3"})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            self.wfile.write(b"retry: 1000\n\n")
            previous, heartbeat = None, 0
            while not self.server.stopping.is_set():
                snapshot = self.server.snapshot()
                key = (snapshot["session"], snapshot["version"], json.dumps(snapshot["network"], sort_keys=True))
                now = time.monotonic()
                if key != previous:
                    self.wfile.write(b"event: gallery\ndata: " + json.dumps(snapshot, ensure_ascii=False).encode() + b"\n\n")
                    previous, heartbeat = key, now
                elif now - heartbeat >= 2:
                    self.wfile.write(b"event: ping\ndata: {}\n\n")
                    heartbeat = now
                self.wfile.flush()
                self.server.stopping.wait(0.2)
        finally:
            self.server.streams.release()

    def do_HEAD(self):
        self.do_GET()

    def upload_reply(self, code, message):
        self.reply(code, json.dumps({"ok": False, "error": message}, ensure_ascii=False).encode(),
                   "application/json; charset=utf-8")

    def do_POST(self):
        # BaseHTTPRequestHandler normalizes a leading // before dispatching.
        if self.path != "/api/upload" or self.requestline.split()[1] != "/api/upload":
            self.reject_write()
            return
        _, uploads = self.server.current_target()
        if uploads is None:
            self.upload_reply(503, "上传目录暂不可用，请查看电脑程序窗口；截图浏览不受影响。")
            return
        # A deliberate same-page request, not a form submission. This does not
        # inspect IP/Host/Origin or depend on network discovery.
        if self.headers.get("X-SnipGallery-Upload") != "1":
            self.upload_reply(400, "请使用图库网页的“上传照片”按钮。")
            return
        lengths = self.headers.get_all("Content-Length", [])
        if self.headers.get("Transfer-Encoding") or len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0]):
            self.upload_reply(400, "上传请求长度无效，请重新选择照片。")
            return
        length = int(lengths[0])
        if not 0 < length <= uploads.limit:
            self.upload_reply(413, f"单张照片需大于 0 字节且不超过 {uploads.limit // (1024 * 1024)} MiB。")
            return
        if not self.server.upload_slots.acquire(blocking=False):
            self.upload_reply(503, "其他照片正在上传，请稍后重试。")
            return
        try:
            try:
                result = uploads.receive(self.rfile, length, self.connection,
                    publish_guard=lambda: self.server.upload_destination(uploads))
            except UploadError as exc:
                self.upload_reply(exc.status, exc.message)
                return
            except TimeoutError:
                self.upload_reply(408, "上传超时，请保持网页在前台，检查图库后再重试。")
                return
            except OSError:
                self.upload_reply(507, "照片未能保存，请检查电脑剩余空间和上传目录权限。")
                return
            self.reply(201, json.dumps(result).encode(), "application/json; charset=utf-8")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            self.server.upload_slots.release()

    def reject_write(self):
        self.reply(405, "此地址仅允许读取；上传请使用网页按钮。".encode(), headers={"Allow": "GET, HEAD"})

    do_PUT = do_DELETE = do_PATCH = do_OPTIONS = do_TRACE = do_CONNECT = reject_write
