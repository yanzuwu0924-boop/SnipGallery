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
    def test_checkbox_requests_install_only_after_confirmation(self):
        import desktop as ui
        with tempfile.TemporaryDirectory() as root, patch.object(main, "GalleryServer"):
            app = main.GalleryApp({**DEFAULTS, "screenshot_folder": root, "autostart": False},
                                  Path(root) / "test.json", "SnipGallery.exe")
            window = ui.Window(app)
            try:
                window.update_autostart()
                with patch.object(ui, "message", side_effect=[7, 6]):
                    window.command(ui.AUTOSTART, 0)
                    self.assertIsNone(app.request)
                    window.command(ui.AUTOSTART, 0)
                self.assertEqual(app.request[0], "install")
                self.assertTrue(app.request[1]["autostart"])
                self.assertTrue(window.closed)
            finally:
                if not window.closed:
                    ui.destroy(window.hwnd)
                app.close()

    def test_service_window_close_vs_stop(self):
        import desktop as ui
        for action in ("close", "stop", "remove"):
            with self.subTest(action=action), patch.object(main.boot, "control") as control:
                manager = main.ServiceManager({**DEFAULTS, "screenshot_folder": "pictures"}, "gallery.exe")
                window = ui.Window(manager)
                try:
                    window.update_autostart()
                    window.render()
                    self.assertEqual(ui.send(ui.get_item(window.hwnd, ui.AUTOSTART), 0xF0, 0, 0), 1)
                    if action == "remove":
                        with patch.object(ui, "message", return_value=6):
                            window.command(ui.AUTOSTART, 0)
                        self.assertEqual(manager.request[0], "remove")
                        self.assertFalse(manager.request[1]["autostart"])
                    elif action == "stop":
                        ui.send(ui.get_item(window.hwnd, ui.QUIT), 0xF5, 0, 0)
                    else:
                        ui.send(window.hwnd, 0x10, 0, 0)
                    self.assertTrue(window.closed)
                    if action == "stop":
                        control.assert_called_once_with(False)
                    else:
                        control.assert_not_called()
                finally:
                    if not window.closed:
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
