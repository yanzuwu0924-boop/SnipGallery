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
    def test_autostart_checkbox_persists_and_can_be_reenabled(self):
        import desktop as ui
        import winreg
        with (tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer"),
              patch.object(winreg, "OpenKey", side_effect=FileNotFoundError) as read,
              patch.object(winreg, "CreateKeyEx") as write,
              patch.object(winreg, "SetValueEx") as register,
              patch.object(winreg, "DeleteValue") as remove,
              patch.object(ui, "message") as dialog):
            exe = Path(root) / "图库 客户端.exe"
            exe.touch()
            path = Path(root) / "测试 目录" / "settings.json"
            main.save(path, {**DEFAULTS, "screenshot_folder": root})
            default_path = patch.object(main, "config_path", return_value=path)
            default_path.start()
            self.addCleanup(default_path.stop)
            app = main.GalleryApp(main.load(path), path, str(exe))
            window = ui.Window(app)
            box = ui.get_item(window.hwnd, ui.AUTOSTART)
            try:
                window.update_autostart(app.config["autostart"])
                command = f'"{exe}"'
                read.assert_called_once_with(winreg.HKEY_CURRENT_USER, main.windows.RUN_KEY)
                register.assert_called_once_with(write.return_value.__enter__.return_value,
                                                 "SnipGallery", 0, winreg.REG_SZ, command)
                self.assertEqual(ui.send(box, 0xF0, 0, 0), 1)
                read.side_effect = None
                with patch.object(winreg, "QueryValueEx", return_value=(command, winreg.REG_SZ)):
                    ui.send(box, 0xF5, 0, 0)
                remove.assert_called_once_with(write.return_value.__enter__.return_value, "SnipGallery")
                self.assertFalse(main.load(path)["autostart"])
                self.assertEqual(ui.send(box, 0xF0, 0, 0), 0)
                window.update_autostart(main.load(path)["autostart"])
                self.assertEqual(register.call_count, 1)
                read.side_effect = FileNotFoundError
                ui.send(box, 0xF5, 0, 0)
                self.assertTrue(main.load(path)["autostart"])
                self.assertEqual(register.call_count, 2)
                dialog.assert_not_called()
            finally:
                ui.destroy(window.hwnd)
                app.close()

    def test_autostart_failure_does_not_flip_checkbox(self):
        import desktop as ui
        with (tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer"),
              patch.object(main.windows, "set_login_command", side_effect=PermissionError) as change,
              patch.object(ui, "message") as dialog):
            exe = Path(root) / "SnipGallery.exe"
            exe.touch()
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root}, main.config_path(), str(exe))
            window = ui.Window(app)
            try:
                window.update_autostart(True)
                change.assert_called_once_with(f'"{exe}"')
                self.assertFalse(app.autostart)
                self.assertEqual(ui.send(ui.get_item(window.hwnd, ui.AUTOSTART), 0xF0, 0, 0), 0)
                dialog.assert_called_once()
            finally:
                ui.destroy(window.hwnd)
                app.close()

    def test_autostart_rolls_back_when_config_save_fails(self):
        with (tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer"),
              patch.object(main.windows, "set_login_command", return_value="previous") as change,
              patch.object(main, "save", side_effect=PermissionError)):
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root}, main.config_path())
            app.autostart = True
            try:
                with self.assertRaises(PermissionError):
                    app.set_autostart(False)
                self.assertEqual([call.args for call in change.call_args_list], [(None,), ("previous",)])
                self.assertTrue(app.autostart)
                self.assertTrue(app.config["autostart"])
            finally:
                app.close()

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
