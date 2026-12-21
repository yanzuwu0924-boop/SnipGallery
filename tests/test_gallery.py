import ctypes
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
import shutil
import socket
import struct
import sys
import tempfile
import threading
import time
import unittest
import zlib
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from config import DEFAULTS, load, save, validate, ensure_folder
from images import Catalog, inspect_image, safe_read, fingerprint
from network import NetworkInfo, candidates
from server import GalleryServer, Handler
import main
import windows

FIXTURES = Path(__file__).parent / "fixtures"
_REAL_SCANDIR = os.scandir
_REAL_LSTAT = Path.lstat
_REAL_FSTAT = os.fstat


def windows_stat_result(s, by_handle=False):
    """Model CPython #157671: matching birthtime, differing stat/fstat ctime."""
    values = {key: getattr(s, key, 0) for key in
              ("st_mode", "st_dev", "st_ino", "st_nlink", "st_size", "st_mtime_ns", "st_file_attributes")}
    birth = getattr(s, "st_birthtime_ns", s.st_ctime_ns)
    return SimpleNamespace(**values, st_birthtime_ns=birth,
                           st_ctime_ns=birth + (100_000_000 if by_handle else 0))


@contextmanager
def windows_stat_times():
    def path_stat(path, *args, **kwargs):
        return windows_stat_result(_REAL_LSTAT(path, *args, **kwargs))
    with patch.object(Path, "lstat", new=path_stat), patch("images.os.fstat",
            side_effect=lambda fd: windows_stat_result(_REAL_FSTAT(fd), by_handle=True)):
        yield


@contextmanager
def windows_cached_scandir(folder):
    """Reproduce documented Windows DirEntry.stat zero identity/link fields."""
    with _REAL_SCANDIR(folder) as children:
        result = []
        for child in children:
            native = child.stat(follow_symlinks=False)
            cached = SimpleNamespace(**{field: getattr(native, field, 0) for field in
                ("st_mode", "st_size", "st_mtime_ns", "st_ctime_ns", "st_file_attributes")},
                st_ino=0, st_dev=0, st_nlink=0)
            result.append(SimpleNamespace(name=child.name, path=child.path,
                                          stat=lambda *, follow_symlinks=True, s=cached: s))
        yield iter(result)


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xffffffff)


def png(color=b"\xff\x00\x00", width=1, height=1):
    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = (b"\x00" + color * width) * height
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


def row(ip="10.23.40.5", **kw):
    return {"ip": ip, "prefix": 24, "status": "Up", "state": "Preferred", "guid": "wifi-guid",
            "alias": "Wi-Fi", "description": "Wireless Adapter", "physical": True,
            "gateway": True, "metric": 20, "profile": "Private", **kw}


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
    def tearDown(self):
        self.temp.cleanup()
    def test_missing_config_has_no_fixed_path(self):
        self.assertEqual(load(self.root / "new.json")["screenshot_folder"], "")
    def test_unicode_config_atomic_roundtrip(self):
        path = self.root / "配置" / "config.json"
        conf = {**DEFAULTS, "screenshot_folder": str(self.root / "截图 空格")}
        save(path, conf)
        self.assertEqual(load(path), conf)
        self.assertEqual(list(path.parent.glob("*.tmp")), [])
    def test_port_is_fixed(self):
        with self.assertRaises(ValueError): validate({"port": 8766})
    def test_invalid_ranges_and_types(self):
        for config in [{"max_images": 0}, {"max_images": 2.5}, {"scan_interval": float("nan")},
                       {"scan_interval": True}, {"screenshot_folder": 3}, {"max_image_mb": 999},
                       {"show_all_images": "true"}, {"show_all_images": 1}, {"autostart": "false"}, []]:
            with self.subTest(config=config), self.assertRaises(ValueError): validate(config)
    def test_existing_config_migrates_to_all_images(self):
        path = self.root / "config.json"
        path.write_text(json.dumps({"screenshot_folder": str(self.root), "max_images": 200}))
        conf = load(path)
        self.assertIs(conf["show_all_images"], True)
        self.assertIs(conf["autostart"], True)
        self.assertEqual(conf["screenshot_folder"], str(self.root))
        save(path, conf)
        self.assertIs(load(path)["show_all_images"], True)
        self.assertIs(validate({"show_all_images": False})["show_all_images"], False)
    def test_missing_directory_reprompts_without_writing(self):
        conf = dict(DEFAULTS)
        choices = iter([str(self.root / "missing"), str(self.root)])
        self.assertTrue(ensure_folder(conf, lambda: next(choices), lambda _: None))
        self.assertEqual(conf["screenshot_folder"], str(self.root.resolve()))
        self.assertEqual(list(self.root.iterdir()), [])
    def test_existing_folder_does_not_prompt(self):
        conf = {**DEFAULTS, "screenshot_folder": str(self.root)}
        self.assertTrue(ensure_folder(conf, lambda: self.fail("unexpected picker")))
    def test_cancel_folder(self):
        self.assertFalse(ensure_folder(dict(DEFAULTS), lambda: None, lambda _: None))
    def test_first_run_opens_picker_without_error_message(self):
        report = Mock()
        config = dict(DEFAULTS)
        self.assertTrue(ensure_folder(config, lambda: str(self.root), report))
        report.assert_not_called()


