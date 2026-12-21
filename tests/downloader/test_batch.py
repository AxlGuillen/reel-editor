"""Batch downloads (modules/downloader/batch.py): listing, manifest, archive,
pauses, backoff, brake, transcripts and the API. No network: fake downloads."""
import csv
import json
import os
import random
import tempfile
import unittest
from datetime import datetime
from unittest import mock

from modules.downloader import batch
from modules.downloader.schema import BatchParams


def _ts(day: str) -> int:
    return int(datetime.fromisoformat(day + "T12:00:00").timestamp())


ENTRIES = [
    {"id": "300", "url": "https://www.tiktok.com/@juve/video/300", "timestamp": _ts("2026-12-20"),
     "duration": 183, "description": "La final femenil #juve3dstudio #Más", "view_count": 822800},
    {"id": "200", "url": "https://www.tiktok.com/@juve/video/200", "timestamp": _ts("2026-06-01"),
     "duration": 60, "description": "Sin hashtags", "view_count": 10},
    {"id": "100", "url": "https://www.tiktok.com/@juve/video/100", "timestamp": _ts("2025-12-31"),
     "duration": 30, "title": "Del año pasado #viejo"},
]


def _rows(n: int) -> list[dict]:
    return [batch.row_from_entry({"id": str(i), "url": f"https://x.test/v/{i}"}) for i in range(1, n + 1)]


class ListingTest(unittest.TestCase):
    def test_row_from_entry(self):
        r = batch.row_from_entry(ENTRIES[0])
        self.assertEqual((r["id"], r["fecha"], r["duracion"], r["vistas"]), ("300", "2026-12-20", 183, 822800))
        self.assertEqual(r["hashtags"], ["juve3dstudio", "Más"])
        self.assertEqual(batch.row_from_entry(ENTRIES[2])["descripcion"], "Del año pasado #viejo")   # title fallback
        self.assertEqual(batch.row_from_entry({"id": "9", "url": "u", "upload_date": "20260102"})["fecha"], "2026-01-02")

    def test_range_and_creator(self):
        fake = lambda url, opts: {"uploader": "x", "entries": ENTRIES}   # noqa: E731
        creator, rows = batch.list_profile("https://www.tiktok.com/@juve3dstudio", "2026-01-01", "2026-12-31", extract=fake)
        self.assertEqual(creator, "juve3dstudio")
        self.assertEqual([r["id"] for r in rows], ["300", "200"])
        _, rows = batch.list_profile("https://www.tiktok.com/@juve3dstudio", extract=fake, limit=1)
        self.assertEqual([r["id"] for r in rows], ["300"])
        self.assertFalse(batch.in_range({"fecha": ""}, "2026-01-01", None))     # no date, with a range: out
        self.assertTrue(batch.in_range({"fecha": ""}, None, None))
        with self.assertRaises(ValueError):
            batch.parse_day("21/12/2026")

    def test_listing_retries_a_429(self):
        calls, waits = [], []

        def fake(url, opts):
            calls.append(opts)
            if len(calls) == 1:
                raise RuntimeError("Unable to download JSON metadata: HTTP Error 429: Too Many Requests")
            return {"entries": ENTRIES}
        _, rows = batch.list_profile("https://www.tiktok.com/@juve", extract=fake, sleep=waits.append)
        self.assertEqual((len(rows), waits, calls[0]["sleep_interval_requests"]), (3, [30.0], 1.5))
        with self.assertRaises(RuntimeError):
            batch.list_profile("https://x/@y", extract=lambda u, o: (_ for _ in ()).throw(RuntimeError("Unsupported URL")),
                               sleep=waits.append)

    def test_manifest_json_and_csv(self):
        rows = [batch.row_from_entry(e) for e in ENTRIES]
        with tempfile.TemporaryDirectory() as d:
            path = batch.write_manifest(d, rows, {"creador": "juve"})
            self.assertEqual(batch.read_manifest(path), json.loads(json.dumps(rows)))
            with open(os.path.join(d, batch.MANIFEST_CSV), encoding="utf-8-sig") as f:
                csv_rows = list(csv.DictReader(f))
            self.assertEqual(csv_rows[0]["hashtags"], "juve3dstudio Más")
            self.assertEqual(list(csv_rows[0]), list(batch.CSV_FIELDS))

    def test_rows_from_urls(self):
        rows = batch.rows_from_urls(["https://www.tiktok.com/@a/video/7721581667982265608", "# comment", "",
                                     "https://www.youtube.com/watch?v=dQw4w9WgXcQ"])
        self.assertEqual([r["id"] for r in rows], ["7721581667982265608", "watch?v=dQw4w9WgXcQ"[-11:]])


