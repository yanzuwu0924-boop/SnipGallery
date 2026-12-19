"""Windows integration using only ctypes, PowerShell and Python standard library."""
import ctypes
from ctypes import wintypes as w
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def powershell(script, *args, timeout=20):
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(exe), "-NoLogo", "-NoProfile", "-NonInteractive",
                                 "-ExecutionPolicy", "Bypass", "-File", str(ROOT / "scripts" / script), *args],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout,
                                creationflags=0x08000000)
    except subprocess.SubprocessError as e:
        raise RuntimeError("Windows 网络/防火墙检测超时，将自动重试。") from e
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8-sig", errors="replace").strip() or "PowerShell 执行失败")
    return json.loads(result.stdout.decode("utf-8-sig"))


def message(text, title="SnipGallery 截图图库"):
    ctypes.windll.user32.MessageBoxW(None, text, title, 0x40)


class _BrowseInfo(ctypes.Structure):
    _fields_ = [("hwndOwner", w.HWND), ("pidlRoot", ctypes.c_void_p),
                ("pszDisplayName", w.LPWSTR), ("lpszTitle", w.LPCWSTR),
                ("ulFlags", w.UINT), ("lpfn", ctypes.c_void_p),
                ("lParam", ctypes.c_ssize_t), ("iImage", ctypes.c_int)]


def _pick_folder_native():
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    # WinDLL with explicit prototypes also handles the two void-returning COM
    # cleanup functions correctly; OleDLL assumes an HRESULT return by default.
    ole = ctypes.WinDLL("ole32", use_last_error=True)
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(_BrowseInfo)]
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHGetPathFromIDListEx.argtypes = [ctypes.c_void_p, w.LPWSTR, w.DWORD, w.DWORD]
    shell.SHGetPathFromIDListEx.restype = w.BOOL
    ole.CoInitializeEx.argtypes = [ctypes.c_void_p, w.DWORD]
    ole.CoInitializeEx.restype = ctypes.c_long
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    ole.CoTaskMemFree.restype = None
    ole.CoUninitialize.argtypes = []
    ole.CoUninitialize.restype = None
    result = ole.CoInitializeEx(None, 2)  # COINIT_APARTMENTTHREADED
    if result < 0:
        raise OSError(f"目录窗口初始化失败 (HRESULT 0x{result & 0xffffffff:08X})")
    pidl = None
    try:
        name = ctypes.create_unicode_buffer(32768)
        # BIF_RETURNONLYFSDIRS | BIF_EDITBOX | BIF_NEWDIALOGSTYLE | BIF_NONEWFOLDERBUTTON
        # A c_wchar array is not accepted as a Structure c_wchar_p field.
        # Keep 'name' alive while the Shell writes through this explicit pointer.
        info = _BrowseInfo(None, None, ctypes.cast(name, w.LPWSTR),
                           "选择 Snipaste 当前自动保存截图的文件夹", 0x251, None, 0, 0)
        pidl = shell.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return None
        path = ctypes.create_unicode_buffer(32768)
        if not shell.SHGetPathFromIDListEx(pidl, path, len(path), 0):
            raise OSError("无法读取所选文件夹路径")
        return path.value
    finally:
        if pidl:
            ole.CoTaskMemFree(pidl)
        ole.CoUninitialize()


def pick_folder():
    try:
        return _pick_folder_native()
    except (OSError, TypeError, AttributeError, ctypes.ArgumentError) as e:
        print(f"目录选择窗口未能打开：{e}")
        print("可以在资源管理器中打开截图文件夹，复制地址栏里的完整路径并粘贴到下方。")
        try:
            value = input("截图文件夹路径（直接回车取消）：").strip().strip('"')
        except EOFError:
            return None
        return os.path.expandvars(value) if value else None


def open_image(path):
    import msvcrt
    from ctypes import wintypes as w
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    kernel.CreateFileW.restype = w.HANDLE
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.GetFinalPathNameByHandleW.argtypes = [w.HANDLE, w.LPWSTR, w.DWORD, w.DWORD]
    kernel.GetFinalPathNameByHandleW.restype = w.DWORD
    # Share READ only: fail while another handle has write/delete access.
    handle = kernel.CreateFileW(str(path), 0x80000000, 1, None, 3, 0x00200000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        buf = ctypes.create_unicode_buffer(32768)
        n = kernel.GetFinalPathNameByHandleW(handle, buf, len(buf), 0)
        if not n or n >= len(buf):
            raise OSError("无法验证文件句柄路径")
        final = buf.value
        if final.startswith("\\\\?\\UNC\\"):
            final = "\\\\" + final[8:]
        elif final.startswith("\\\\?\\"):
            final = final[4:]
        if os.path.normcase(final) != os.path.normcase(str(path)):
            raise ValueError("opened handle points outside selected path")
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        handle = None
        return os.fdopen(fd, "rb")
    finally:
        if handle is not None:
            kernel.CloseHandle(handle)


def install_firewall():
    """Elevate only the firewall helper, never the gallery server."""
    from ctypes import wintypes as w
    class ShellExecuteInfo(ctypes.Structure):
        _fields_ = [("cbSize", w.DWORD), ("fMask", w.ULONG), ("hwnd", w.HWND),
                    ("lpVerb", w.LPCWSTR), ("lpFile", w.LPCWSTR), ("lpParameters", w.LPCWSTR),
                    ("lpDirectory", w.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", w.HINSTANCE),
                    ("lpIDList", ctypes.c_void_p), ("lpClass", w.LPCWSTR), ("hkeyClass", w.HKEY),
                    ("dwHotKey", w.DWORD), ("hIcon", w.HANDLE), ("hProcess", w.HANDLE)]
    shell, kernel = ctypes.WinDLL("shell32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    shell.ShellExecuteExW.argtypes = [ctypes.POINTER(ShellExecuteInfo)]
    shell.ShellExecuteExW.restype = w.BOOL
    kernel.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    kernel.CloseHandle.argtypes = [w.HANDLE]
    exe = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    params = subprocess.list2cmdline(["-NoLogo", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden",
                                     "-ExecutionPolicy", "Bypass",
                                     "-File", str(ROOT / "scripts/firewall.ps1"),
                                     "-Program", sys.executable])
    info = ShellExecuteInfo()
    info.cbSize, info.fMask, info.lpVerb = ctypes.sizeof(info), 0x40, "runas"
    info.lpFile, info.lpParameters, info.nShow = str(exe), params, 0  # SW_HIDE, UAC stays visible
    if not shell.ShellExecuteExW(ctypes.byref(info)):
        return False
    try:
        # UAC is interactive; this runs only at startup or on the user's F command.
        if kernel.WaitForSingleObject(info.hProcess, 30000) != 0:
            return False
        code = w.DWORD()
        return bool(kernel.GetExitCodeProcess(info.hProcess, ctypes.byref(code))) and code.value == 0
    finally:
        kernel.CloseHandle(info.hProcess)
