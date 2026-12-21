"""SCM entry point, run only from the installed, administrator-owned runtime."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
import threading
import time
from pathlib import Path

import boot
from config import validate, accessible_folder
from main import GalleryApp


def publish(folder, data):
    temp = folder / "pending.json"
    temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    # Windows may briefly deny replacement while the GUI is reading this file.
    for attempt in range(10):
        try:
            os.replace(temp, folder / "status.json")
            return
        except PermissionError:
            if attempt == 9:
                raise
            time.sleep(0.05)


def serve(config, state_dir, stop, ready):
    # The disk may come online later than the service. Never select a fallback
    # folder or open a picker on the non-interactive desktop.
    notified = False
    while not stop.is_set():
        try:
            folder = Path(config["screenshot_folder"])
            if accessible_folder(folder) != folder:
                raise OSError("目录被替换为链接。")
        except OSError as exc:
            publish(state_dir, {"error": f"正在等待图片目录可用。{exc}"})
            if not notified:
                ready()
                notified = True
            stop.wait(5)
            continue
        app = GalleryApp(config, None)
        try:
            app.start()
            previous = None
            while not stop.is_set():
                app.poll()
                catalog = app.server.catalog
                stamp = catalog.version, app.network.public()
                if stamp != previous:
                    report = catalog.diagnostics()
                    report["files"] = report["files"][:12]
                    report["network"] = stamp[1]
                    report["serving"] = True
                    publish(state_dir, report)
                    previous = stamp
                if not notified:
                    ready()
                    notified = True
                stop.wait(0.5)
            return
        finally:
            app.close()


def dispatch():
    api = c.WinDLL("advapi32", use_last_error=True)
    main_type = c.WINFUNCTYPE(None, w.DWORD, c.POINTER(w.LPWSTR))
    handler_type = c.WINFUNCTYPE(None, w.DWORD)

    class ServiceEntry(c.Structure):
        _fields_ = [("name", w.LPWSTR), ("main", main_type)]

    api.RegisterServiceCtrlHandlerW.argtypes = [w.LPCWSTR, handler_type]
    api.RegisterServiceCtrlHandlerW.restype = w.HANDLE
    api.SetServiceStatus.argtypes = [w.HANDLE, c.c_void_p]
    api.StartServiceCtrlDispatcherW.argtypes = [c.POINTER(ServiceEntry)]
    stop = threading.Event()
    handle = None

    def report(state, error=0):
        pending = state in (boot.START_PENDING, boot.STOP_PENDING)
        accepts = 1 | 4 if state == boot.RUNNING else 0  # STOP and SHUTDOWN
        status = (w.DWORD * 7)(0x10, state, accepts, error, 0, int(pending), 20000 if pending else 0)
        if not api.SetServiceStatus(handle, status):
            raise c.WinError(c.get_last_error())

    @handler_type
    def control(code):
        if code in (1, 5) and not stop.is_set():
            report(boot.STOP_PENDING)
            stop.set()

    @main_type
    def start(argc, argv):
        nonlocal handle
        handle = api.RegisterServiceCtrlHandlerW(boot.NAME, control)
        if not handle:
            return
        report(boot.START_PENDING)
        error = 0
        try:
            base = boot.home()
            record = json.loads((base / "service.json").read_text(encoding="utf8"))
            serve(validate(record["config"]), base / "state", stop, lambda: report(boot.RUNNING))
        except Exception as exc:
            error = 1064
            try:
                publish(boot.home() / "state", {"error": str(exc)})
            except OSError:
                pass
        finally:
            report(boot.STOPPED, error)

    table = (ServiceEntry * 2)(ServiceEntry(boot.NAME, start), ServiceEntry())
    if not api.StartServiceCtrlDispatcherW(table):
        raise c.WinError(c.get_last_error())


if __name__ == "__main__":
    dispatch()
