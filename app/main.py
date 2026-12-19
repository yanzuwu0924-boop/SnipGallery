"""SnipGallery Windows entry point. All application imports are standard library."""
import argparse
import json
import os
import queue
import shutil
import sys
import threading
import time
from pathlib import Path

import windows
from config import PORT, DEFAULTS, config_path, load, save, ensure_folder
from images import Catalog
from network import NetworkInfo, candidates
from server import GalleryServer
from uploads import UploadStore


def create_gallery(config):
    catalog = Catalog(config["screenshot_folder"], config["scan_interval"], config["settle_seconds"],
                      0 if config["show_all_images"] else config["max_images"],
                      config["max_image_mb"] * 1024 * 1024)
    return catalog, UploadStore(catalog.root, catalog.limit, catalog=catalog)


def switch_folder(server, config, proposed, path):
    """Save a valid selection before atomically switching both read and upload."""
    catalog, uploads = create_gallery(proposed)
    try:
        catalog.start()
        save(path, proposed)
    except BaseException:
        catalog.close()
        raise
    old_catalog, old_uploads = server.replace_target(catalog, uploads)
    config.update(proposed)
    if old_uploads:
        old_uploads.close()
    old_catalog.close()


class GalleryApp:
    """Apply configuration and network updates on the window thread."""
    def __init__(self, config, path, launcher=None):
        self.config, self.path = config, path
        self.launcher = launcher
        self.autostart = False
        self.network = NetworkInfo()
        self.results = queue.SimpleQueue()
        self.busy = ""
        self.next_check = 0
        self.serving = False
        catalog, uploads = create_gallery(config)
        try:
            self.server = GalleryServer(("0.0.0.0", PORT), catalog, self.network, uploads)
        except OSError as exc:
            raise OSError(f"无法监听端口 {PORT}。请检查是否已打开另一个图库窗口。\n{exc}") from exc

    def start(self):
        # Address discovery is advisory. The gallery can serve while it runs.
        self.server.catalog.start()
        threading.Thread(target=self.server.serve_forever, daemon=True, name="http-server").start()
        self.serving = True
        self.probe("startup")

    def set_autostart(self, enabled):
        custom = self.path if self.path != config_path() else None
        command = windows.login_command(self.launcher, custom) if enabled else None
        previous = windows.set_login_command(command)
        if enabled != self.config["autostart"]:
            proposed = {**self.config, "autostart": enabled}
            try:
                save(self.path, proposed)
            except (OSError, ValueError):
                windows.set_login_command(previous)
                raise
            self.config.update(proposed)
        self.autostart = enabled

    def probe(self, mode):
        if self.busy:
            return
        self.busy = mode
        threading.Thread(target=self._probe, args=(mode,), daemon=True, name="network-check").start()

    def _probe(self, mode):
        notice = ""
        try:
            result = windows.discover_network()
        except (OSError, RuntimeError, ValueError) as exc:
            result = None
            if mode == "refresh":
                notice = f"网络检测失败，将自动重试。\n{exc}"
        self.results.put((result, notice))

    def poll(self):
        """Called by the window timer. A slow PowerShell call never blocks the UI."""
        if not self.busy:
            if self.serving and time.monotonic() >= self.next_check:
                self.probe("periodic")
            return
        try:
            result, notice = self.results.get_nowait()
        except queue.Empty:
            return
        self.busy = ""
        self.next_check = time.monotonic() + 5
        if result is None:
            self.network.discovery_failed()
        else:
            self.update_addresses(result.get("adapters", []))
        return notice

    def update_addresses(self, rows):
        addresses = candidates(rows)
        if not addresses:
            detail = "暂无局域网地址，请连接 Wi-Fi 或以太网。程序会自动重试。"
        elif addresses[0].profile != "Private":
            detail = "当前网络不是专用网络，iPad 可能无法连接。"
        else:
            detail = "已连接专用网络。"
        self.network.update(addresses, detail)

    def change_folder(self, folder):
        if folder:
            proposed = {**self.config, "screenshot_folder": folder}
            switch_folder(self.server, self.config, proposed, self.path)

    def close(self):
        if self.serving:
            self.server.close()
        else:
            self.server.server_close()
        self.server.catalog.close()
        self.server.uploads.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description="SnipGallery 局域网截图图库")
    parser.add_argument("--choose-folder", action="store_true")
    parser.add_argument("--config", type=Path, default=config_path())
    parser.add_argument("--no-browser", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--diagnose", action="store_true")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if os.name != "nt":
        print("此入口用于 Windows 10/11；跨平台自动测试请运行 tests。")
        return 1
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    if args.self_test:
        import unittest
        suite = unittest.defaultTestLoader.discover(str(Path(__file__).resolve().parent.parent / "tests"), pattern="test_*.py")
        return 0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1
    if args.diagnose:
        print(json.dumps(windows.discover_network(), ensure_ascii=False, indent=2))
        return 0

    import desktop
    try:
        config = load(args.config)
    except (OSError, ValueError) as exc:
        if args.config.exists():
            backup = args.config.with_name("config.invalid-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            shutil.copyfile(args.config, backup)
            windows.message(f"配置无法读取：{exc}\n原配置已备份到 {backup}")
        config = dict(DEFAULTS)
    if not ensure_folder(config, desktop.pick_folder, windows.message, force=args.choose_folder):
        return 0
    save(args.config, config)
    if args.choose_folder:
        windows.message("图片目录已保存，下次启动图库时生效。")
        return 0
    app = GalleryApp(config, args.config, os.environ.pop("SNIPGALLERY_EXE", None))
    try:
        desktop.run(app)
    finally:
        app.close()
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        if "--self-test" in sys.argv or "--diagnose" in sys.argv:
            raise
        windows.message(f"图库无法启动：{exc}")
        raise SystemExit(1)
