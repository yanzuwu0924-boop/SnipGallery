"""Elevated setup helper. Only the launcher runs this from a fresh protected copy."""
import ctypes
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

import boot
from config import validate


def sc(*args):
    return boot.system_tool("sc.exe", *args)


def command(base):
    return subprocess.list2cmdline([str(base / "engine/runtime/python.exe"), "-I", "-B",
                                   str(base / "engine/app/service.py")])


def register(base, owner):
    sc("create", boot.NAME, "binPath=", command(base), "start=", "auto",
       "obj=", r"NT AUTHORITY\LocalService", "DisplayName=", "SnipGallery 局域网图库")
    try:
        sc("sidtype", boot.NAME, "unrestricted")
        sc("description", boot.NAME, "在 Windows 登录前提供局域网图片浏览及上传。")
        # The owner can start and stop this service, but cannot reconfigure its executable.
        dacl = next(line.strip() for line in sc("sdshow", boot.NAME).splitlines()
                    if line.strip().startswith("D:"))
        rights, sep, audit = dacl.partition("S:")
        sc("sdset", boot.NAME, rights + f"(A;;CCLCRPWPLO;;;{owner})" + sep + audit)
    except Exception:
        sc("delete", boot.NAME)
        raise


def write_record(base, record):
    temp = base / "new.json"
    temp.write_text(json.dumps(record, ensure_ascii=False), encoding="utf8")
    os.replace(temp, base / "service.json")


def start(base):
    status = base / "state/status.json"
    status.unlink(missing_ok=True)
    boot.control(True)
    info = json.loads(status.read_text(encoding="utf8"))
    if not info.get("serving"):
        raise OSError(info.get("error", "无法启动图库。"))


def install(base, record):
    # mkdir must succeed before cleanup is allowed. Never reuse an unrelated directory.
    if boot.service_state() is not None:
        raise OSError("已有同名服务，未覆盖。")
    base.mkdir()
    registered = False
    try:
        shutil.copytree(boot.ROOT, base / "engine")
        state = base / "state"
        state.mkdir()
        write_record(base, record)
        boot.permissions(base, "engine")
        boot.permissions(state, "state", record["owner"])
        register(base, record["owner"])
        registered = True
        start(base)
    except Exception:
        if registered:
            boot.control(False)
            sc("delete", boot.NAME)
        shutil.rmtree(base)
        raise


def check_installation(base, owner):
    import winreg
    if base.resolve(strict=True) != base or (base / "engine").resolve(strict=True) != base / "engine":
        raise ValueError("系统服务目录异常。")
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services" + "\\" + boot.NAME) as key:
        current = winreg.QueryValueEx(key, "ImagePath")[0]
    old = json.loads((base / "service.json").read_text(encoding="utf8"))
    if current != command(base) or old["owner"] != owner:
        raise ValueError("已有服务或管理账户不匹配，未修改。")
    return old


def update(base, record, remove):
    old = check_installation(base, record["owner"])
    active = boot.service_state() != boot.STOPPED
    boot.control(False)
    if remove:
        try:
            sc("delete", boot.NAME)
        except Exception:
            if active:
                boot.control(True)
            raise
        # Only the protected installation is removed, never the picture directory.
        for attempt in range(10):
            try:
                shutil.rmtree(base)
                return
            except PermissionError:
                time.sleep(0.3)
        raise OSError("服务已移除，安装文件仍被占用。请重启后清理 " + str(base))
    try:
        write_record(base, record)
        start(base)
    except Exception:
        boot.control(False)
        write_record(base, old)
        if active:
            start(base)
        raise


def main(action, owner, raw):
    if not ctypes.windll.shell32.IsUserAnAdmin():
        raise PermissionError("需要管理员权限。")
    if not re.fullmatch(r"S-1-(?:[0-9]+-){1,14}[0-9]+", owner) or action not in ("install", "change", "remove"):
        raise ValueError("无效的服务设置。")
    config = validate(json.loads(raw))
    if action != "remove":
        boot.local_folder(config["screenshot_folder"])
    record = {"owner": owner, "config": config}
    if action == "install":
        install(boot.home(), record)
    else:
        update(boot.home(), record, action == "remove")


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except Exception as exc:
        sys.stderr.buffer.write(str(exc).encode("utf8", errors="replace"))
        raise SystemExit(1)
