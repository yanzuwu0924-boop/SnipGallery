"""Windows service client. No network endpoint can control the service."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import re
import subprocess
import time

from config import validate

NAME = "SnipGallery"
STOPPED, START_PENDING, STOP_PENDING, RUNNING = 1, 2, 3, 4
ROOT = Path(__file__).resolve().parents[1]


def program_files():
    path = c.create_unicode_buffer(260)
    if c.windll.shell32.SHGetFolderPathW(None, 0x26, None, 0, path) != 0:
        raise OSError("找不到 Program Files。")
    return Path(path.value)


def home():
    return program_files() / NAME


def system_tool(tool, *args):
    buf = c.create_unicode_buffer(32768)
    n = c.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < n < len(buf):
        raise OSError("找不到 Windows 系统目录。")
    proc = subprocess.run([str(Path(buf.value) / tool), *args], creationflags=0x08000000,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    text = proc.stdout.decode("utf8" if tool.endswith("powershell.exe") else "mbcs",
                              errors="replace").strip()
    if proc.returncode:
        raise OSError(f"{tool} ({proc.returncode}) {text[:500]}")
    return text


def user_sid():
    match = re.search(r"S-1-[0-9-]+", system_tool("whoami.exe", "/user", "/fo", "csv", "/nh"))
    if not match:
        raise OSError("无法识别当前用户。")
    return match.group()


def service_sid():
    match = re.search(r"S-1-5-80-(?:[0-9]+-){4}[0-9]+", system_tool("sc.exe", "showsid", NAME))
    if not match:
        raise OSError("无法获取图库服务标识。")
    return match.group()


def permissions(folder, mode, owner=None):
    args = ["-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-File", str(ROOT / "scripts/service-access.ps1"), str(folder), service_sid(), mode]
    if owner:
        args.append(owner)
    system_tool(r"WindowsPowerShell\v1.0\powershell.exe", *args)


def folder_access(value, grant):
    # Run with the interactive user's rights. No recursive grants to subfolders.
    if not grant and not Path(value).exists():
        return
    folder = local_folder(value)
    permissions(folder, "grant" if grant else "revoke")


def service_state():
    """Query SCM directly, regardless of the Windows display language."""
    api = c.WinDLL("advapi32", use_last_error=True)
    api.OpenSCManagerW.restype = api.OpenServiceW.restype = w.HANDLE
    api.OpenServiceW.argtypes = [w.HANDLE, w.LPCWSTR, w.DWORD]
    api.CloseServiceHandle.argtypes = [w.HANDLE]
    api.QueryServiceStatus.argtypes = [w.HANDLE, c.c_void_p]
    scm = api.OpenSCManagerW(None, None, 1)
    if not scm:
        raise c.WinError(c.get_last_error())
    try:
        svc = api.OpenServiceW(scm, NAME, 4)
        if not svc:
            error = c.get_last_error()
            if error == 1060:
                return None
            raise c.WinError(error)
        try:
            status = (w.DWORD * 7)()
            if not api.QueryServiceStatus(svc, status):
                raise c.WinError(c.get_last_error())
            return status[1]
        finally:
            api.CloseServiceHandle(svc)
    finally:
        api.CloseServiceHandle(scm)


def control(start):
    target = RUNNING if start else STOPPED
    deadline = time.monotonic() + 25
    sent = False
    while time.monotonic() < deadline:
        state = service_state()
        if state == target:
            return
        if not sent and state in (STOPPED, RUNNING):
            system_tool("sc.exe", "start" if start else "stop", NAME)
            sent = True
        elif state == STOPPED and start:
            break
        time.sleep(0.2)
    if start:
        raise OSError("服务未能启动，请检查图片目录权限和 8765 端口是否已占用。")
    raise OSError("服务仍在停止，请稍后重试。")


def installed():
    if service_state() is None:
        return None
    record = json.loads((home() / "service.json").read_text(encoding="utf8"))
    if record.get("owner") != user_sid():
        raise PermissionError("此电脑的图库服务由其他用户管理，请使用安装时的账户。")
    record["config"] = validate(record["config"])
    return record


def local_folder(value):
    path = Path(value)
    if (not path.is_absolute() or len(path.drive) != 2 or path == path.parent
            or c.windll.kernel32.GetDriveTypeW(path.anchor) != 3):
        raise ValueError("开机服务请选择本地固定磁盘上的专用文件夹，不能选择盘符根目录或网络映射盘。")
    if path.resolve(strict=True) != path or not path.is_dir():
        raise ValueError("请选择真实图片文件夹，不能用目录链接。")
    protected = (program_files(), Path(os.environ["SystemRoot"]))
    if any(path.is_relative_to(root) or root.is_relative_to(path) for root in protected):
        raise ValueError("请使用专用图片文件夹，不要共享系统目录。")
    return path


class ExecuteInfo(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD), ("mask", w.ULONG), ("hwnd", w.HWND),
        ("verb", w.LPCWSTR), ("file", w.LPCWSTR), ("parameters", w.LPCWSTR),
        ("directory", w.LPCWSTR), ("show", c.c_int), ("instance", w.HINSTANCE),
        ("ids", c.c_void_p), ("class_name", w.LPCWSTR), ("key", w.HKEY),
        ("hotkey", w.DWORD), ("icon", w.HANDLE), ("process", w.HANDLE),
    ]


def configure(exe, action, config):
    """Only install, removal and directory permission changes need elevation."""
    if action != "remove":
        local_folder(config["screenshot_folder"])
    info = ExecuteInfo()
    info.cbSize = c.sizeof(info)
    info.mask = 0x40 | 0x400  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    info.verb = "runas"
    info.file = str(exe)
    info.parameters = subprocess.list2cmdline(["--service-setup", action, user_sid(),
                                              json.dumps(config, ensure_ascii=False)])
    info.show = 1
    shell = c.WinDLL("shell32", use_last_error=True)
    if not shell.ShellExecuteExW(c.byref(info)):
        raise c.WinError(c.get_last_error())
    kernel = c.WinDLL("kernel32", use_last_error=True)
    handle = w.HANDLE(info.process)
    try:
        code = w.DWORD()
        if kernel.WaitForSingleObject(handle, w.DWORD(-1)) != 0 or not kernel.GetExitCodeProcess(handle, c.byref(code)):
            raise c.WinError(c.get_last_error())
        return code.value == 0
    finally:
        kernel.CloseHandle(handle)
