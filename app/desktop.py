"""Native Windows dialog. No Tcl/Tk, browser engine or external GUI dependencies."""
import ctypes as c
from ctypes import wintypes as w
import os
import struct
import webbrowser

import boot
import windows
from config import PORT

user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
DialogProc = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


def bind(lib, name, result, *args):
    func = getattr(lib, name)
    func.restype, func.argtypes = result, args
    return func


module = bind(kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)
create = bind(user, "CreateDialogIndirectParamW", w.HWND, w.HINSTANCE, c.c_void_p, w.HWND, DialogProc, w.LPARAM)
destroy = bind(user, "DestroyWindow", w.BOOL, w.HWND)
show = bind(user, "ShowWindow", w.BOOL, w.HWND, c.c_int)
get_item = bind(user, "GetDlgItem", w.HWND, w.HWND, c.c_int)
set_text = bind(user, "SetDlgItemTextW", w.BOOL, w.HWND, c.c_int, w.LPCWSTR)
send = bind(user, "SendMessageW", c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
enable = bind(user, "EnableWindow", w.BOOL, w.HWND, w.BOOL)
set_timer = bind(user, "SetTimer", c.c_size_t, w.HWND, c.c_size_t, w.UINT, c.c_void_p)
message = bind(user, "MessageBoxW", c.c_int, w.HWND, w.LPCWSTR, w.LPCWSTR, w.UINT)
get_message = bind(user, "GetMessageW", c.c_int, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT)
dialog_message = bind(user, "IsDialogMessageW", w.BOOL, w.HWND, c.POINTER(w.MSG))
translate = bind(user, "TranslateMessage", w.BOOL, c.POINTER(w.MSG))
dispatch = bind(user, "DispatchMessageW", c.c_ssize_t, c.POINTER(w.MSG))

# Standard Win32 dialog classes, styles and control IDs.
BUTTON, EDIT, LABEL = 0x80, 0x81, 0x82
TAB, BORDER, READONLY = 0x10000, 0x800000, 0x800
STATUS, URL, COPY, PREVIEW, FOLDER, CHANGE, OPEN, REFRESH, NOTE, INFO, QUIT, AUTOSTART = range(101, 113)
CONTROLS = [
    (LABEL, STATUS, "正在启动…", 12, 10, 240, 13, 0),
    (BUTTON, AUTOSTART, "开机自启动", 267, 8, 69, 15, TAB | 2),  # BS_CHECKBOX
    (LABEL, 201, "iPad 访问地址", 12, 30, 324, 11, 0),
    (EDIT, URL, "", 12, 43, 194, 32, TAB | BORDER | READONLY | 0x200004),  # multiline, vertical scroll
    (BUTTON, COPY, "复制地址", 211, 43, 60, 18, TAB),
    (BUTTON, PREVIEW, "打开图库", 276, 43, 60, 18, TAB),
    (LABEL, 202, "图片目录（截图与上传共用）", 12, 83, 280, 11, 0),
    (EDIT, FOLDER, "", 12, 96, 194, 16, TAB | BORDER | READONLY | 0x80),
    (BUTTON, CHANGE, "更换目录", 211, 95, 60, 18, TAB),
    (BUTTON, OPEN, "打开目录", 276, 95, 60, 18, TAB),
    (LABEL, NOTE, "", 12, 126, 194, 26, 0),
    (BUTTON, REFRESH, "刷新网络", 211, 123, 60, 18, TAB),
    (BUTTON, INFO, "图片诊断", 276, 123, 60, 18, TAB),
    (LABEL, 204, "仅在可信局域网使用。关闭窗口将停止共享。", 12, 159, 256, 18, 0),
    (BUTTON, QUIT, "停止并退出", 276, 156, 60, 18, TAB),
]


def template():
    """Build a DLGTEMPLATE in font-relative dialog units, with DWORD-aligned items."""
    def wide(text):
        return (text + "\0").encode("utf-16-le")

    # Popup with title, system menu, minimize button, DS_CENTER and DS_SETFONT.
    data = bytearray(struct.pack("<IIHhhhhHH", 0x80CA0840, 0, len(CONTROLS), 0, 0, 348, 186, 0, 0))
    data += wide("SnipGallery · 局域网图库") + struct.pack("<H", 9) + wide("Microsoft YaHei UI")
    for kind, ident, title, x, y, width, height, style in CONTROLS:
        data += bytes(-len(data) % 4)
        data += struct.pack("<IIhhhhHHH", 0x50000000 | style, 0, x, y, width, height, ident, 0xffff, kind)
        data += wide(title) + b"\0\0"
    return c.create_string_buffer(bytes(data))


def pick_folder(owner=None):
    try:
        return windows._pick_folder_native(owner)
    except (OSError, TypeError, AttributeError, c.ArgumentError) as exc:
        message(owner, f"无法打开目录选择窗口：{exc}", "SnipGallery", 0x10)
        return None


def confirm_service(owner, action, config):
    if action == "remove":
        body = "取消开机自启动并卸载后台服务？\n本次共享会切换为窗口运行，关闭窗口即停止。图片会保留。"
    else:
        verb = "安装 Windows 服务" if action == "install" else "更换服务图片目录"
        body = (f"{verb}？开机后无需登录即可浏览和上传。\n\n"
                f"{config['screenshot_folder']}\n\n"
                "服务将获得此目录的文件读写权限。仅在可信局域网使用，能连接的设备都能访问。\n"
                "设置时需要管理员授权。")
    return message(owner, body, "SnipGallery · 开机自启动", 0x24) == 6


class Window:
    def __init__(self, app):
        self.app = app
        self.closed = False
        self.text = {}
        self.callback = DialogProc(self.handle)
        self.hwnd = create(module(None), template(), None, self.callback, 0)
        if not self.hwnd:
            raise c.WinError(c.get_last_error())

    def put(self, ident, text):
        if self.text.get(ident) != text:
            set_text(self.hwnd, ident, text)
            self.text[ident] = text

    def update_autostart(self):
        checkbox = get_item(self.hwnd, AUTOSTART)
        enable(checkbox, bool(self.app.launcher))
        send(checkbox, 0xF1, int(self.app.autostart), 0)  # BM_SETCHECK

    def configure(self, action, config):
        if confirm_service(self.hwnd, action, config):
            self.app.request = action, config
            self.closed = True
            destroy(self.hwnd)

    def render(self):
        app = self.app
        count, skipped, folder, network = app.details()
        status = "运行中" if app.serving else "启动中"
        if app.autostart:
            status = "服务运行中" if app.serving else "服务未就绪"
            self.put(204, "关闭窗口后继续共享。停止服务请点击右侧按钮。")
        self.put(STATUS, f"{status}    ·    {count} 张图片    ·    跳过 {skipped} 张")
        urls = network["urls"]
        self.put(201, "iPad 访问地址" + ("（首行推荐，点击任意一行后可复制）" if len(urls) > 1 else ""))
        self.put(URL, "\r\n".join(urls) or "正在检测可用地址…")
        self.put(FOLDER, folder)
        self.put(NOTE, "正在刷新网络…" if app.busy == "refresh" else network["message"])
        for ident, active in ((COPY, bool(urls)), (PREVIEW, app.serving), (REFRESH, not app.busy)):
            enable(get_item(self.hwnd, ident), active)

    def command(self, ident, event):
        app = self.app
        if event != 0:
            return
        if ident == AUTOSTART:
            self.configure("remove" if app.autostart else "install",
                           {**app.config, "autostart": not app.autostart})
        elif ident == COPY:
            field = get_item(self.hwnd, URL)
            start = send(field, 0xBB, -1, 0)  # EM_LINEINDEX: current line
            length = send(field, 0xC1, start, 0)  # EM_LINELENGTH
            send(field, 0xB1, start, start + length)  # EM_SETSEL
            send(field, 0x301, 0, 0)  # WM_COPY
        elif ident == PREVIEW:
            webbrowser.open(f"http://127.0.0.1:{PORT}")
        elif ident == CHANGE:
            folder = pick_folder(self.hwnd)
            if folder and app.autostart:
                self.configure("change", {**app.config, "screenshot_folder": folder})
            elif folder:
                app.change_folder(folder)
        elif ident == OPEN:
            os.startfile(app.config["screenshot_folder"])
        elif ident == REFRESH:
            app.probe("refresh")
        elif ident == INFO:
            data = app.diagnostics()
            lines = [data["folder"], f"显示 {data['visible_images']} 张，跳过 {data['skipped']} 张。"]
            if data["error"]:
                lines.append(data["error"])
            for item in data["files"][:12]:
                lines.append(f"{item['file']}：{item['reason']}")
            if len(data["files"]) > 12:
                lines.append("仅列出前 12 项。")
            message(self.hwnd, "\n".join(lines), "图片诊断", 0x40)

    def handle(self, hwnd, msg, wp, lp):
        try:
            if msg == 0x10 or (msg == 0x111 and wp == QUIT):  # WM_CLOSE, WM_COMMAND
                if msg == 0x111 and self.app.autostart:
                    boot.control(False)
                self.closed = True
                destroy(hwnd)
                return 1
            if msg == 0x113:  # WM_TIMER
                notice = self.app.poll()
                if self.closed:
                    return 1
                self.render()
                if notice:
                    message(hwnd, notice, "SnipGallery", 0x30)
                return 1
            if msg == 0x111 and hasattr(self, "hwnd"):
                self.command(wp & 0xffff, wp >> 16)
                return 1
        except Exception as exc:
            message(hwnd, str(exc), "SnipGallery", 0x10)
            if msg == 0x113:
                self.closed = True
                destroy(hwnd)
            return 1
        return 0


def run(app):
    window = Window(app)
    try:
        app.start()
        window.render()
        if not set_timer(window.hwnd, 1, 400, None):
            raise c.WinError(c.get_last_error())
        show(window.hwnd, 1)
        window.update_autostart()
        msg = w.MSG()
        while not window.closed:
            result = get_message(c.byref(msg), None, 0, 0)
            if result == -1:
                raise c.WinError(c.get_last_error())
            if not result:
                break
            if not dialog_message(window.hwnd, c.byref(msg)):
                translate(c.byref(msg))
                dispatch(c.byref(msg))
    finally:
        if not window.closed:
            destroy(window.hwnd)
