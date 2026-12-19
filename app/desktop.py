"""Native Windows dialog. No Tcl/Tk, browser engine or external GUI dependencies."""
import ctypes as c
from ctypes import wintypes as w
import os
import struct
import webbrowser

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

    def update_autostart(self, enabled):
        checkbox = get_item(self.hwnd, AUTOSTART)
        if not self.app.launcher:
            enable(checkbox, False)
            return
        try:
            if enabled or self.app.autostart:
                self.app.set_autostart(enabled)
        except (OSError, ValueError) as exc:
            message(self.hwnd, f"无法更新开机自启动：{exc}", "SnipGallery", 0x30)
        send(checkbox, 0xF1, int(self.app.autostart), 0)  # BM_SETCHECK

    def render(self):
        app = self.app
        catalog = app.server.catalog
        with catalog.lock:
            count, skipped = len(catalog.entries), catalog.skipped
        status = "运行中" if app.serving else "启动中"
        self.put(STATUS, f"{status}    ·    {count} 张图片    ·    跳过 {skipped} 张")
        network = app.network.public()
        urls = network["urls"]
        self.put(201, "iPad 访问地址" + ("（首行推荐，点击任意一行后可复制）" if len(urls) > 1 else ""))
        self.put(URL, "\r\n".join(urls) or "正在检测可用地址…")
        self.put(FOLDER, str(catalog.root))
        self.put(NOTE, "正在刷新网络…" if app.busy == "refresh" else network["message"])
        for ident, active in ((COPY, bool(urls)), (PREVIEW, app.serving), (REFRESH, not app.busy)):
            enable(get_item(self.hwnd, ident), active)

    def command(self, ident, event):
        app = self.app
        if event != 0:
            return
        if ident == AUTOSTART:
            self.update_autostart(not app.autostart)
        elif ident == COPY:
            field = get_item(self.hwnd, URL)
            start = send(field, 0xBB, -1, 0)  # EM_LINEINDEX: current line
            length = send(field, 0xC1, start, 0)  # EM_LINELENGTH
            send(field, 0xB1, start, start + length)  # EM_SETSEL
            send(field, 0x301, 0, 0)  # WM_COPY
        elif ident == PREVIEW:
            webbrowser.open(f"http://127.0.0.1:{PORT}")
        elif ident == CHANGE:
            app.change_folder(pick_folder(self.hwnd))
        elif ident == OPEN:
            os.startfile(str(app.server.catalog.root))
        elif ident == REFRESH:
            app.probe("refresh")
        elif ident == INFO:
            data = app.server.catalog.diagnostics()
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
        window.update_autostart(app.config["autostart"])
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