class ErrorsTest(unittest.TestCase):
    def test_classify(self):
        self.assertEqual(batch.classify("ERROR: [TikTok] 1: HTTP Error 403: Forbidden"), "blocked")
        self.assertEqual(batch.classify("HTTP Error 429: Too Many Requests"), "blocked")
        self.assertEqual(batch.classify("Read timed out"), "transient")
        self.assertEqual(batch.classify("Video not available"), "gone")
        self.assertEqual(batch.classify("Log in for access to this content"), "restricted")
        self.assertEqual(batch.http_code("HTTP Error 429: Too Many"), 429)

    def test_backoff_grows_and_then_gives_up(self):
        waits = []
        calls = {"n": 0}

        def flaky(row):
            calls["n"] += 1
            if calls["n"] < 3:
                raise RuntimeError("HTTP Error 429: Too Many Requests")
            return "ok.mp3"
        res = batch.download_with_backoff({"id": "1"}, flaky, sleep=waits.append, backoff=(30, 60, 120))
        self.assertEqual((res["ok"], res["tries"], waits), (True, 3, [30, 60]))

        waits.clear()
        res = batch.download_with_backoff({"id": "1"}, lambda r: (_ for _ in ()).throw(RuntimeError("HTTP Error 403")),
                                          sleep=waits.append, backoff=(30, 60, 120))
        self.assertEqual((res["ok"], res["kind"], res["code"], res["tries"], waits), (False, "blocked", 403, 4, [30, 60, 120]))

        waits.clear()
        res = batch.download_with_backoff({"id": "1"}, lambda r: (_ for _ in ()).throw(RuntimeError("Video unavailable")),
                                          sleep=waits.append)
        self.assertEqual((res["kind"], res["tries"], waits), ("gone", 1, []))    # no retry for a removed video