class FolderPickerRegressionTests(unittest.TestCase):
    """Exercise real ctypes structure construction with mocked Win32 calls.

    These run on Linux and Windows, but do not certify actual native GUI display.
    """
    def setUp(self):
        self.shell, self.ole = Mock(), Mock()
        self.ole.CoInitializeEx.return_value = 0
        self.shell.SHBrowseForFolderW.return_value = 123
        self.shell.SHGetPathFromIDListEx.return_value = 1
        self.loader = patch.object(ctypes, "WinDLL", create=True,
                                  side_effect=lambda name, **kw: self.shell if name == "shell32" else self.ole)
        self.loader.start()
        self.addCleanup(self.loader.stop)

    def test_writable_display_buffer_and_unicode_folder(self):
        selected = "截图 空格目录"
        def browse(pointer):
            info = ctypes.cast(pointer, ctypes.POINTER(windows._BrowseInfo)).contents
            self.assertIn("Snipaste", info.lpszTitle)
            address = ctypes.c_void_p.from_address(
                ctypes.addressof(info) + windows._BrowseInfo.pszDisplayName.offset).value
            self.assertTrue(address)
            # Write to the real caller-owned output buffer through its pointer.
            output = ctypes.cast(address, ctypes.POINTER(ctypes.c_wchar))
            output[0], output[1] = "测", "\0"
            self.assertEqual(info.pszDisplayName, "测")
            return 123
        def get_path(pidl, buffer, capacity, flags):
            self.assertEqual(pidl, 123)
            self.assertGreater(capacity, len(selected))
            buffer.value = selected
            return 1
        self.shell.SHBrowseForFolderW.side_effect = browse
        self.shell.SHGetPathFromIDListEx.side_effect = get_path
        self.assertEqual(windows._pick_folder_native(), selected)
        self.ole.CoTaskMemFree.assert_called_once_with(123)
        self.ole.CoUninitialize.assert_called_once_with()
        self.assertIsNone(self.ole.CoTaskMemFree.restype)
        self.assertIsNone(self.ole.CoUninitialize.restype)

    def test_cancel_releases_com_without_freeing_null_pidl(self):
        self.shell.SHBrowseForFolderW.return_value = None
        self.assertIsNone(windows._pick_folder_native())
        self.ole.CoTaskMemFree.assert_not_called()
        self.ole.CoUninitialize.assert_called_once_with()

    def test_path_failure_still_frees_pidl_and_com(self):
        self.shell.SHGetPathFromIDListEx.return_value = 0
        with self.assertRaises(OSError): windows._pick_folder_native()
        self.ole.CoTaskMemFree.assert_called_once_with(123)
        self.ole.CoUninitialize.assert_called_once_with()

    def test_failed_com_initialization_does_not_open_or_uninitialize(self):
        self.ole.CoInitializeEx.return_value = -2147417850
        with self.assertRaises(OSError): windows._pick_folder_native()
        self.shell.SHBrowseForFolderW.assert_not_called()
        self.ole.CoUninitialize.assert_not_called()

    def test_native_failure_falls_back_to_validated_manual_folder(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp) / "截图 空格"; folder.mkdir()
            config = dict(DEFAULTS)
            with patch.object(windows, "_pick_folder_native", side_effect=TypeError("incompatible types")), \
                 patch("builtins.input", return_value='"' + str(folder) + '"'), patch("builtins.print"):
                self.assertTrue(ensure_folder(config, windows.pick_folder, lambda _: None))
            self.assertEqual(config["screenshot_folder"], str(folder.resolve()))

    def test_fallback_cancel(self):
        with patch.object(windows, "_pick_folder_native", side_effect=OSError("dialog unavailable")), \
             patch("builtins.input", return_value=""), patch("builtins.print"):
            self.assertIsNone(windows.pick_folder())


