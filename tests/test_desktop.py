"""Exercise real native controls without showing a window or sharing a directory."""
import os
import http.client
import time
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_gallery import DEFAULTS, main, row


@unittest.skipUnless(os.name == "nt", "Win32 controls")
class DesktopTests(unittest.TestCase):
    def test_only_install_button_can_request_install_after_confirmation(self):
        import desktop as ui
        with tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer"):
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root, "autostart": False},
                                  Path(root) / "test.json", "SnipGallery.exe")
            window = ui.Window(app)
            try:
                window.update_service_controls()
                self.assertTrue(ui.user.IsWindowEnabled(ui.w.HWND(ui.get_item(window.hwnd, ui.INSTALL))))
                for ident in (ui.AUTOSTART, ui.START, ui.STOP, ui.REMOVE):
                    self.assertFalse(ui.user.IsWindowEnabled(ui.w.HWND(ui.get_item(window.hwnd, ident))))
                    window.command(ident, 0)
                    self.assertIsNone(app.request)
                with patch.object(ui, "message", side_effect=[7, 6]):
                    window.command(ui.INSTALL, 0)
                    self.assertIsNone(app.request)
                    window.command(ui.INSTALL, 0)
                self.assertEqual(app.request[0], "install")
                self.assertFalse(app.request[1]["autostart"])
                self.assertTrue(window.closed)
            finally:
                if not window.closed:
                    ui.destroy(window.hwnd)
                app.close()

    def test_service_controls_check_start_stop_and_close_independently(self):
        import desktop as ui
        boot = main.boot
        with (tempfile.TemporaryDirectory() as root,
              patch.object(boot, "service_state", return_value=boot.STOPPED) as state,
              patch.object(boot, "start_type", return_value=boot.MANUAL),
              patch.object(boot, "home", return_value=Path(root)),
              patch.object(boot, "control") as control, patch.object(ui, "message") as message):
            def switch(start):
                state.return_value = boot.RUNNING if start else boot.STOPPED
            control.side_effect = switch
            manager = main.ServiceManager(dict(DEFAULTS), "gallery.exe")
            manager.start()
            window = ui.Window(manager)

            def click(ident):
                ui.send(ui.get_item(window.hwnd, ident), 0xF5, 0, 0)

            def enabled(ident):
                return ui.user.IsWindowEnabled(ui.w.HWND(ui.get_item(window.hwnd, ident)))

            try:
                window.render()
                self.assertIn("已安装 · 已停止", window.text[ui.STATUS])
                self.assertFalse(enabled(ui.INSTALL))
                self.assertTrue(enabled(ui.REMOVE))
                self.assertTrue(enabled(ui.START))
                self.assertFalse(enabled(ui.STOP))
                click(ui.CHECK)
                self.assertIn("已停止", message.call_args.args[1])
                self.assertIn("手动启动", message.call_args.args[1])
                control.assert_not_called()
                for start in (True, False):
                    click(ui.START if start else ui.STOP)
                    self.assertFalse(enabled(ui.STOP))
                    self.assertFalse(enabled(ui.START))
                    self.assertFalse(enabled(ui.AUTOSTART))
                    self.assertFalse(enabled(ui.INSTALL))
                    self.assertFalse(enabled(ui.REMOVE))
                    deadline = time.monotonic() + 3
                    while manager.busy and time.monotonic() < deadline:
                        self.assertFalse(manager.poll())
                        time.sleep(0.01)
                    window.render()
                    self.assertFalse(manager.busy)
                    self.assertEqual(bool(enabled(ui.STOP)), start)
                    self.assertEqual(bool(enabled(ui.START)), not start)
                    self.assertIn("运行中" if start else "已停止", window.text[ui.STATUS])
                    self.assertFalse(window.closed)
                    self.assertFalse(manager.autostart)
                    self.assertIsNone(manager.request)
                click(ui.QUIT)
                self.assertTrue(window.closed)
                self.assertEqual([item.args for item in control.call_args_list], [(True,), (False,)])
            finally:
                if not window.closed:
                    ui.destroy(window.hwnd)

    def test_startup_checkbox_does_not_remove_or_stop_service(self):
        import desktop as ui
        boot = main.boot
        with (tempfile.TemporaryDirectory() as root,
              patch.object(boot, "service_state", return_value=boot.RUNNING),
              patch.object(boot, "start_type", return_value=boot.AUTO) as mode,
              patch.object(boot, "home", return_value=Path(root)),
              patch.object(boot, "control") as control, patch.object(boot, "configure") as configure):
            def change(exe, action, config):
                mode.return_value = boot.AUTO if config["autostart"] else boot.MANUAL
                return True
            configure.side_effect = change
            path = Path(root) / "local.json"
            app = main.ServiceManager(dict(DEFAULTS), "gallery.exe", path)
            app.start()
            window = ui.Window(app)
            try:
                window.render()
                box = ui.get_item(window.hwnd, ui.AUTOSTART)
                for target in (False, True):
                    ui.send(box, 0xF5, 0, 0)
                    deadline = time.monotonic() + 3
                    while app.busy and time.monotonic() < deadline:
                        self.assertFalse(app.poll())
                        time.sleep(0.01)
                    window.render()
                    self.assertEqual(ui.send(box, 0xF0, 0, 0), int(target))
                    self.assertEqual(main.load(path)["autostart"], target)
                    self.assertFalse(window.closed)
                    self.assertIsNone(app.request)
                    self.assertEqual(configure.call_args.args[1], "startup")
                control.assert_not_called()
                with patch.object(ui, "message", side_effect=[7, 6]) as dialog:
                    window.command(ui.REMOVE, 0)
                    self.assertTrue(dialog.call_args.args[3] & 0x100)
                    self.assertIsNone(app.request)
                    self.assertFalse(window.closed)
                    window.command(ui.REMOVE, 0)
                self.assertEqual(app.request[0], "remove")
                self.assertFalse(app.request[1]["autostart"])
                self.assertTrue(window.closed)
            finally:
                if not window.closed:
                    ui.destroy(window.hwnd)

    def test_external_uninstall_and_query_failure_show_distinct_controls(self):
        import desktop as ui
        app = main.ServiceManager(dict(DEFAULTS), "SnipGallery.exe")
        window = ui.Window(app)
        try:
            with patch.object(main.boot, "service_state", side_effect=[PermissionError(), None]):
                for missing in [False, True]:
                    app.refresh()
                    window.render()
                    self.assertIn("未安装" if missing else "查询失败", window.text[ui.STATUS])
                    button = ui.w.HWND(ui.get_item(window.hwnd, ui.INSTALL))
                    self.assertEqual(bool(ui.user.IsWindowEnabled(button)), missing)
                    for ident in (ui.START, ui.STOP, ui.REMOVE, ui.AUTOSTART):
                        button = ui.w.HWND(ui.get_item(window.hwnd, ident))
                        self.assertFalse(ui.user.IsWindowEnabled(button))
        finally:
            ui.destroy(window.hwnd)

    def test_migration_removes_legacy_login_once(self):
        import winreg
        with (patch.object(winreg, "OpenKey") as key, patch.object(winreg, "QueryValueEx",
              return_value=('"SnipGallery.exe"', winreg.REG_SZ)), patch.object(winreg, "DeleteValue") as delete):
            main.windows.clear_legacy_login()
            delete.assert_called_once_with(key.return_value.__enter__.return_value, "SnipGallery")

    def test_message_loop_serves_local_gallery_and_closes_socket(self):
        import desktop as ui
        server_type = main.GalleryServer
        def local_server(address, *args):
            return server_type(("127.0.0.1", 0), *args)

        with (tempfile.TemporaryDirectory() as root,
              patch.object(main, "GalleryServer", side_effect=local_server),
              patch.object(main.windows, "discover_network", return_value={"adapters": [row()]}),
              patch.object(ui, "show") as show, patch.object(ui, "message") as dialog):
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root}, Path(root) / "config.json")
            poll = app.poll
            deadline = time.monotonic() + 6
            def close_when_ready():
                poll()
                if app.serving or time.monotonic() > deadline:
                    ui.send(show.call_args.args[0], 0x10, 0, 0)
            try:
                with patch.object(app, "poll", side_effect=close_when_ready):
                    ui.run(app)
                self.assertTrue(app.serving)
                dialog.assert_not_called()
                conn = http.client.HTTPConnection(*app.server.server_address, timeout=3)
                try:
                    conn.request("GET", "/api/state")
                    self.assertEqual(conn.getresponse().status, 200)
                finally:
                    conn.close()
            finally:
                app.close()
            self.assertEqual(app.server.fileno(), -1)

    def test_native_controls(self):
        import desktop as ui
        with tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer") as server:
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root}, Path(root) / "config.json")
            server.return_value.catalog, server.return_value.uploads = server.call_args.args[1::2]
            app.update_addresses([row(), row("192.168.1.8", metric=30)])
            window = ui.Window(app)
            try:
                with patch.object(ui, "message") as dialog:
                    window.render()
                    for _, ident, *_ in ui.CONTROLS:
                        self.assertTrue(ui.get_item(window.hwnd, ident))
                    first, second = "http://10.23.40.5:8765", "http://192.168.1.8:8765"
                    self.assertEqual(window.text[ui.URL], first + "\r\n" + second)
                    field = ui.get_item(window.hwnd, ui.URL)
                    native_send = ui.send
                    def no_clipboard(hwnd, msg, wp, lp):
                        if msg != 0x301:
                            return native_send(hwnd, msg, wp, lp)
                    with patch.object(ui, "send", side_effect=no_clipboard) as send:
                        for pos, url in [(0, first), (len(first) + 2, second)]:
                            native_send(field, 0xB1, pos + 3, pos + 3)
                            window.command(ui.COPY, 0)
                            send.assert_any_call(field, 0xB1, pos, pos + len(url))
                            send.assert_called_with(field, 0x301, 0, 0)
                    app.update_addresses([row("192.168.1.8")])
                    window.render()
                    self.assertEqual(window.text[ui.URL], second)
                    with patch.object(app, "probe") as probe:
                        ui.send(ui.get_item(window.hwnd, ui.REFRESH), 0xF5, 0, 0)
                        probe.assert_called_once_with("refresh")
                    ui.send(ui.get_item(window.hwnd, ui.INFO), 0xF5, 0, 0)
                    dialog.assert_called_once()
                    ui.send(ui.get_item(window.hwnd, ui.QUIT), 0xF5, 0, 0)
                    self.assertTrue(window.closed)
            finally:
                if not window.closed:
                    ui.destroy(window.hwnd)
                app.close()
            server.return_value.server_close.assert_called_once()