class RunBatchTest(unittest.TestCase):
    def _fake(self, d, fail=()):
        def dl(row):
            if row["id"] in fail:
                raise RuntimeError(fail[row["id"]])
            os.makedirs(os.path.join(d, "audio"), exist_ok=True)
            p = os.path.join(d, "audio", row["id"] + ".mp3")
            open(p, "w").close()
            return p
        return dl

    def test_pauses_archive_and_resume(self):
        with tempfile.TemporaryDirectory() as d:
            sleeps = []
            rep = batch.run_batch(_rows(4), d, download=self._fake(d), sleep=sleeps.append,
                                  rng=random.Random(1), pause_s=(8, 20))
            self.assertEqual([x["id"] for x in rep["ok"]], ["1", "2", "3", "4"])
            self.assertEqual(len(sleeps), 3)                           # between downloads, not before the first
            self.assertTrue(all(8 <= s <= 20 for s in sleeps) and len(set(sleeps)) == 3)
            self.assertEqual(batch.read_archive(d), {"1", "2", "3", "4"})
            sleeps.clear()
            rep = batch.run_batch(_rows(5), d, download=self._fake(d), sleep=sleeps.append)
            self.assertEqual((rep["saltados"], [x["id"] for x in rep["ok"]], sleeps), (["1", "2", "3", "4"], ["5"], []))
            with open(os.path.join(d, batch.REPORT), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["ok"][0]["id"], "5")
            self.assertGreaterEqual(len(os.listdir(os.path.join(d, "reportes"))), 1)   # every run kept

    def test_failures_are_reported_and_the_brake_stops(self):
        with tempfile.TemporaryDirectory() as d:
            fail = {"2": "Video unavailable", "3": "HTTP Error 403: Forbidden", "4": "HTTP Error 429",
                    "5": "HTTP Error 403"}
            rep = batch.run_batch(_rows(7), d, download=self._fake(d, fail), sleep=lambda s: None,
                                  backoff=(1,), max_blocked=3)
            self.assertEqual([x["id"] for x in rep["ok"]], ["1"])
            self.assertEqual([(f["id"], f["motivo"], f["codigo"]) for f in rep["fallidos"]],
                             [("2", "gone", None), ("3", "blocked", 403), ("4", "blocked", 429), ("5", "blocked", 403)])
            self.assertEqual(rep["bloqueos"], {"403": 2, "429": 1, "otros": 0})
            self.assertTrue(rep["detenido"].startswith("freno"))       # 6 and 7 never tried
            self.assertNotIn("2", batch.read_archive(d))

    def test_stop_between_videos(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            rep = batch.run_batch(_rows(5), d, download=self._fake(d), sleep=lambda s: None,
                                  should_stop=lambda: len(seen) >= 2,
                                  on_progress=lambda i, n, row, r: seen.append(row["id"]))
            self.assertEqual((len(rep["ok"]), rep["detenido"]), (2, "pedido"))


class TranscribeTest(unittest.TestCase):
    def test_one_transcript_per_audio_and_skip_done(self):
        segs = [{"id": 0, "start": 0.0, "end": 2.5, "text": "Hola juve", "words": []},
                {"id": 1, "start": 65.2, "end": 67.0, "text": "Adiós", "words": []}]
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "audio"))
            for vid in ("a", "b"):
                open(os.path.join(d, "audio", vid + ".mp3"), "w").close()
            calls = []
            fake = lambda p: calls.append(p) or segs     # noqa: E731
            res = batch.transcribe_folder(d, transcribe=fake)
            self.assertEqual((sorted(res["ok"]), len(calls)), (["a", "b"], 2))
            with open(os.path.join(d, "transcripciones", "a.txt"), encoding="utf-8") as f:
                self.assertEqual(f.read(), "[0:00] Hola juve\n[1:05] Adiós\n")
            with open(os.path.join(d, "transcripciones", "a.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["segmentos"], segs)
            res = batch.transcribe_folder(d, transcribe=fake)
            self.assertEqual((sorted(res["saltados"]), len(calls)), (["a", "b"], 2))
            res = batch.transcribe_folder(d, transcribe=fake, ids=["zzz"])
            self.assertEqual(res["ok"] + res["saltados"], [])

    def test_whisper_goes_through_the_scheduler_slot(self):
        # transcribe_folder uses modules.subtitles.processor.transcribe, which takes the "whisper" slot.
        import inspect
        from modules.subtitles import processor
        self.assertIn('scheduler.slot("whisper"', inspect.getsource(processor.transcribe))


class ParamsAndApiTest(unittest.TestCase):
    def test_params(self):
        p = BatchParams.from_json({"url": "https://www.tiktok.com/@juve3dstudio", "since": "2026-01-01",
                                   "limit": "5", "transcribe": True})
        self.assertEqual((p.since, p.limit, p.mode, p.quality, p.transcribe), ("2026-01-01", 5, "audio", "192", True))
        bad = [{}, {"url": "a", "urls": ["https://x"]}, {"url": "ftp://x"}, {"urls": "https://a\nnope"},
               {"url": "https://x", "mode": "gif"}, {"url": "https://x", "pause_min": 30, "pause_max": 10},
               {"url": "https://x", "since": "2026-12-31", "until": "2026-01-01"},
               {"url": "https://x", "mode": "video", "transcribe": 1}, {"manifest": "C:/no/existe.json"}]
        for data in bad:
            with self.assertRaises(ValueError, msg=data):
                BatchParams.from_json(data)

    def test_api(self):
        from app import app
        c = app.test_client()
        self.assertEqual(c.post("/api/downloader/batch/process", json={}).status_code, 400)
        with mock.patch("modules.downloader.batch.process_job") as job:
            r = c.post("/api/downloader/batch/process", json={"url": "https://www.tiktok.com/@juve3dstudio",
                                                              "only_list": True})
            self.assertEqual(r.status_code, 202)
            jid = r.get_json()["job_id"]
        self.assertTrue(job.called)
        self.assertEqual(c.get(f"/api/downloader/batch/status/{jid}").status_code, 200)
        self.assertEqual(c.post(f"/api/downloader/batch/stop/{jid}").get_json(), {"stopping": True})
        self.assertEqual(c.get("/api/downloader/batch/status/nope").status_code, 404)


if __name__ == "__main__":
    unittest.main()
