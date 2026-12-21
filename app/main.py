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

import boot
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
    managed = False
    def __init__(self, config, path, launcher=None):
        self.config, self.path = config, path
        self.launcher = launcher
        self.autostart = False
        self.request = None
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

    def details(self):
        catalog = self.server.catalog
        with catalog.lock:
            return len(catalog.entries), catalog.skipped, str(catalog.root), self.network.public()

    def diagnostics(self):
        return self.server.catalog.diagnostics()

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


class ServiceManager:
    """Display the service's snapshot without opening a second listener or scanner."""
    managed = True

    def __init__(self, config, launcher, path=None):
        self.config, self.launcher = config, launcher
        self.path = path
        self.request = None
        self.busy = ""
        self.results = queue.SimpleQueue()
        self.state = self.mode = None
        self.missing = False
        self.autostart = config["autostart"]
        self.serving = False
        self.data = {}
        self.last_read = None

    def start(self):
        # Opening the manager is read-only, including after a manual stop.
        self.refresh()

    def operate(self, action):
        if self.busy or self.state not in (boot.RUNNING, boot.STOPPED):
            return
        if action == "start" and (self.state != boot.STOPPED or self.mode == boot.DISABLED):
            return
        if action == "stop" and self.state != boot.RUNNING:
            return
        self.busy = action
        proposed = {**self.config, "autostart": not self.autostart}
        threading.Thread(target=self._operate, args=(action, proposed), name="service-control").start()

    def _operate(self, action, proposed):
        # Waiting for SCM or the elevation prompt must not block the message loop.
        notice = ""
        recheck = None
        try:
            if action == "startup":
                if boot.configure(self.launcher, "startup", proposed) and self.path:
                    save(self.path, proposed)
            else:
                boot.control(action == "start")
        except boot.ServiceTransitionError as exc:
            recheck = boot.RUNNING if action == "start" else boot.STOPPED
            notice = str(exc)
        except Exception as exc:
            notice = "操作已取消。" if getattr(exc, "winerror", 0) == 1223 else f"服务操作失败。\n{exc}"
        self.results.put((notice, recheck))

    def poll(self):
        notice = ""
        recheck = None
        if self.busy:
            try:
                notice, recheck = self.results.get_nowait()
                self.busy = ""
                self.last_read = None
            except queue.Empty:
                pass
        self.refresh()
        # A transition may finish between the worker's last poll and this UI tick.
        if recheck is not None and self.state == recheck:
            return ""
        return notice

    def refresh(self):
        self.missing = False
        try:
            self.state = boot.service_state()
            self.missing = self.state is None
            self.mode = boot.start_type() if self.state is not None else None
            self.autostart = self.mode == boot.AUTO
            if not self.missing:
                self.config["autostart"] = self.autostart
        except OSError as exc:
            self.state = self.mode = None
            self.serving = False
            self.last_read = None
            self.data = {"error": f"无法查询服务。{exc}"}
            return
        if self.state != boot.RUNNING:
            self.serving = False
            self.last_read = None
            messages = {
                None: "后台服务未安装。可点击“安装后台服务”。",
                boot.STOPPED: "当前未共享，点击“启动后台服务”即可恢复。",
                boot.START_PENDING: "正在启动后台服务…",
                boot.STOP_PENDING: "正在停止后台服务…",
            }
            detail = messages.get(self.state, "请在 Windows 服务管理器中检查服务。")
            if self.mode == boot.DISABLED:
                detail = "服务已被禁用，请在 Windows 服务管理器中恢复或勾选开机启动。"
            self.data = {"error": detail}
            return
        path = boot.home() / "state/status.json"
        try:
            stamp = path.stat().st_mtime_ns
            if self.last_read != stamp:
                self.data = json.loads(path.read_text(encoding="utf8"))
                self.last_read = stamp
        except (OSError, ValueError):
            self.data = {"error": "正在读取服务状态…"}
            self.last_read = None
        self.serving = bool(self.data.get("serving"))

    def details(self):
        network = dict(self.data.get("network", {"urls": [], "message": "正在检测网络…"}))
        if self.data.get("error"):
            network["message"] = self.data["error"]
        return (self.data.get("visible_images", 0), self.data.get("skipped", 0),
                self.config["screenshot_folder"], network)

    def diagnostics(self):
        return {"folder": self.config["screenshot_folder"], "visible_images": 0,
                "skipped": 0, "error": "", "files": [], **self.data}

    def probe(self, mode):
        self.last_read = None
        self.refresh()

    def close(self):
        pass  # Closing the management window leaves the service running.


def configure_service(exe, action, config, path):
    record = boot.installed()
    previous = record["config"]["screenshot_folder"] if record else None
    folder = config["screenshot_folder"]
    grant = action != "remove" and (not previous or Path(previous) != Path(folder))
    changed = False
    if grant:
        boot.folder_access(folder, True)
    try:
        changed = boot.configure(exe, action, config)
    finally:
        if grant and not changed:
            boot.folder_access(folder, False)
    if not changed:
        return False
    if previous and (action == "remove" or grant):
        try:
            boot.folder_access(previous, False)
        except (OSError, ValueError) as exc:
            windows.message(f"服务已更新，旧目录的服务权限未能清理。\n{exc}")
    save(path, config)
    return True


def run_desktop(config, path, launcher):
    import desktop
    while True:
        record = boot.installed() if launcher else None
        if record:
            config = record["config"]
            app = ServiceManager(config, launcher, path)
        else:
            app = GalleryApp(config, path, launcher)
        try:
            desktop.run(app)
        finally:
            app.close()
        if not app.request:
            return 0
        action, proposed = app.request
        config = app.config
        if action == "reload":
            continue
        try:
            if configure_service(launcher, action, proposed, path):
                if action == "remove":
                    return 0
                config = proposed
        except (OSError, ValueError) as exc:
            windows.message(f"未能完成服务设置。\n{exc}")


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
    launcher = os.environ.pop("SNIPGALLERY_EXE", None)
    record = boot.installed() if launcher else None
    if record and not args.choose_folder:
        windows.clear_legacy_login()
        return run_desktop(record["config"], args.config, launcher)
    try:
        config = record["config"].copy() if record else load(args.config)
    except (OSError, ValueError) as exc:
        if args.config.exists():
            backup = args.config.with_name("config.invalid-" + time.strftime("%Y%m%d-%H%M%S") + ".json")
            shutil.copyfile(args.config, backup)
            windows.message(f"配置无法读取：{exc}\n原配置已备份到 {backup}")
        config = dict(DEFAULTS)
    if not ensure_folder(config, desktop.pick_folder, windows.message, force=args.choose_folder):
        return 0
    if launcher:
        windows.clear_legacy_login()
    if record:
        if desktop.confirm_service(None, "change", config):
            configure_service(launcher, "change", config, args.config)
        return 0
    save(args.config, config)
    if args.choose_folder:
        windows.message("图片目录已保存，下次启动图库时生效。")
        return 0
    return run_desktop(config, args.config, launcher)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        if "--self-test" in sys.argv or "--diagnose" in sys.argv:
            raise
        windows.message(f"图库无法启动：{exc}")
        raise SystemExit(1)
