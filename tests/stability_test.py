"""Repeatable local HTTP/SSE stability and delivery latency check."""
import hashlib
import http.client
import json
import queue
import statistics
import tempfile
import threading
import time
from pathlib import Path
from test_gallery import Catalog, GalleryServer, NetworkInfo, png


def main():
    events, latencies, errors = queue.Queue(), [], []
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        for i in range(200):
            (folder / f"original-{i}.png").write_bytes(png(width=96, height=64))
        originals = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()}
        cat = Catalog(folder)
        cat.start()
        server = GalleryServer(("127.0.0.1", 0), cat, NetworkInfo())
        thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
        stopped = threading.Event()
        def listener():
            conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=8)
            try:
                conn.request("GET", "/events"); response = conn.getresponse()
                if response.status != 200: raise RuntimeError("SSE connection failed")
                while not stopped.is_set():
                    line = response.readline()
                    if not line: break
                    if line.startswith(b"data:") and b'"images"' in line:
                        events.put(json.loads(line[5:]))
            except Exception as e:
                if not stopped.is_set(): errors.append(str(e))
            finally: conn.close()
        listener_thread = threading.Thread(target=listener, daemon=True); listener_thread.start()
        def wait_for(predicate, timeout=5):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                event = events.get(timeout=max(.01, deadline - time.monotonic()))
                if predicate(event): return event
            raise AssertionError("event timed out")
        try:
            first = wait_for(lambda s: len(s["images"]) == 200)
            previous = first["images"][0]["id"]
            for i in range(20):
                path = folder / f"arrival-{i}.png"
                start = time.monotonic()
                path.write_bytes(png(bytes((i*10, 60, 140)), width=640, height=400))
                event = wait_for(lambda s: s["images"] and s["images"][0]["id"] != previous)
                latencies.append(time.monotonic() - start)
                previous = event["images"][0]["id"]
                assert len(event["images"]) == 201 + i
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", event["images"][0]["url"])
                r = conn.getresponse(); data = r.read(); conn.close()
                assert r.status == 200 and data == path.read_bytes()
            # Remove new images; all 200 originals remain throughout and afterward.
            for path in folder.glob("arrival-*.png"): path.unlink()
            wait_for(lambda s: len(s["images"]) == 200 and s["images"][0]["id"] == first["images"][0]["id"])
            assert {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()} == originals
            # Enforce the SSE limit without starving ordinary state requests.
            streams = []
            try:
                for _ in range(7):
                    conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                    conn.request("GET", "/events"); response = conn.getresponse()
                    assert response.status == 200
                    streams.append((conn, response))
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", "/events"); response = conn.getresponse()
                assert response.status == 503; response.read(); conn.close()
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=3)
                conn.request("GET", "/api/state"); response = conn.getresponse()
                assert response.status == 200; response.read(); conn.close()
            finally:
                for conn, response in streams: response.close(); conn.close()
            assert not errors, errors
            result = {"passed": True, "initial_images": 200, "new_images": 20,
                      "max_displayed": 220, "show_all_images": True, "originals_unchanged": True,
                      "sse_limit_enforced": 8, "state_works_at_sse_limit": True,
                      "latency_seconds": {"min": round(min(latencies),3), "median": round(statistics.median(latencies),3),
                                          "max": round(max(latencies),3), "samples": [round(v,3) for v in latencies]},
                      "measurement": "Linux loopback: completed file write to received SSE gallery event; not Wi-Fi or Safari"}
            out = Path(__file__).resolve().parents[1] / "docs" / "stability-results.json"
            out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            print(json.dumps(result, ensure_ascii=False, indent=2))
        finally:
            stopped.set(); server.close(); cat.close(); thread.join(); listener_thread.join(timeout=3)


if __name__ == "__main__": main()
