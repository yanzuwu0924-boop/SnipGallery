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
CHECK, START, STOP, REMOVE, INSTALL = range(113, 118)
STATES = {boot.RUNNING: "运行中", boot.STOPPED: "已停止", boot.START_PENDING: "正在启动",
          boot.STOP_PENDING: "正在停止", 5: "正在恢复", 6: "正在暂停", 7: "已暂停"}
CONTROLS = [
    (LABEL, STATUS, "正在检查后台服务…", 12, 10, 324, 13, 0),
    (BUTTON, INSTALL, "安装后台服务", 12, 28, 158, 20, TAB),
    (BUTTON, REMOVE, "卸载后台服务", 178, 28, 158, 20, TAB),
    (BUTTON, START, "启动后台服务", 12, 53, 158, 20, TAB),
    (BUTTON, STOP, "停止后台服务", 178, 53, 158, 20, TAB),
    (BUTTON, AUTOSTART, "开机自动启动", 12, 79, 100, 15, TAB | 2),
    (LABEL, 204, "", 116, 81, 220, 13, 0),
    (LABEL, 205, "", 12, 100, 324, 1, 0x10),  # SS_ETCHEDHORZ
    (LABEL, 201, "iPad 访问地址", 12, 110, 324, 11, 0),
    (EDIT, URL, "", 12, 123, 194, 32, TAB | BORDER | READONLY | 0x200004),
    (BUTTON, COPY, "复制地址", 211, 123, 60, 18, TAB),
    (BUTTON, PREVIEW, "打开图库", 276, 123, 60, 18, TAB),
    (LABEL, 202, "图片目录（截图与上传共用）", 12, 163, 280, 11, 0),
    (EDIT, FOLDER, "", 12, 176, 194, 16, TAB | BORDER | READONLY | 0x80),
    (BUTTON, CHANGE, "更换目录", 211, 175, 60, 18, TAB),
    (BUTTON, OPEN, "打开目录", 276, 175, 60, 18, TAB),
    (LABEL, NOTE, "", 12, 203, 194, 26, 0),
    (BUTTON, REFRESH, "刷新网络", 211, 203, 60, 18, TAB),
    (BUTTON, INFO, "图片诊断", 276, 203, 60, 18, TAB),
    (LABEL, 206, "", 12, 232, 324, 1, 0x10),
    (BUTTON, CHECK, "刷新服务状态", 12, 242, 158, 20, TAB),
    (BUTTON, QUIT, "关闭窗口", 178, 242, 158, 20, TAB),
]