class ImageTests(unittest.TestCase):
    def test_valid_png(self):
        self.assertEqual(inspect_image(png(width=12, height=7), ".png"), ("image/png", 12, 7))
    def test_incomplete_png_every_cut(self):
        data = png()
        for length in range(len(data)):
            with self.subTest(length=length), self.assertRaises(ValueError): inspect_image(data[:length], ".png")
    def test_crc_corruption(self):
        data = bytearray(png()); data[-5] ^= 1
        with self.assertRaises(ValueError): inspect_image(bytes(data), ".png")
    def test_png_requires_complete_compressed_stream(self):
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        data += chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00")[:-2]) + chunk(b"IEND", b"")
        with self.assertRaises(ValueError): inspect_image(data, ".png")
    def test_png_decompression_limit(self):
        data = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
        data += chunk(b"IDAT", zlib.compress(b"X" * 100000)) + chunk(b"IEND", b"")
        with self.assertRaises(ValueError): inspect_image(data, ".png")
    def test_disguised_extension_rejected(self):
        for ext in (".jpg", ".webp", ".svg"):
            with self.subTest(ext=ext), self.assertRaises(ValueError): inspect_image(png(), ext)
    def test_real_format_fixtures(self):
        for f in FIXTURES.iterdir():
            with self.subTest(f=f.name):
                mime, w, h = inspect_image(f.read_bytes(), f.suffix.lower())
                self.assertTrue(mime.startswith("image/")); self.assertEqual((w, h), (96, 64))
    def test_truncated_jpeg_and_webp(self):
        for f in FIXTURES.iterdir():
            if f.suffix in (".jpg", ".jpeg", ".webp"):
                data = f.read_bytes()
                for cut in (1, 10, len(data)//2):
                    with self.subTest(file=f.name, cut=cut), self.assertRaises(ValueError): inspect_image(data[:-cut], f.suffix)


class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / "截图"
        self.folder.mkdir()
        self.catalog = Catalog(self.folder)
    def tearDown(self):
        self.catalog.close(); self.temp.cleanup()
    def stable(self):
        self.catalog.scan(now=10); self.catalog.scan(now=11)
    def test_settle_and_read_only_original(self):
        path = self.folder / "中文 空格.PNG"; path.write_bytes(png())
        original = fingerprint(path.stat())
        self.catalog.scan(now=10)
        self.assertEqual(len(self.catalog.snapshot()["images"]), 0)
        self.catalog.scan(now=11)
        images = self.catalog.snapshot()["images"]
        self.assertEqual(len(images), 1)
        self.assertNotIn("name", images[0]); self.assertNotIn(str(path), json.dumps(images))
        _, data = self.catalog.read(images[0]["id"])
        self.assertEqual(data, png()); self.assertEqual(fingerprint(path.stat()), original)
    def test_partial_then_completed_png(self):
        path = self.folder / "new.png"; path.write_bytes(png()[:-12]); self.stable()
        self.assertEqual(len(self.catalog.entries), 0)
        path.write_bytes(png()); self.catalog.scan(now=12)
        self.assertEqual(len(self.catalog.entries), 0)
        self.catalog.scan(now=13); self.assertEqual(len(self.catalog.entries), 1)
    def test_deletion_updates_catalog(self):
        path = self.folder / "new.png"; path.write_bytes(png()); self.stable()
        version = self.catalog.version; path.unlink(); self.catalog.scan(now=12)
        self.assertEqual(len(self.catalog.entries), 0); self.assertGreater(self.catalog.version, version)
    def test_changed_file_gets_new_id_and_waits(self):
        path = self.folder / "new.png"; path.write_bytes(png()); self.stable()
        old = next(iter(self.catalog.entries)); path.write_bytes(png(b"\x00\xff\x00"))
        self.catalog.scan(now=12); self.assertEqual(len(self.catalog.entries), 0)
        self.catalog.scan(now=13); self.assertNotEqual(next(iter(self.catalog.entries)), old)
    def test_newest_first_and_maximum_no_deletion(self):
        self.catalog.maximum = 2
        for i in range(4):
            path = self.folder / f"{i}.png"; path.write_bytes(png()); os.utime(path, (100+i, 100+i))
        self.stable()
        self.assertEqual([e.path.name for e in self.catalog.entries.values()], ["3.png", "2.png"])
        self.assertEqual(len(list(self.folder.iterdir())), 4)
    def test_all_images_includes_more_than_200_and_old_files(self):
        for i in range(205):
            path = self.folder / f"{i:03}.png"
            path.write_bytes(png())
            os.utime(path, (100+i, 100+i))
        self.stable()
        self.assertEqual(len(self.catalog.entries), 205)
        self.assertEqual(self.catalog.snapshot()["max_images"], 0)
        self.assertEqual([e.path.name for e in self.catalog.entries.values()],
                         [f"{i:03}.png" for i in reversed(range(205))])
        oldest = list(self.catalog.entries.values())[-1]
        self.assertEqual(self.catalog.read(oldest.id)[1], png())
        (self.folder / "000.png").unlink(); self.catalog.scan(now=12)
        self.assertEqual(len(self.catalog.entries), 204)
    def test_windows_ctime_difference_does_not_hide_png(self):
        path = self.folder / "normal.png"; path.write_bytes(png())
        with windows_stat_times(), patch("images.os.scandir", side_effect=windows_cached_scandir):
            self.stable()
            self.assertEqual(len(self.catalog.entries), 1)
            self.assertEqual(self.catalog.skipped, 0)
            self.assertEqual(self.catalog.read(next(iter(self.catalog.entries)))[1], png())
    def test_real_identity_and_content_attribute_mismatches_still_rejected(self):
        path = self.folder / "normal.png"; path.write_bytes(png())
        expected = fingerprint(windows_stat_result(path.lstat()))
        for field in ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_birthtime_ns"):
            result = windows_stat_result(path.lstat(), by_handle=True)
            setattr(result, field, getattr(result, field) + 1)
            with self.subTest(field=field), windows_stat_times(), \
                    patch("images.os.fstat", return_value=result), \
                    self.assertRaisesRegex(ValueError, "file replaced while opening"):
                safe_read(self.folder, path, expected, 1024)
    def test_change_during_read_is_rejected_with_specific_field(self):
        path = self.folder / "normal.png"; path.write_bytes(png())
        before = windows_stat_result(path.lstat(), by_handle=True)
        after = SimpleNamespace(**vars(before)); after.st_mtime_ns += 1
        with windows_stat_times(), patch("images.os.fstat", side_effect=[before, after]), \
                self.assertRaisesRegex(ValueError, "file changed while reading.*mtime_ns"):
            safe_read(self.folder, path, fingerprint(before), 1024)
    def test_nonrecursive(self):
        sub = self.folder / "sub"; sub.mkdir(); (sub / "hidden.png").write_bytes(png())
        (self.folder / "secret.txt").write_text("secret"); self.stable()
        self.assertEqual(len(self.catalog.entries), 0)
    def test_symlink_and_hardlink_blocked(self):
        source = self.root / "outside.png"; source.write_bytes(png())
        try: (self.folder / "symlink.png").symlink_to(source)
        except OSError: pass  # Windows symlinks need developer mode; hardlink still tested.
        os.link(source, self.folder / "hardlink.png"); self.stable()
        self.assertEqual(len(self.catalog.entries), 0)
    def test_replaced_file_not_served_from_old_id(self):
        path = self.folder / "new.png"; path.write_bytes(png()); self.stable()
        identity = next(iter(self.catalog.entries)); path.unlink(); path.write_bytes(png(b"\x00\xff\x00"))
        with self.assertRaises((OSError, ValueError)): self.catalog.read(identity)
    def test_missing_directory_recovers(self):
        self.folder.rmdir(); self.catalog.scan(now=10)
        self.assertTrue(self.catalog.error)
        self.folder.mkdir(); (self.folder / "new.png").write_bytes(png())
        self.catalog.scan(now=11); self.catalog.scan(now=12)
        self.assertFalse(self.catalog.error); self.assertEqual(len(self.catalog.entries), 1)
    def test_size_limit(self):
        self.catalog.limit = 10; (self.folder / "large.png").write_bytes(png()); self.stable()
        self.assertEqual(len(self.catalog.entries), 0)
    def test_external_path_rejected(self):
        path = self.root / "outside.png"; path.write_bytes(png())
        with self.assertRaises(ValueError): safe_read(self.folder, path, fingerprint(path.stat()), 1024)
    def test_windows_cached_zero_fields_do_not_hide_regular_png(self):
        path = self.folder / "normal.png"; path.write_bytes(png())
        with patch("images.os.scandir", side_effect=windows_cached_scandir):
            self.stable()
        self.assertEqual(len(self.catalog.entries), 1)
        self.assertEqual(self.catalog.skipped, 0)
        self.assertEqual(self.catalog.read(next(iter(self.catalog.entries)))[1], png())
    def test_windows_cached_zero_fields_do_not_allow_real_hardlinks(self):
        source = self.root / "outside.png"; source.write_bytes(png())
        os.link(source, self.folder / "hardlink.png")
        with patch("images.os.scandir", side_effect=windows_cached_scandir):
            self.stable()
        self.assertEqual(len(self.catalog.entries), 0)
        self.assertEqual(self.catalog.snapshot()["skip_reasons"], {"链接或特殊文件": 1})
    def test_diagnostics_distinguish_failures_without_exposing_names_to_web(self):
        self.catalog.limit = 1024
        (self.folder / "private-empty.png").write_bytes(b"")
        (self.folder / "private-large.png").write_bytes(b"x" * 1025)
        (self.folder / "private-broken.png").write_bytes(b"not PNG")
        (self.folder / "normal.png").write_bytes(png())
        self.stable()
        state = self.catalog.snapshot()
        self.assertEqual(len(state["images"]), 1)
        self.assertEqual(state["skipped"], 3)
        self.assertEqual(state["skip_reasons"], {
            "文件尚无内容": 1, "超过单张图片大小限制": 1, "图片格式或完整性校验未通过": 1})
        self.assertNotIn("private-", json.dumps(state))
        self.assertNotIn(str(self.folder), json.dumps(state))
        details = self.catalog.diagnostics()
        self.assertEqual(len(details["files"]), 3)
        self.assertIn("private-broken.png", [d["file"] for d in details["files"]])
        self.catalog.scan(now=12)
        self.assertEqual(self.catalog.snapshot(), state)  # cached invalid files keep their reason
    def test_unreadable_file_reports_read_failure_locally(self):
        path = self.folder / "private-denied.png"; path.write_bytes(png())
        native_lstat = Path.lstat
        def lstat(value, *args, **kwargs):
            if value == path: raise PermissionError("private-denied.png cannot be opened")
            return native_lstat(value, *args, **kwargs)
        with patch.object(Path, "lstat", new=lstat):
            self.stable()
        state = self.catalog.snapshot()
        self.assertEqual(state["skip_reasons"], {"无法读取，请检查权限或文件占用": 1})
        self.assertNotIn("private-denied", json.dumps(state))
        self.assertIn("cannot be opened", self.catalog.diagnostics()["files"][0]["reason"])


class StartupNetworkTests(unittest.TestCase):
    wifi = row()
    wired = row("192.168.1.8", guid="wired", alias="Ethernet", metric=30)

    def run_app(self, adapters, *, action=None, error=None):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            save(path, {**DEFAULTS, "screenshot_folder": folder})
            with (patch.object(windows, "discover_network", return_value={"adapters": adapters},
                               side_effect=error) as discover,
                  patch.object(main, "GalleryServer") as server,
                  patch("builtins.input", side_effect=AssertionError)):
                app = main.GalleryApp(load(path), path)
                try:
                    app.start()
                    self.assertTrue(app.serving)
                    def wait_for_probe():
                        deadline = time.monotonic() + 3
                        while app.busy:
                            self.assertLess(time.monotonic(), deadline)
                            app.poll()
                            time.sleep(0.005)
                        self.assertTrue(app.serving)
                    wait_for_probe()
                    if action:
                        app.probe(action)
                        wait_for_probe()
                finally:
                    app.close()
                server.return_value.close.assert_called_once()
                self.assertEqual(discover.call_count, 2 if action else 1)
                discover.assert_called_with()
                return app.network.public()["urls"]

    def test_detection_failure_does_not_block_gallery(self):
        self.assertEqual(self.run_app([], error=RuntimeError("offline")), [])

    def test_periodic_detection_only_refreshes_addresses(self):
        self.assertEqual(self.run_app([self.wifi], action="periodic"), ["http://10.23.40.5:8765"])

    def test_multiple_adapters_start_and_refresh_without_input(self):
        self.assertEqual(self.run_app([self.wired, self.wifi], action="refresh"),
                         ["http://10.23.40.5:8765", "http://192.168.1.8:8765"])

    def test_old_preference_is_ignored_without_losing_folder(self):
        config = validate({"screenshot_folder": "pictures", "preferred_adapter": "wired"})
        self.assertNotIn("preferred_adapter", config)
        self.assertEqual(config["screenshot_folder"], "pictures")

    def test_no_recommendation_still_starts(self):
        for adapters in ([], [row(physical=False, alias="VPN")]):
            self.assertEqual(self.run_app(adapters), [])

    def test_duplicate_addresses_are_not_repeated(self):
        self.assertEqual(self.run_app([self.wifi, row(alias="Ethernet")]), ["http://10.23.40.5:8765"])


class NetworkTests(unittest.TestCase):
    def test_private_network_first_even_with_higher_metric(self):
        rows = [row("10.24.1.2", profile="Public", metric=1), row()]
        self.assertEqual([x.ip for x in candidates(rows)], ["10.23.40.5", "10.24.1.2"])
    def test_disconnected_and_nonpreferred_excluded(self):
        self.assertEqual(candidates([row(status="Disconnected"), row(state="Tentative")]), [])
    def test_invalid_public_linklocal_loopback_excluded(self):
        for ip in ("0.0.0.0", "127.0.0.1", "169.254.1.2", "8.8.8.8", "224.1.1.1", "not-ip"):
            with self.subTest(ip=ip): self.assertEqual(candidates([row(ip)]), [])
    def test_broad_prefix_rejected(self):
        self.assertEqual(candidates([row(prefix=0)]), [])
    def test_public_profile_address_still_detected(self):
        self.assertTrue(candidates([row(profile="Public")]))
    def test_virtual_addresses_not_advertised(self):
        self.assertEqual(candidates([row(alias="VPN Adapter"), row(physical=False)]), [])
    def test_network_prefix_remains_dynamic(self):
        c = candidates([row(prefix=23)])[0]
        self.assertEqual(str(c.subnet), "10.23.40.0/23")
    def test_new_address_updates_recommended_url(self):
        network = NetworkInfo(); network.update(candidates([row()]))
        network.update(candidates([row("172.22.8.4")]))
        self.assertEqual(network.public()["urls"], ["http://172.22.8.4:8765"])
    def test_address_hints_only(self):
        network = NetworkInfo()
        network.update(candidates([row()]), "available")
        self.assertEqual(network.public(), {"urls": ["http://10.23.40.5:8765"],
                                           "address_detected": True, "message": "available"})
    def test_failed_discovery_preserves_address_without_expiry(self):
        network = NetworkInfo(); c = candidates([row()])[0]; network.update([c])
        network.discovery_failed()
        self.assertEqual(network.public()["urls"], [c.url])
        self.assertIn("上次检测", network.public()["message"])
    def test_public_profile_does_not_hide_address(self):
        network = NetworkInfo(); c = candidates([row(profile="Public")])[0]
        network.update([c])
        self.assertEqual(network.public()["urls"], [c.url])
    def test_no_adapters_clears_stale_address_and_recovers(self):
        network = NetworkInfo(); c = candidates([row()])[0]
        network.update([c]); network.update([])
        self.assertEqual(network.public()["urls"], [])
        network.update([c])
        self.assertEqual(network.public()["urls"], [c.url])


class HTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.folder = Path(self.temp.name)
        self.path = self.folder / "private-name.png"; self.path.write_bytes(png())
        self.original = fingerprint(self.path.stat())
        self.catalog = Catalog(self.folder); self.catalog.scan(now=10); self.catalog.scan(now=11)
        self.server = GalleryServer(("127.0.0.1", 0), self.catalog, NetworkInfo())
        self.port = self.server.server_port
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
    def tearDown(self):
        self.server.close(); self.catalog.close(); self.thread.join(); self.temp.cleanup()
    def request(self, path="/", method="GET", headers=None, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse(); status, headers, data = r.status, dict(r.getheaders()), r.read(); c.close()
        return status, headers, data
    def test_html_and_security_headers(self):
        status, headers, data = self.request()
        self.assertEqual(status, 200); self.assertIn(b"SnipGallery", data)
        self.assertEqual(headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
    def test_state_has_no_names_or_paths(self):
        status, _, data = self.request("/api/state")
        self.assertEqual(status, 200)
        self.assertNotIn(b"private-name", data); self.assertNotIn(str(self.folder).encode(), data)
        self.assertEqual(len(json.loads(data)["images"]), 1)
    def test_original_exact_bytes_and_unchanged_metadata(self):
        identity = next(iter(self.catalog.entries))
        status, headers, data = self.request("/image/" + identity)
        self.assertEqual(status, 200); self.assertEqual(data, png()); self.assertEqual(headers["Content-Type"], "image/png")
        self.assertEqual(fingerprint(self.path.stat()), self.original)
    def test_burst_of_eight_image_requests_queues_and_preserves_bytes(self):
        from concurrent.futures import ThreadPoolExecutor
        path = "/image/" + next(iter(self.catalog.entries))
        gate = threading.Event()
        full = threading.Event()
        read = self.server.read_image
        lock = threading.Lock()
        active = peak = 0

        def delayed(identity):
            nonlocal active, peak
            with lock:
                active += 1
                peak = max(peak, active)
                if active == 4:
                    full.set()
            try:
                gate.wait(2)
                return read(identity)
            finally:
                with lock:
                    active -= 1

        with patch.object(self.server, "read_image", side_effect=delayed), ThreadPoolExecutor(8) as pool:
            futures = [pool.submit(self.request, path) for _ in range(8)]
            try:
                self.assertTrue(full.wait(2))
                time.sleep(0.15)
                self.assertFalse(any(f.done() for f in futures))
            finally:
                gate.set()
            for future in futures:
                status, _, data = future.result()
                self.assertEqual((status, data), (200, png()))
        self.assertEqual(peak, 4)
    def test_windows_cached_zero_fields_reach_http_original(self):
        with patch("images.os.scandir", side_effect=windows_cached_scandir):
            self.catalog.scan(now=12)
        status, _, data = self.request("/api/state")
        images = json.loads(data)["images"]
        self.assertEqual(status, 200); self.assertEqual(len(images), 1)
        status, _, data = self.request(images[0]["url"])
        self.assertEqual(status, 200); self.assertEqual(data, png())
    def test_windows_ctime_difference_full_scan_state_and_original(self):
        with windows_stat_times(), patch("images.os.scandir", side_effect=windows_cached_scandir):
            self.catalog.cache.clear(); self.catalog.seen.clear()
            self.catalog.scan(now=12); self.catalog.scan(now=13)
            status, _, data = self.request("/api/state")
            state = json.loads(data)
            self.assertEqual(status, 200)
            self.assertEqual(len(state["images"]), 1); self.assertEqual(state["skipped"], 0)
            status, _, data = self.request(state["images"][0]["url"])
            self.assertEqual(status, 200); self.assertEqual(data, png())
    def test_write_methods_rejected(self):
        for method in ("POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"):
            with self.subTest(method=method): self.assertEqual(self.request("/image/a", method=method, body=b"x")[0], 405)
        self.assertEqual(self.path.read_bytes(), png())
    def test_path_traversal_and_arbitrary_files_rejected(self):
        for path in ("/../config.json", "/%2e%2e/config.json", "/image/../private-name.png", "/image/%252e%252e", "/app/main.py",
                     "/private-name.png", "/C:/Windows/win.ini", "/image/..%5csecret", "/api/state?file=secret", "/favicon.ico"):
            with self.subTest(path=path): self.assertEqual(self.request(path)[0], 404)
    def test_browser_header_variations_do_not_block_gallery(self):
        for headers in ({"Host": "gallery.local:8765"}, {"Origin": "null"},
                        {"Origin": "http://another-device.local"}, {"Sec-Fetch-Site": "cross-site"},
                        {"Sec-Fetch-Site": "none"}):
            with self.subTest(headers=headers):
                self.assertEqual(self.request("/api/state", headers=headers)[0], 200)
    def test_lan_request_works_without_network_confirmation(self):
        native_setup = Handler.setup
        def setup(handler):
            native_setup(handler)
            handler.client_address = ("10.77.88.9", handler.client_address[1])
        identity = next(iter(self.catalog.entries))
        with patch.object(Handler, "setup", new=setup):
            for selected in ([], candidates([row(profile="Public")]), candidates([row()])):
                self.server.network.update(selected)
                self.server.network.discovery_failed()
                for path in ("/", "/app.js", "/style.css", "/api/state", "/image/" + identity):
                    with self.subTest(selected=selected, path=path):
                        status, _, data = self.request(path, headers={"Host": "gallery.local:8765"})
                        self.assertEqual(status, 200)
                        if path.startswith("/image/"): self.assertEqual(data, png())
    def test_network_discovery_failure_does_not_interrupt_sse(self):
        self.server.network.update(candidates([row()]))
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
        c.request("GET", "/events", headers={"Sec-Fetch-Site": "cross-site"})
        response = c.getresponse(); self.assertEqual(response.status, 200)
        def event():
            for _ in range(30):
                line = response.readline()
                if line.startswith(b"data: ") and b'"images"' in line:
                    return json.loads(line[6:])
            self.fail("stream ended before gallery event")
        try:
            self.assertEqual(len(event()["images"]), 1)
            self.server.network.discovery_failed()
            self.path.unlink(); self.catalog.scan(now=12)
            update = event()
            if update["images"]: update = event()
            self.assertEqual(update["images"], [])
            self.assertIn("上次检测", update["network"]["message"])
        finally:
            response.close(); c.close()
    def test_head_has_no_body(self):
        status, headers, data = self.request(method="HEAD")
        self.assertEqual(status, 200); self.assertEqual(data, b""); self.assertGreater(int(headers["Content-Length"]), 0)
    def test_deleted_or_partial_file_not_served_before_scan(self):
        identity = next(iter(self.catalog.entries)); self.path.write_bytes(png()[:-12])
        self.assertEqual(self.request("/image/" + identity)[0], 404)
        self.path.unlink(); self.assertEqual(self.request("/image/" + identity)[0], 404)
    def test_port_collision_detected(self):
        with self.assertRaises(OSError): GalleryServer(("127.0.0.1", self.port), self.catalog, NetworkInfo())
    def test_sse_snapshot_delete_and_reconnect(self):
        def stream():
            c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=4)
            c.request("GET", "/events"); r = c.getresponse(); self.assertEqual(r.status, 200)
            return c, r
        def next_gallery(r):
            for _ in range(30):
                line = r.readline()
                if line.startswith(b"data: ") and b'"images"' in line:
                    return json.loads(line[6:])
            self.fail("no gallery event")
        c, r = stream(); self.assertEqual(len(next_gallery(r)["images"]), 1)
        self.path.unlink(); self.catalog.scan(now=12)
        self.assertEqual(next_gallery(r)["images"], []); r.close(); c.close()
        self.path.write_bytes(png()); self.catalog.scan(now=13); self.catalog.scan(now=14)
        c, r = stream(); self.assertEqual(len(next_gallery(r)["images"]), 1); r.close(); c.close()
    def test_concurrent_clients(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            codes = list(pool.map(lambda _: self.request("/api/state")[0], range(40)))
        self.assertEqual(codes, [200] * 40)


@unittest.skipUnless(os.name == "nt", "requires real Windows")
class WindowsTests(unittest.TestCase):
    def test_windows_overwritten_file_scan_and_read(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "rewritten.png"
            path.write_bytes(png())
            time.sleep(0.1)  # Make metadata change time distinct from creation time.
            path.write_bytes(png(b"\x00\xff\x00"))
            catalog = Catalog(path.parent)
            try:
                catalog.scan(now=10); catalog.scan(now=11)
                self.assertEqual(len(catalog.entries), 1, catalog.diagnostics())
                self.assertEqual(catalog.read(next(iter(catalog.entries)))[1], path.read_bytes())
            finally:
                catalog.close()
    def test_windows_write_handle_blocks_read(self):
        from windows import open_image
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "locked.png"
            with path.open("wb") as writer:
                writer.write(png()); writer.flush()
                with self.assertRaises(OSError): open_image(path)
            with open_image(path) as reader: self.assertEqual(reader.read(), png())
            catalog = Catalog(path.parent)
            catalog.scan(now=10); catalog.scan(now=11)
            self.assertEqual(len(catalog.entries), 1)
            self.assertEqual(catalog.read(next(iter(catalog.entries)))[1], png())
    def test_powershell_discovery_readonly(self):
        result = windows.discover_network()
        self.assertEqual(set(result), {"adapters"})
        self.assertIsInstance(result["adapters"], list)


if __name__ == "__main__": unittest.main(verbosity=2)
