"""Real local HTTP uploads and filesystem regression tests; no iPad simulation."""
import http.client
import io
import json
import socket
import struct
import tempfile
import threading
import time
import unittest
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from test_gallery import Catalog, FIXTURES, GalleryServer, Handler, NetworkInfo, chunk, fingerprint, png
from uploads import UploadError, UploadStore


class UploadHTTPTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.shots = self.root / 'screenshots'; self.shots.mkdir()
        self.original = self.shots / '原截图.png'; self.original.write_bytes(png())
        self.stamp = fingerprint(self.original.stat())
        self.cat = Catalog(self.shots); self.scan(self.cat)
        self.store = UploadStore(self.root / 'Uploads')
        self.server = GalleryServer(('127.0.0.1', 0), self.cat, NetworkInfo(), self.store)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()
        self.port = self.server.server_port

    def tearDown(self):
        self.server.close(); self.server.catalog.close(); self.store.close(); self.thread.join()
        self.assertEqual(self.original.read_bytes(), png())
        self.assertEqual(fingerprint(self.original.stat()), self.stamp)
        self.assertEqual([p.name for p in self.shots.iterdir()], ['原截图.png'])
        self.temp.cleanup()

    @staticmethod
    def scan(cat):
        cat.scan(now=10); cat.scan(now=11)

    def request(self, path='/api/upload', method='POST', body=None, headers=None):
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        h = {'Content-Type': 'application/octet-stream', 'X-SnipGallery-Upload': '1'}
        if headers is not None: h = headers
        c.request(method, path, body=body, headers=h)
        r = c.getresponse(); code, data = r.status, r.read(); c.close()
        return code, data

    def state(self):
        code, body = self.request('/api/state', 'GET', headers={})
        self.assertEqual(code, 200)
        return json.loads(body)

    def test_png_upload_and_original_exact_bytes(self):
        data = png(b'\x12\x34\x56', 200, 100)
        code, body = self.request(body=data)
        self.assertEqual(code, 201); self.assertTrue(json.loads(body)['ok'])
        self.scan(self.store.catalog)
        state = self.state(); self.assertEqual(len(state['images']), 2)
        self.assertTrue(state['upload']['enabled'])
        self.assertEqual(state['upload']['max_bytes'], 32 * 1024 * 1024)
        photo = next(iter(self.store.catalog.entries.values()))
        code, body = self.request('/image/' + photo.id, 'GET', headers={})
        self.assertEqual(code, 200); self.assertEqual(body, data)
        self.assertEqual(photo.path.read_bytes(), data)

    def test_large_photo_upload_catalog_and_original(self):
        # A complete 54-megapixel, one-bit grayscale PNG, with a filter byte per row.
        w, h = 9000, 6000
        header = struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)
        pixels = zlib.compress(bytes((1 + w // 8) * h))
        data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", pixels)
                + chunk(b"IEND", b""))
        self.assertEqual(self.request(body=data)[0], 201)
        self.scan(self.store.catalog)
        photo, = self.store.catalog.snapshot()["images"]
        self.assertEqual((photo["width"], photo["height"]), (w, h))
        self.assertEqual(self.request(photo["url"], "GET", headers={}), (200, data))

    def test_multi_picture_jpeg_keeps_auxiliary_data(self):
        primary = (FIXTURES / "baseline.jpg").read_bytes()
        extra = (FIXTURES / "progressive.jpeg").read_bytes()
        data = primary + b"\0\0" + extra
        self.assertEqual(self.request(body=data)[0], 201)
        self.scan(self.store.catalog)
        photo, = self.store.catalog.snapshot()["images"]
        self.assertEqual(self.request(photo["url"], "GET", headers={}), (200, data))
        for invalid in (primary + b"junk", data[:-1]):
            self.assertEqual(self.request(body=invalid)[0], 422)

    def test_side_limit_and_incomplete_jpeg_have_distinct_messages(self):
        code, body = self.request(body=png(width=32769))
        self.assertEqual(code, 422)
        self.assertIn("32769 × 1", json.loads(body)["error"])
        code, body = self.request(body=(FIXTURES / "baseline.jpg").read_bytes()[:-2])
        self.assertEqual(code, 422)
        self.assertIn("不完整", json.loads(body)["error"])
        self.assertNotIn("像素", json.loads(body)["error"])
        self.assertFalse(list(self.store.root.iterdir()))

    def test_all_supported_real_fixtures_and_content_sniffing(self):
        for p in sorted(FIXTURES.iterdir()):
            with self.subTest(p=p.name):
                self.assertEqual(self.request(body=p.read_bytes(), headers={
                    'X-SnipGallery-Upload': '1', 'Content-Type': 'image/heic',
                    'Content-Disposition': 'attachment; filename="../../original.png"'})[0], 201)
        self.scan(self.store.catalog)
        self.assertEqual(len(self.store.catalog.entries), len(list(FIXTURES.iterdir())))
        self.assertFalse(list(self.store.root.glob('*.part')))
        for p in self.store.root.iterdir(): self.assertTrue(p.name.startswith('photo-'))

    def test_same_name_and_same_bytes_never_overwrite(self):
        for _ in range(2): self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(len(list(self.store.root.iterdir())), 2)

    def test_unsupported_heic_svg_and_text_leave_no_files(self):
        for data in (b'\x00\x00\x00\x18ftypheic' + b'\x00' * 20, b'<svg/>', b'not a photo'):
            with self.subTest(data=data): self.assertEqual(self.request(body=data)[0], 415)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_corrupt_and_partial_images_leave_no_files(self):
        for data in (png()[:-1], png()[:-20], b'\xff\xd8bad'):
            self.assertEqual(self.request(body=data)[0], 422)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_size_boundary_and_zero_length(self):
        self.store.limit = len(png())
        self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(self.request(body=png() + b'!')[0], 413)
        self.assertEqual(self.request(body=b'')[0], 413)
        self.assertEqual(len(list(self.store.root.iterdir())), 1)

    def test_no_gallery_upload_without_explicit_header(self):
        self.assertEqual(self.request(body=png(), headers={})[0], 400)
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_upload_only_at_exact_endpoint(self):
        for path in ('/', '/api/upload?x=1', '/api/upload/../x', '//api/upload', '/image/' + 'a' * 32):
            self.assertEqual(self.request(path, body=png())[0], 405)
        for method in ('DELETE', 'PUT', 'PATCH', 'OPTIONS'):
            self.assertEqual(self.request(method=method, body=png())[0], 405)

    def test_request_length_malformed_or_chunked(self):
        for h in ({'Content-Length': '-1'}, {'Content-Length': 'abc'},
                  {'Content-Length': '1, 2'}, {'Transfer-Encoding': 'chunked'}):
            self.assertEqual(self.request(body=b'x', headers={'X-SnipGallery-Upload':'1', **h})[0], 400)

    def test_missing_and_duplicate_lengths(self):
        for extra in (b'', b'Content-Length: 1\r\nContent-Length: 1\r\n'):
            with socket.create_connection(('127.0.0.1', self.port), timeout=4) as s:
                s.sendall(b'POST /api/upload HTTP/1.1\r\nHost: local\r\nX-SnipGallery-Upload: 1\r\n' + extra + b'\r\n')
                self.assertIn(b' 400 ', s.recv(4096).split(b'\r\n')[0])

    def test_short_connection_cleans_temporary_file(self):
        with socket.create_connection(('127.0.0.1', self.port), timeout=4) as s:
            s.sendall(b'POST /api/upload HTTP/1.1\r\nHost: local\r\nX-SnipGallery-Upload: 1\r\nContent-Length: 1000\r\n\r\nshort')
            s.shutdown(socket.SHUT_WR)
            self.assertIn(b' 400 ', s.recv(4096).split(b'\r\n')[0])
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_disk_failure_returns_useful_error_and_keeps_reading(self):
        with patch('uploads.os.fsync', side_effect=OSError('disk full')):
            code, body = self.request(body=png())
        self.assertEqual(code, 507); self.assertIn('剩余空间', json.loads(body)['error'])
        self.assertEqual(list(self.store.root.iterdir()), [])
        self.assertEqual(len(self.state()['images']), 1)

    def test_upload_slots_do_not_block_gallery(self):
        for _ in range(2): self.server.upload_slots.acquire()
        try:
            self.assertEqual(self.request(body=png())[0], 503)
            self.assertEqual(len(self.state()['images']), 1)
        finally:
            for _ in range(2): self.server.upload_slots.release()
        self.assertEqual(self.request(body=png())[0], 201)

    def test_two_simultaneous_uploads_are_distinct(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            codes = list(pool.map(lambda _: self.request(body=png())[0], range(2)))
        self.assertEqual(codes, [201, 201])
        self.assertEqual(len(list(self.store.root.iterdir())), 2)

    def test_unavailable_upload_store_keeps_gallery_accessible(self):
        self.server.uploads = None
        self.assertFalse(self.state()['upload']['enabled'])
        self.assertEqual(self.request(body=png())[0], 503)
        self.assertEqual(len(self.state()['images']), 1)

    def test_network_headers_and_discovery_do_not_gate_upload(self):
        native_setup = Handler.setup
        def setup(handler):
            native_setup(handler); handler.client_address = ('10.77.88.9', 50000)
        self.server.network.discovery_failed()
        with patch.object(Handler, 'setup', new=setup):
            self.assertEqual(self.request(body=png(), headers={'X-SnipGallery-Upload':'1',
                'Host':'gallery.local:8765', 'Origin':'null', 'Sec-Fetch-Site':'none'})[0], 201)

    def test_folder_change_and_restart_keep_uploaded_photos(self):
        self.assertEqual(self.request(body=png())[0], 201)
        self.scan(self.store.catalog)
        before = self.state()
        replacement = self.root / 'other'; replacement.mkdir()
        self.server.catalog = Catalog(replacement)
        after = self.state()
        self.assertNotEqual(before['session'], after['session'])
        self.assertEqual(len(after['images']), 1)
        recovered = UploadStore(self.store.root); self.scan(recovered.catalog)
        self.assertEqual(recovered.catalog.snapshot()['images'], self.store.catalog.snapshot()['images'])
        recovered.close()

    def test_state_never_exposes_local_upload_paths(self):
        self.request(body=png()); self.scan(self.store.catalog)
        text = json.dumps(self.state())
        self.assertNotIn(str(self.root), text); self.assertNotIn('photo-', text)

    def test_sse_automatically_delivers_uploaded_photo_and_deletion(self):
        self.store.start()
        c = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        c.request('GET', '/events'); r = c.getresponse()
        def next_count(count):
            for _ in range(80):
                line = r.readline()
                if line.startswith(b'data: ') and b'"images"' in line:
                    data = json.loads(line[6:])
                    if len(data['images']) == count: return data
            self.fail('gallery event missing')
        try:
            next_count(1); self.assertEqual(self.request(body=png())[0], 201)
            next_count(2)
            next(iter(self.store.root.glob('*.png'))).unlink()
            next_count(1)
        finally: r.close(); c.close()

    def test_uploaded_photo_deleted_or_changed_is_not_served(self):
        self.request(body=png()); self.scan(self.store.catalog)
        entry = next(iter(self.store.catalog.entries.values()))
        entry.path.write_bytes(b'changed')
        self.assertEqual(self.request('/image/' + entry.id, 'GET', headers={})[0], 404)

    def test_incomplete_staging_file_is_never_visible(self):
        (self.store.root / 'incoming-part.part').write_bytes(png())
        self.scan(self.store.catalog)
        self.assertEqual(len(self.state()['images']), 1)

    def test_read_timeout_cleans_staging_file(self):
        stream = Mock(); stream.read.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError): self.store.receive(stream, len(png()), Mock())
        self.assertEqual(list(self.store.root.iterdir()), [])

    def test_upload_directory_replaced_by_link_rejected(self):
        # Symlinks require privileges on Windows; the catalog has its own real
        # Windows file-identity tests in test_gallery.py.
        if __import__('os').name == 'nt': self.skipTest('symlink creation requires extra Windows privileges')
        self.store.root.rmdir(); self.store.root.symlink_to(self.shots, target_is_directory=True)
        self.assertEqual(self.request(body=png())[0], 507)


if __name__ == '__main__': unittest.main()
