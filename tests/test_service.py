"""No service registration, system ACL or registry changes during these tests."""
import http.client
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, call, patch

from test_gallery import DEFAULTS, FIXTURES, main
import boot
import service
import setup_service as setup


class BootTests(unittest.TestCase):
    def test_stop_1061_waits_for_stopped_without_duplicate_commands(self):
        failure = boot.SystemToolError("sc.exe", 1061, "ControlService failed")
        states = [boot.RUNNING, boot.STOP_PENDING, boot.STOP_PENDING, boot.STOPPED]
        with (patch.object(boot, "service_state", side_effect=states) as query,
              patch.object(boot, "system_tool", side_effect=failure) as command,
              patch.object(boot.time, "sleep")):
            boot.control(False)
            command.assert_called_once_with("sc.exe", "stop", boot.NAME)
            self.assertEqual(query.call_count, 4)

    def test_control_rechecks_windows_status_after_racing_start_or_stop(self):
        for start, code in ((False, 1061), (False, 1062), (True, 1056)):
            states = [boot.STOPPED, boot.RUNNING] if start else [boot.RUNNING, boot.STOPPED]
            with (self.subTest(code=code), patch.object(boot, "service_state", side_effect=states),
                  patch.object(boot, "system_tool", side_effect=boot.SystemToolError("sc.exe", code, "")) as cmd,
                  patch.object(boot.time, "sleep")):
                boot.control(start)
                self.assertEqual(cmd.call_count, 1)

    def test_stop_1061_retries_only_when_still_running(self):
        states = [boot.RUNNING, boot.RUNNING, boot.STOP_PENDING, boot.STOPPED]
        results = [boot.SystemToolError("sc.exe", 1061, ""), "OK"]
        with (patch.object(boot, "service_state", side_effect=states),
              patch.object(boot, "system_tool", side_effect=results) as cmd,
              patch.object(boot.time, "sleep")):
            boot.control(False)
            self.assertEqual(cmd.call_count, 2)

    def test_stop_errors_are_bounded_and_access_denied_is_not_retried(self):
        for code, kind, calls in ((1061, boot.ServiceTransitionError, 3), (5, boot.SystemToolError, 1)):
            with (self.subTest(code=code), patch.object(boot, "service_state", return_value=boot.RUNNING),
                  patch.object(boot, "system_tool", side_effect=boot.SystemToolError("sc.exe", code, "")) as cmd,
                  patch.object(boot.time, "sleep")):
                with self.assertRaises(kind):
                    boot.control(False)
                self.assertEqual(cmd.call_count, calls)

    def test_pending_stop_times_out_without_sending_stop_again(self):
        with (patch.object(boot, "service_state", return_value=boot.STOP_PENDING),
              patch.object(boot, "system_tool") as cmd,
              patch.object(boot.time, "monotonic", side_effect=[0, 1, 26]),
              patch.object(boot.time, "sleep")):
            with self.assertRaises(boot.ServiceTransitionError):
                boot.control(False)
            cmd.assert_not_called()

    def test_manager_rechecks_transition_before_showing_warning(self):
        for final in (boot.STOPPED, boot.STOP_PENDING):
            with (self.subTest(final=final), patch.object(boot, "service_state", return_value=final),
                  patch.object(boot, "start_type", return_value=boot.AUTO),
                  patch.object(boot, "control", side_effect=boot.ServiceTransitionError("waiting"))):
                manager = main.ServiceManager(dict(DEFAULTS), "gallery.exe")
                manager.busy = "stop"
                manager._operate("stop", {})
                self.assertEqual(manager.poll(), "" if final == boot.STOPPED else "waiting")
                self.assertEqual(manager.state, final)
                self.assertTrue(manager.autostart)
                self.assertFalse(manager.busy)

    def test_manual_install_and_startup_mode_are_independent(self):
        with patch.object(setup, "sc", return_value="D:(A;;CC;;;AU)") as sc:
            setup.register(Path("app"), "S-1-5-21-123", False)
            self.assertIn("demand", sc.call_args_list[0].args)
        old = {"owner": "sid", "config": {**DEFAULTS, "screenshot_folder": "photos"}}
        with (patch.object(setup, "check_installation", return_value=old),
              patch.object(boot, "start_type", return_value=boot.AUTO),
              patch.object(setup, "sc") as sc, patch.object(setup, "write_record") as write,
              patch.object(boot, "control") as control):
            setup.set_startup("base", "sid", False)
            sc.assert_called_once_with("config", boot.NAME, "start=", "demand")
            self.assertEqual(write.call_args.args[1]["config"], {**old["config"], "autostart": False})
            control.assert_not_called()
            write.side_effect = PermissionError()
            with self.assertRaises(PermissionError):
                setup.set_startup("base", "sid", False)
            self.assertEqual(sc.call_args, call("config", boot.NAME, "start=", "auto"))

    def test_stopped_service_stays_stopped_on_folder_change(self):
        with (patch.object(setup, "check_installation"), patch.object(setup, "write_record"),
              patch.object(boot, "service_state", return_value=boot.STOPPED),
              patch.object(boot, "control"), patch.object(setup, "start") as start):
            setup.update(Path("base"), {"owner": "sid"}, False)
            start.assert_not_called()

    def test_control_errors_leave_manager_usable(self):
        with (patch.object(boot, "service_state", return_value=boot.STOPPED),
              patch.object(boot, "start_type", return_value=boot.MANUAL),
              patch.object(boot, "control", side_effect=OSError("start failed")),
              patch.object(boot, "configure", side_effect=PermissionError("denied"))):
            manager = main.ServiceManager(dict(DEFAULTS), "gallery.exe")
            manager.start()
            for action, detail in (("start", "start failed"), ("startup", "denied")):
                manager.operate(action)
                deadline = time.monotonic() + 2
                while manager.busy and time.monotonic() < deadline:
                    error = manager.poll()
                    time.sleep(0.01)
                self.assertFalse(manager.busy)
                self.assertIn(detail, error)
                self.assertEqual(manager.state, boot.STOPPED)
                self.assertFalse(manager.autostart)

    def test_install_failure_or_uac_cancel_revokes_grant(self):
        config = {**DEFAULTS, "screenshot_folder": "screenshots"}
        with (patch.object(boot, "folder_access") as acl, patch.object(boot, "installed", return_value=None),
              patch.object(boot, "configure", side_effect=[False, PermissionError()]), patch.object(main, "save") as save):
            self.assertFalse(main.configure_service("exe", "install", config, "config"))
            with self.assertRaises(PermissionError):
                main.configure_service("exe", "install", config, "config")
            self.assertEqual(acl.call_args_list, [call("screenshots", True), call("screenshots", False)] * 2)
            save.assert_not_called()

    def test_change_then_disable(self):
        old = {"config": {**DEFAULTS, "screenshot_folder": "a"}}
        new = {**DEFAULTS, "screenshot_folder": "b"}
        with (patch.object(boot, "folder_access") as acl,
              patch.object(boot, "installed", side_effect=[old, {"config": new}]),
              patch.object(boot, "configure", return_value=True), patch.object(main, "save") as save):
            main.configure_service("exe", "change", new, "config")
            main.configure_service("exe", "remove", {**new, "autostart": False}, "config")
            self.assertEqual(acl.call_args_list, [call("b", True), call("a", False), call("b", False)])
            self.assertFalse(save.call_args.args[1]["autostart"])

    def test_service_registration_uses_local_low_privilege_runtime_and_auto(self):
        with patch.object(setup, "sc", return_value="D:(A;;CC;;;AU)S:(AU;FA;CC;;;WD)") as sc:
            setup.register(Path("Program Files") / "SnipGallery", "S-1-5-21-123")
            args = sc.call_args_list[0].args
            self.assertEqual(args[0], "create")
            self.assertIn("auto", args)
            self.assertIn(r"NT AUTHORITY\LocalService", args)
            self.assertTrue(args[3].startswith('"'))
            self.assertIn("service.py", args[3])
            self.assertIn("sidtype", sc.call_args_list[1].args)
            self.assertIn(";;;S-1-5-21-123)S:", sc.call_args.args[-1])

    def test_install_registers_without_starting_or_stopping(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(boot, "service_state", return_value=None),
              patch.object(boot, "control") as control, patch.object(boot, "permissions"),
              patch.object(setup, "register") as register, patch.object(setup, "start") as start):
            base = Path(tmp) / "app"
            source = Path(tmp) / "source"
            source.mkdir()
            with patch.object(boot, "ROOT", source):
                setup.install(base, {"owner": "sid", "config": DEFAULTS})
            register.assert_called_once_with(base, "sid", True)
            control.assert_not_called()
            start.assert_not_called()
            self.assertTrue((base / "service.json").exists())
            with self.assertRaises(FileExistsError):
                setup.install(base, {})
            self.assertTrue(base.exists())

    def test_setup_rolls_back_on_registration_failure(self):
        with (tempfile.TemporaryDirectory() as tmp, patch.object(boot, "service_state", return_value=None),
              patch.object(boot, "permissions"), patch.object(boot, "control") as control,
              patch.object(setup, "sc", side_effect=["", OSError("sidtype failed"), ""]) as sc):
            base = Path(tmp) / "app"
            source = Path(tmp) / "source"
            source.mkdir()
            with patch.object(boot, "ROOT", source), self.assertRaisesRegex(OSError, "sidtype failed"):
                setup.install(base, {"owner": "sid", "config": DEFAULTS})
            self.assertFalse(base.exists())
            self.assertEqual(sc.call_args, call("delete", boot.NAME))
            control.assert_not_called()

    def test_change_restores_previous_service_on_error(self):
        old = {"owner": "sid", "config": DEFAULTS}
        with (tempfile.TemporaryDirectory() as tmp, patch.object(boot, "service_state", return_value=boot.RUNNING),
              patch.object(boot, "control"), patch.object(setup, "check_installation", return_value=old),
              patch.object(setup, "start", side_effect=[OSError(), None]) as start):
            with self.assertRaises(OSError):
                setup.update(Path(tmp), {"owner": "sid", "config": {}}, False)
            self.assertEqual(start.call_count, 2)
            self.assertEqual(json.loads((Path(tmp) / "service.json").read_text("utf8")), old)

    def test_disk_delayed_no_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(main, "GalleryServer") as server:
            stop = threading.Event()
            service.serve({**DEFAULTS, "screenshot_folder": str(Path(tmp) / "missing")}, Path(tmp), stop, stop.set)
            server.assert_not_called()
            self.assertIn("error", json.loads((Path(tmp) / "status.json").read_text("utf8")))

    def test_service_upload_manager_and_clean_stop_on_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "pictures"
            folder.mkdir()
            config = {**DEFAULTS, "screenshot_folder": str(folder.resolve()), "scan_interval": 0.2}
            ready, stop = threading.Event(), threading.Event()
            servers = []
            real = main.GalleryServer

            def local_server(addr, *args):
                servers.append(real(("127.0.0.1", 0), *args))
                return servers[-1]

            with (patch.object(main, "GalleryServer", side_effect=local_server),
                  patch.object(main.windows, "discover_network", return_value={"adapters": []}),
                  patch.object(boot, "home", return_value=Path(tmp)),
                  patch.object(boot, "start_type", return_value=boot.AUTO),
                  patch.object(boot, "service_state", return_value=boot.RUNNING)):
                state = Path(tmp) / "state"
                state.mkdir()
                thread = threading.Thread(target=service.serve, args=(config, state, stop, ready.set), daemon=True)
                thread.start()
                try:
                    self.assertTrue(ready.wait(5))
                    manager = main.ServiceManager(config, "SnipGallery.exe")
                    manager.start()
                    self.assertTrue(manager.serving)
                    manager.close()
                    self.assertEqual(len(servers), 1)
                    c = http.client.HTTPConnection(*servers[0].server_address, timeout=5)
                    data = (FIXTURES / "baseline.jpg").read_bytes()
                    c.request("POST", "/api/upload", data, {"X-SnipGallery-Upload": "1"})
                    response = c.getresponse()
                    self.assertEqual(response.status, 201)
                    response.read()
                    c.close()
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline and not manager.details()[0]:
                        time.sleep(0.1)
                        manager.poll()
                    self.assertEqual(manager.details()[0], 1)
                    self.assertEqual(next(folder.iterdir()).read_bytes(), data)
                finally:
                    stop.set()
                    thread.join(10)
                self.assertFalse(thread.is_alive())
                self.assertEqual(servers[0].fileno(), -1)

    @unittest.skipUnless(os.name == "nt", "Windows SCM")
    def test_native_dispatch_callbacks(self):
        api = Mock()
        states = []

        def dispatcher(table):
            self.assertEqual(table[0].name, boot.NAME)
            table[0].main(0, None)
            return 1

        def run(config, folder, stop, ready):
            ready()
            api.RegisterServiceCtrlHandlerW.call_args.args[1](1)
            self.assertTrue(stop.is_set())

        api.StartServiceCtrlDispatcherW.side_effect = dispatcher
        api.SetServiceStatus.side_effect = lambda handle, status: states.append(status[1]) or 1
        with (tempfile.TemporaryDirectory() as tmp, patch.object(boot, "home", return_value=Path(tmp)),
              patch.object(service.c, "WinDLL", return_value=api), patch.object(service, "serve", side_effect=run)):
            setup.write_record(Path(tmp), {"config": DEFAULTS})
            service.dispatch()
        self.assertEqual(states, [boot.START_PENDING, boot.RUNNING, boot.STOP_PENDING, boot.STOPPED])

    @unittest.skipUnless(os.name == "nt", "Windows local volumes")
    def test_reject_network_paths_and_drive_roots(self):
        for path in ("C:\\", r"\\nas\share\pictures", r"relative\folder"):
            with self.assertRaises(ValueError):
                boot.local_folder(path)
