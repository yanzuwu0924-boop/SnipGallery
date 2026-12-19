"""1.0.6: a single directory, including atomic folder changes during uploads."""
import http.client
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from test_gallery import Catalog, DEFAULTS, GalleryServer, NetworkInfo, fingerprint, png
from config import load, save
from main import create_gallery, switch_folder


class SharedFolderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.folder = self.root / '统一图片 空格'; self.folder.mkdir()
        self.original = self.folder / '电脑原图.png'; self.original.write_bytes(png())
        self.stamp = fingerprint(self.original.stat())
        self.config = {**DEFAULTS, 'screenshot_folder': str(self.folder)}
        self.config_file = self.root / 'settings/config.json'
        save(self.config_file, self.config)
        catalog, uploads = create_gallery(self.config)
        self.scan(catalog)
        self.server = GalleryServer(('127.0.0.1', 0), catalog, NetworkInfo(), uploads)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True); self.thread.start()

    def tearDown(self):
        self.server.close(); self.server.catalog.close(); self.server.uploads.close(); self.thread.join()
        self.assertEqual(self.original.read_bytes(), png())
        self.assertEqual(fingerprint(self.original.stat()), self.stamp)
        self.temp.cleanup()

    @staticmethod
    def scan(catalog):
        catalog.scan(now=10); catalog.scan(now=11)

    def request(self, path='/api/upload', body=None, method='POST'):
        c = http.client.HTTPConnection('127.0.0.1', self.server.server_port, timeout=5)
        c.request(method, path, body=body, headers={'X-SnipGallery-Upload':'1'})
        r = c.getresponse(); code, data = r.status, r.read(); c.close()
        return code, data

    def state(self):
        code, data = self.request('/api/state', method='GET')
        self.assertEqual(code, 200)
        return json.loads(data)

    def change(self, folder=None):
        folder = folder or self.root / '新的图片目录'
        folder.mkdir(exist_ok=True)
        proposed = {**self.config, 'screenshot_folder':str(folder)}
        switch_folder(self.server, self.config, proposed, self.config_file)
        return folder

    def wait_count(self, expected):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            state = self.state()
            if len(state['images']) == expected: return state
            time.sleep(.03)
        self.fail(f'Expected {expected} images')

    def test_upload_and_screenshot_share_directory_and_single_catalog(self):
        self.assertIs(self.server.catalog, self.server.uploads.catalog)
        self.assertFalse(self.server.uploads.owns_catalog)
        self.assertEqual(self.request(body=png(b'\x12\x34\x56'))[0], 201)
        photos = list(self.folder.glob('photo-*.png'))
        self.assertEqual(len(photos), 1); self.assertEqual(photos[0].read_bytes(), png(b'\x12\x34\x56'))
        self.scan(self.server.catalog)
        state = self.state(); self.assertEqual(len(state['images']), 2)
        self.assertEqual(state['version'], self.server.catalog.version)
        self.assertFalse((self.root/'settings/Uploads').exists())
        self.assertFalse((self.folder/'Uploads').exists())
        for item in state['images']:
            self.assertEqual(self.request(item['url'], method='GET')[0], 200)

    def test_single_scanner_lifecycle_and_skip_counts_not_doubled(self):
        catalog, store = self.server.current_target()
        (self.folder/'broken.png').write_bytes(b'broken')
        self.scan(catalog)
        state = self.state()
        self.assertEqual(state['skipped'], 1)
        self.assertEqual(sum(state['skip_reasons'].values()), 1)
        with patch.object(catalog, 'start') as start, patch.object(catalog, 'close') as close:
            store.start(); store.close(); start.assert_not_called(); close.assert_not_called()

    def test_restart_reuses_saved_shared_directory_and_photos(self):
        self.assertEqual(self.request(body=png())[0], 201)
        cat, store = create_gallery(load(self.config_file)); self.scan(cat)
        self.assertIs(cat, store.catalog)
        self.assertEqual(store.root, self.folder)
        self.assertEqual(len(cat.snapshot()['images']), 2)
        cat.close(); store.close()

    def test_switch_moves_new_uploads_and_saves_selection_without_moving_old_files(self):
        self.request(body=png()); old_bytes = {p.name:p.read_bytes() for p in self.folder.iterdir()}
        before = self.state()['session']; folder = self.change()
        self.assertNotEqual(self.state()['session'], before)
        self.assertIs(self.server.catalog, self.server.uploads.catalog)
        self.assertEqual(self.server.uploads.root, folder)
        self.assertEqual(load(self.config_file)['screenshot_folder'], str(folder))
        self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(len(list(folder.glob('photo-*.png'))), 1)
        self.assertEqual({p.name:p.read_bytes() for p in self.folder.iterdir()}, old_bytes)
        self.wait_count(1)
        self.change(self.folder)
        self.wait_count(2)

    def test_failed_config_save_leaves_both_old_targets_and_disk_config_unchanged(self):
        old = self.server.current_target(); saved = self.config_file.read_bytes()
        with patch('main.save', side_effect=OSError('read-only settings')):
            with self.assertRaises(OSError): self.change()
        self.assertEqual(self.server.current_target(), old)
        self.assertEqual(self.config_file.read_bytes(), saved)
        self.assertEqual(self.config['screenshot_folder'], str(self.folder))
        self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(len(list(self.folder.glob('photo-*.png'))), 1)

    def test_invalid_target_leaves_old_targets_unchanged(self):
        old = self.server.current_target()
        proposed = {**self.config, 'screenshot_folder':str(self.root/'missing')}
        with self.assertRaises(OSError): switch_folder(self.server, self.config, proposed, self.config_file)
        self.assertEqual(self.server.current_target(), old)
        self.assertFalse((self.root/'missing').exists())

    def test_filename_collision_never_replaces_existing_screenshot(self):
        collision = self.folder / ('photo-'+'a'*32+'.png')
        collision.write_bytes(png(b'\xff\xff\xff')); stamp=fingerprint(collision.stat())
        with patch('uploads.uuid.uuid4', side_effect=[SimpleNamespace(hex='a'*32),SimpleNamespace(hex='b'*32)]):
            self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(collision.read_bytes(), png(b'\xff\xff\xff'))
        self.assertEqual(fingerprint(collision.stat()), stamp)
        self.assertEqual((self.folder/('photo-'+'b'*32+'.png')).read_bytes(), png())
        self.assertFalse(list(self.folder.glob('*.part')))

    def test_unwritable_shared_directory_keeps_existing_photos_readable(self):
        with patch('uploads.tempfile.mkstemp', side_effect=PermissionError('read-only images')):
            code, data = self.request(body=png())
        self.assertEqual(code, 507)
        self.assertIn('权限', json.loads(data)['error'])
        state = self.state(); self.assertEqual(len(state['images']), 1)
        self.assertEqual(self.request(state['images'][0]['url'],method='GET')[1], png())
        self.assertEqual(set(p.name for p in self.folder.iterdir()), {self.original.name})

    def test_legacy_uploads_are_left_untouched(self):
        legacy=self.config_file.parent/'Uploads';legacy.mkdir()
        p=legacy/'old-photo.png';p.write_bytes(png());stamp=fingerprint(p.stat())
        self.change()
        self.assertEqual(self.request(body=png())[0], 201)
        self.assertEqual(p.read_bytes(),png());self.assertEqual(fingerprint(p.stat()),stamp)
        self.assertEqual([x.name for x in legacy.iterdir()], ['old-photo.png'])

    def test_slow_upload_switch_is_rejected_before_publish_and_can_retry_new_folder(self):
        entered, resume = threading.Event(), threading.Event()
        old_store = self.server.uploads; original_receive=old_store.receive
        def receive(*args, **kwargs):
            entered.set()
            if not resume.wait(5): raise TimeoutError()
            return original_receive(*args, **kwargs)
        result=[]
        with patch.object(old_store, 'receive', side_effect=receive):
            thread=threading.Thread(target=lambda:result.append(self.request(body=png())))
            thread.start()
            try:
                self.assertTrue(entered.wait(3));new_folder=self.change()
            finally:resume.set();thread.join(timeout=6)
        self.assertFalse(thread.is_alive())
        self.assertEqual(result[0][0],409)
        self.assertIn('尚未保存',json.loads(result[0][1])['error'])
        self.assertEqual(list(self.folder.glob('photo-*')),[])
        self.assertEqual(list(self.folder.glob('*.part')),[])
        self.assertEqual(list(new_folder.iterdir()),[])
        self.assertEqual(self.request(body=png())[0],201)
        self.wait_count(1)

    def test_sse_reflects_folder_change_and_upload_without_duplicate_images(self):
        self.server.catalog.start()
        c=http.client.HTTPConnection('127.0.0.1',self.server.server_port,timeout=5)
        c.request('GET','/events');r=c.getresponse()
        def next_count(count):
            for _ in range(100):
                line=r.readline()
                if line.startswith(b'data: ') and b'"images"' in line:
                    state=json.loads(line[6:])
                    if len(state['images'])==count:return state
            self.fail('Missing SSE update')
        try:
            first=next_count(1)
            self.assertEqual(self.request(body=png())[0],201);next_count(2)
            self.change();switched=next_count(0)
            self.assertNotEqual(first['session'],switched['session'])
            self.assertEqual(self.request(body=png())[0],201);next_count(1)
        finally:r.close();c.close()

    def test_whole_folder_shows_over_200_combined_images_once(self):
        for i in range(204):(self.folder/f'old-{i}.png').write_bytes(png())
        self.assertEqual(self.request(body=png())[0],201)
        self.scan(self.server.catalog);state=self.state()
        self.assertEqual(len(state['images']),206)
        self.assertEqual(len({i['id'] for i in state['images']}),206)
        self.assertEqual(state['max_images'],0)

    def test_opt_in_limit_applies_to_combined_images(self):
        self.config['show_all_images']=False;self.config['max_images']=1
        self.change(self.folder)
        self.assertEqual(self.request(body=png())[0],201)
        state=self.wait_count(1)
        self.assertEqual(state['max_images'],1)
        self.assertEqual(len(list(self.folder.glob('*.png'))),2)


if __name__=='__main__':unittest.main()