def template():
    """Build a DLGTEMPLATE in font-relative dialog units, with DWORD-aligned items."""
    def wide(text):
        return (text + "\0").encode("utf-16-le")

    # Popup with title, system menu, minimize button, DS_CENTER and DS_SETFONT.
    data = bytearray(struct.pack("<IIHhhhhHH", 0x80CA0840, 0, len(CONTROLS), 0, 0, 348, 273, 0, 0))
    data += wide("SnipGallery · 局域网图库 1.1.4") + struct.pack("<H", 9) + wide("Microsoft YaHei UI")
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
        body = "卸载后台服务并退出程序？\n共享将停止，图片会保留。如果只想暂停共享，请改用“停止后台服务”。"
    else:
        verb = "安装后台服务" if action == "install" else "更换后台服务的图片目录"
        startup = "开机后无需登录即可共享。" if config["autostart"] else "开机后需手动启动服务。"
        if action == "install":
            startup = "安装后服务处于停止状态，当前窗口共享将结束。需要立即共享时，请点击“启动后台服务”。\n" + startup
        body = (f"{verb}？{startup}\n\n"
                f"{config['screenshot_folder']}\n\n"
                "服务将获得此目录的文件读写权限。仅在可信局域网使用，能连接的设备都能访问。\n"
                "设置时需要管理员授权。")
    # Default to No for removal so pressing Enter cannot uninstall by mistake.
    flags = 0x24 | (0x100 if action == "remove" else 0)
    return message(owner, body, "SnipGallery · 后台服务", flags) == 6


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

    def update_service_controls(self):
        app = self.app
        installed = app.managed and not app.missing
        stable = installed and not app.busy and app.state in (boot.RUNNING, boot.STOPPED)
        checkbox = get_item(self.hwnd, AUTOSTART)
        enable(checkbox, stable)
        send(checkbox, 0xF1, int(installed and app.autostart), 0)  # BM_SETCHECK
        enable(get_item(self.hwnd, INSTALL), bool(app.launcher) and not installed and not (app.managed and app.busy))
        enable(get_item(self.hwnd, REMOVE), stable)
        enable(get_item(self.hwnd, START), stable and app.state == boot.STOPPED and app.mode != boot.DISABLED)
        enable(get_item(self.hwnd, STOP), stable and app.state == boot.RUNNING)
        enable(get_item(self.hwnd, CHANGE), not app.managed or stable)

    def check_status(self):
        app = self.app
        if app.managed:
            app.probe("check")
            self.render()
            state, mode = app.state, app.mode
        else:
            state = boot.service_state()
            if state is not None and app.launcher:
                # A different window installed the service. Recheck ownership
                # before switching from foreground sharing to the manager.
                if boot.installed():
                    self.finish("reload", None)
                    return
            mode = boot.start_type() if state is not None else None
        if state is None:
            text = app.data["error"] if app.managed else "后台服务未安装。当前由窗口共享，关闭窗口将停止共享。"
        else:
            startup = {boot.AUTO: "开机自动启动", boot.MANUAL: "手动启动", boot.DISABLED: "已禁用"}
            text = f"后台服务已安装 · {STATES.get(state, '状态未知')}\n启动方式为{startup.get(mode, '未知')}。"
            if app.managed and state == boot.RUNNING:
                text += "\n" + ("图库正在共享。" if app.serving else app.details()[3]["message"])
        message(self.hwnd, text, "后台服务运行状态", 0x40)

    def finish(self, action, config):
        self.app.request = action, config
        self.closed = True
        destroy(self.hwnd)

    def configure(self, action, config):
        if confirm_service(self.hwnd, action, config):
            self.finish(action, config)

    def render(self):
        app = self.app
        self.update_service_controls()
        count, skipped, folder, network = app.details()
        status = "后台服务状态：未安装"
        hint = "当前由窗口共享，关闭窗口将停止共享。"
        if app.managed:
            hint = "关闭窗口不影响后台服务。"
            operation = {"start": "正在启动", "stop": "正在停止", "startup": "正在更新启动方式"}
            state = operation.get(app.busy, STATES.get(app.state, "状态未知"))
            if app.missing:
                hint = "安装后台服务后可设置开机自动启动。"
            elif app.state is None:
                status = "后台服务状态：查询失败"
            else:
                status = "后台服务状态：已安装 · " + state
        self.put(204, hint)
        if app.serving:
            status += f"  ·  {count} 张图片  ·  跳过 {skipped} 张"
        self.put(STATUS, status)
        urls = network["urls"]
        self.put(201, "iPad 访问地址" + ("（首行推荐，点击任意一行后可复制）" if len(urls) > 1 else ""))
        self.put(URL, "\r\n".join(urls) or ("正在检测可用地址…" if app.serving else "当前未共享"))
        self.put(FOLDER, folder)
        self.put(NOTE, "正在刷新网络…" if app.busy == "refresh" else network["message"])
        for ident, active in ((COPY, bool(urls)), (PREVIEW, app.serving),
                              (REFRESH, not app.busy and (not app.managed or app.serving)),
                              (INFO, not app.managed or app.serving)):
            enable(get_item(self.hwnd, ident), active)

    def command(self, ident, event):
        app = self.app
        if event != 0:
            return
        if ident == CHECK:
            self.check_status()
        elif ident == INSTALL:
            if app.launcher and (not app.managed or (app.missing and not app.busy)):
                self.configure("install", dict(app.config))
        elif ident in (START, STOP, AUTOSTART, REMOVE):
            if not app.managed or app.busy or app.state not in (boot.RUNNING, boot.STOPPED):
                return
            if ident == REMOVE:
                self.configure("remove", {**app.config, "autostart": False})
            else:
                app.operate({START: "start", STOP: "stop", AUTOSTART: "startup"}[ident])
                self.render()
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
            if folder and app.managed:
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
