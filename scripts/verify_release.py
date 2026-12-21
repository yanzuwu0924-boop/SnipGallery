"""Verify the exact embedded payload, PE target and bundled runtime (stdlib only)."""
import hashlib
import io
import json
import struct
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def main():
    exe = (ROOT / 'SnipGallery.exe').read_bytes()
    assert exe[:2] == b'MZ'
    pe = struct.unpack_from('<I', exe, 0x3c)[0]
    assert exe[pe:pe+4] == b'PE\x00\x00'
    assert struct.unpack_from('<H', exe, pe+4)[0] == 0x8664
    assert struct.unpack_from('<H', exe, pe+24)[0] == 0x20b
    assert struct.unpack_from('<H', exe, pe+24+68)[0] == 2  # Windows GUI
    payload = (ROOT / 'launcher/payload.zip').read_bytes()
    assert exe.count(payload) == 1, 'EXE does not embed current payload exactly once'
    checked = 0
    with zipfile.ZipFile(io.BytesIO(payload)) as z:
        assert z.testzip() is None
        for item in z.infolist():
            assert z.read(item) == (ROOT / item.filename).read_bytes(), item.filename
            checked += 1
        assert b'1.1.0' in z.read('app/web/index.html')
        assert 'app/uploads.py' in z.namelist()
        assert 'app/desktop.py' in z.namelist()
        for path in ('app/boot.py', 'app/service.py', 'app/setup_service.py',
                     'scripts/service-access.ps1', 'tests/test_service.py'):
            assert path in z.namelist(), path
        assert 'tests/test_uploads.py' in z.namelist()
    from build_release import RUNTIME_HASH
    official = (ROOT / 'build/python-runtime.zip').read_bytes()
    assert sha(official) == RUNTIME_HASH
    runtime_files = 0
    with zipfile.ZipFile(io.BytesIO(official)) as z:
        assert z.testzip() is None
        for item in z.infolist():
            actual = (ROOT / 'runtime' / item.filename).read_bytes()
            if item.filename == 'python314._pth':
                assert actual == b'python314.zip\n.\n../app\n'
            else:
                assert actual == z.read(item), item.filename
            runtime_files += 1
    result = {'passed': True, 'target':'Windows x64 GUI (PE32+)',
              'exe_sha256':sha(exe), 'exe_bytes':len(exe),
              'payload_sha256':sha(payload), 'payload_files_match_source':checked,
              'official_runtime_sha256':sha(official), 'runtime_files_checked':runtime_files,
              'runtime_only_adjustment':'python314._pth adds ../app; site remains disabled',
              'windows_executed':False}
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__ == '__main__': main()
