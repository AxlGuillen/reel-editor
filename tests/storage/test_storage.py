"""Storage view: everything on temporary folders with fake files, never the user's own."""
import json
import os
import shutil
import tempfile
import time
import unittest
from unittest import mock

from flask import Flask

from modules.storage import routes as R
from modules.storage import scanner as S

DAY = 86400


def touch(path, size=1000, days=0, content=None):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(content if content is not None else os.urandom(size))
    t = time.time() - days * DAY
    os.utime(path, (t, t))
    return path


class StorageCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="reelforge-storage-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        j = lambda *p: os.path.join(self.tmp, *p)
        self.comp, self.edits, self.temp = j("Competitivo"), j("Edits"), j("uploads")
        self.high, self.rec, self.claude = j("Highlights"), j("Insights"), j("claude")
        for d in (self.comp, self.edits, self.temp, self.high, self.rec, self.claude):
            os.makedirs(d)
        R.ROOTS = {"temp": [("uploads", self.temp)], "competitivo": [("", self.comp)],
                   "edits": [("", self.edits)], "highlights": [("", self.high)],
                   "recordings": [("", self.rec)], "claude": [("", self.claude)]}
        R.LOG_FILE = j("cleanup.jsonl")
        self.addCleanup(setattr, R, "ROOTS", None)
        self.addCleanup(setattr, R, "LOG_FILE", None)
        R._plans.clear()
        jobs = mock.patch.object(R.job_manager, "active_jobs", return_value=[])
        self.active = jobs.start()
        self.addCleanup(jobs.stop)
        meta = mock.patch.object(R, "_insights_meta", return_value={})
        meta.start()
        self.addCleanup(meta.stop)
        app = Flask(__name__)
        app.register_blueprint(R.bp)
        self.client = app.test_client()

    def match(self, *parts):
        return os.path.join(self.comp, "Semis (08-11)", "T1 vs BLG", *parts)

    def preview(self, **body):
        r = self.client.post("/api/storage/preview", json=body)
        self.assertEqual(r.status_code, 200, r.get_json())
        return r.get_json()

    def paths(self, res):
        return {os.path.normcase(i["path"]) for i in res["items"]}


class Ages(StorageCase):
    def test_older_than_days(self):
        new = touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), days=2)
        mid = touch(self.match("_extras", "Mapa 1", "clip_02.mp4"), days=10)
        old = touch(self.match("_extras", "Mapa 1", "clip_03.mp4"), days=40)
        week = self.paths(self.preview(areas=["competitivo"], include=["extras"], older_than_days=7))
        self.assertEqual(week, {os.path.normcase(mid), os.path.normcase(old)})
        month = self.paths(self.preview(areas=["competitivo"], include=["extras"], older_than_days=30))
        self.assertEqual(month, {os.path.normcase(old)})
        self.assertNotIn(os.path.normcase(new), week)

    def test_recent_files_never_enter(self):
        touch(os.path.join(self.temp, "x.mp4"), days=0)
        self.assertEqual(self.preview(areas=["temp"], older_than_days=0)["count"], 0)

    def test_summary_buckets(self):
        touch(self.match("Mapa 1 - Resumen.mp4"), size=500, days=1)
        touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), size=700, days=12)
        touch(self.match("_extras", "Mapa 1", "clip_02.mp4"), size=900, days=45)
        data = self.client.get("/api/storage/summary").get_json()
        comp = next(a for a in data["areas"] if a["id"] == "competitivo")
        self.assertEqual(comp["buckets"], {"lt7": 500, "d7_30": 700, "gt30": 900})
        self.assertEqual(comp["kinds"], {"main_videos": 500, "extras": 1600})
        self.assertEqual(comp["groups"][0]["day"], "Semis (08-11)")
        self.assertEqual(comp["groups"][0]["match"], "T1 vs BLG")
        self.assertIn("free", data["disk"])


class Kinds(StorageCase):
    def test_classification(self):
        c = lambda *p: S.classify("competitivo", self.comp, self.match(*p))[0]
        self.assertEqual(c("Mapa 1 - Resumen.mp4"), "main_videos")
        self.assertEqual(c("_extras", "Mapa 1", "clip_01.mp4"), "extras")
        self.assertEqual(c("_extras", "Mapa 1", "portada.jpg"), "meta")
        self.assertEqual(c("_extras", "_descartados", "Mapa 1.mp4"), "discarded")
        self.assertEqual(c("_extras", ".Mapa 1.tmp-abc123", "clip_01.mp4"), "tmp_runs")
        self.assertEqual(S.classify("competitivo", self.comp, os.path.join(self.comp, "Semis (08-11)",
                                                                              "Highlights Semis.mp4"))[0], "main_videos")
        e = lambda *p: S.classify("edits", self.edits, os.path.join(self.edits, "Beru", *p))[0]
        self.assertEqual(e("_render", "seg_001.mkv"), "intermediates")
        self.assertEqual(e("edit", "Beru.mp4"), "other")
        self.assertEqual(e("edit", "Beru.part.mp4"), "tmp_runs")

    def test_main_videos_only_when_asked(self):
        main = touch(self.match("Mapa 1 - Resumen.mp4"), days=20)
        touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), days=20)
        self.assertNotIn(os.path.normcase(main), self.paths(self.preview(areas=["competitivo"])))
        self.assertIn(os.path.normcase(main),
                      self.paths(self.preview(areas=["competitivo"], include=["main_videos"])))

    def test_day_and_match_filter(self):
        a = touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), days=20)
        touch(os.path.join(self.comp, "Final (14-11)", "GEN vs BLG", "_extras", "Mapa 1", "clip_01.mp4"), days=20)
        res = self.preview(areas=["competitivo"], day="Semis (08-11)", partido="t1 vs blg")
        self.assertEqual(self.paths(res), {os.path.normcase(a)})

    def test_claude_cannot_be_selected(self):
        r = self.client.post("/api/storage/preview", json={"areas": ["claude"]})
        self.assertEqual(r.status_code, 400)


class Protected(StorageCase):
    def test_protected_never_in_a_preview(self):
        protected = [
            touch(os.path.join(self.comp, "_metricas", "jobs.jsonl"), days=90),
            touch(os.path.join(self.comp, "_metricas", "big.mp4"), days=90),
            touch(os.path.join(self.comp, "_Assets Worlds 2026", "01 Musica", "song.mp4"), days=90),
            touch(os.path.join(self.comp, "Calibracion", "media", "span.mp4"), days=90),
            touch(self.match("_extras", "_descartados", "Mapa 1", "transcripcion.json"), days=90),
            touch(os.path.join(self.edits, "_claves", "x.mp4"), days=90),
            touch(os.path.join(self.edits, "Estudio", "video · abc", "montaje.json"), days=90),
            touch(os.path.join(self.temp, "assets", "w.mp4"), days=90),
            touch(os.path.join(self.temp, "cookies", "cookies.txt"), days=90),
            touch(os.path.join(self.temp, "presets.json"), days=90),
        ]
        touch(self.match("_extras", "_descartados", "Mapa 1", "Mapa 1.mp4"), days=90)
        everything = sorted(set().union(*S.DELETABLE.values()) | {"duplicates"})
        res = self.preview(areas=["temp", "competitivo", "edits", "highlights", "recordings"],
                           include=everything, older_than_days=0)
        self.assertGreater(res["count"], 0)
        listed = self.paths(res)
        for p in protected:
            self.assertNotIn(os.path.normcase(p), listed)
        data = self.client.get("/api/storage/summary").get_json()
        self.assertNotIn("_metricas", json.dumps(data))


class Tokens(StorageCase):
    def setUp(self):
        super().setUp()
        self.f = touch(os.path.join(self.temp, "old.mp4"), days=20)
        self.res = self.preview(areas=["temp"])
        self.assertEqual(self.res["count"], 1)

    def test_altered_token(self):
        r = self.client.post("/api/storage/delete", json={"token": self.res["token"] + "x"})
        self.assertEqual(r.status_code, 400)
        self.assertTrue(os.path.exists(self.f))

    def test_expired_token(self):
        R._plans[self.res["token"]]["created"] -= R.TOKEN_TTL_S + 1
        r = self.client.post("/api/storage/delete", json={"token": self.res["token"]})
        self.assertEqual(r.status_code, 410)
        self.assertTrue(os.path.exists(self.f))

    def test_delete_once_logs_and_prunes(self):
        r = self.client.post("/api/storage/delete", json={"token": self.res["token"]})
        self.assertEqual(r.status_code, 200)
        body = r.get_json()
        self.assertEqual(body["deleted"], 1)
        self.assertFalse(os.path.exists(self.f))
        again = self.client.post("/api/storage/delete", json={"token": self.res["token"]})
        self.assertEqual(again.status_code, 400)
        with open(R.LOG_FILE, encoding="utf-8") as fh:
            entry = json.loads(fh.readline())
        self.assertEqual(entry["count"], 1)
        self.assertEqual(entry["paths"], [self.f])
        self.assertEqual(entry["filters"]["areas"], ["temp"])

    def test_exclude_keeps_unticked(self):
        other = touch(os.path.join(self.temp, "keep.mp4"), days=20)
        res = self.preview(areas=["temp"])
        r = self.client.post("/api/storage/delete", json={"token": res["token"], "exclude": [other]})
        self.assertEqual(r.get_json()["deleted"], 1)
        self.assertTrue(os.path.exists(other))

    def test_changed_since_preview_is_skipped(self):
        with open(self.f, "ab") as fh:
            fh.write(b"more")
        t = time.time() - 20 * DAY
        os.utime(self.f, (t, t))
        body = self.client.post("/api/storage/delete", json={"token": self.res["token"]}).get_json()
        self.assertEqual(body["deleted"], 0)
        self.assertEqual(body["skipped"][0]["reason"], "cambió desde la vista previa")
        self.assertTrue(os.path.exists(self.f))

    def test_empty_folders_removed(self):
        deep = touch(self.match("_extras", "_descartados", "Mapa 2", "Mapa 2.mp4"), days=20)
        res = self.preview(areas=["competitivo"], include=["discarded"])
        self.client.post("/api/storage/delete", json={"token": res["token"]})
        self.assertFalse(os.path.exists(os.path.dirname(deep)))
        self.assertFalse(os.path.exists(self.match("_extras")))
        self.assertTrue(os.path.isdir(self.comp))


class Paths(StorageCase):
    def test_outside_root_rejected(self):
        outside = touch(os.path.join(self.tmp, "elsewhere", "x.mp4"), days=20)
        g = R.guard()
        self.assertEqual(R.validate(outside, self.temp, g), "fuera de su carpeta")
        self.assertEqual(R.validate(os.path.join(self.temp, "..", "elsewhere", "x.mp4"), self.temp, g),
                         "fuera de su carpeta")
        res = self.preview(areas=["temp"])           # a tampered plan cannot reach it either
        R._plans[res["token"]]["items"].append((outside, self.temp, 1000, os.path.getmtime(outside),
                                                 "temp", "temp"))
        body = self.client.post("/api/storage/delete", json={"token": res["token"]}).get_json()
        self.assertTrue(os.path.exists(outside))
        self.assertEqual(body["skipped"][0]["reason"], "fuera de su carpeta")

    def test_junction_not_followed_nor_deleted(self):
        target = os.path.join(self.tmp, "real")
        victim = touch(os.path.join(target, "_extras", "Mapa 1", "clip_01.mp4"), days=20)
        link = os.path.join(self.comp, "Dia", "Link")
        os.makedirs(os.path.dirname(link))
        try:
            import _winapi
            _winapi.CreateJunction(target, link)
        except (ImportError, OSError):
            try:
                os.symlink(target, link, target_is_directory=True)
            except OSError:
                self.skipTest("no se pueden crear junctions ni symlinks aquí")
        self.assertEqual(self.preview(areas=["competitivo"], older_than_days=0)["count"], 0)
        through = os.path.join(link, "_extras", "Mapa 1", "clip_01.mp4")
        self.assertIsNotNone(R.validate(through, self.comp, R.guard()))
        res = self.preview(areas=["competitivo"])
        R._plans[res["token"]]["items"].append((through, self.comp, 1000, os.path.getmtime(victim),
                                                 "competitivo", "extras"))
        self.client.post("/api/storage/delete", json={"token": res["token"]})
        self.assertTrue(os.path.exists(victim))


class ActiveJobs(StorageCase):
    def test_conflict_with_a_running_job(self):
        f = touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), days=20)
        res = self.preview(areas=["competitivo"])
        self.assertEqual(res["count"], 1)
        self.active.return_value = [{"job_id": "abc123def456", "status": "processing",
                                     "output_path": self.match("_extras", "Mapa 1", "nuevo.mp4")}]
        r = self.client.post("/api/storage/delete", json={"token": res["token"]})
        self.assertEqual(r.status_code, 409)
        self.assertTrue(os.path.exists(f))
        self.active.return_value = []                # the token survives a 409
        self.assertEqual(self.client.post("/api/storage/delete",
                                          json={"token": res["token"]}).get_json()["deleted"], 1)

    def test_tmp_run_of_an_active_job_marks_the_match_busy(self):
        touch(self.match("_extras", ".Mapa 2.tmp-abc123def456", "clip_01.mp4"), days=20)
        old = touch(self.match("_extras", "_descartados", "Mapa 1.mp4"), days=20)
        self.active.return_value = [{"job_id": "abc123def456", "status": "processing"}]
        res = self.preview(areas=["competitivo"], include=["tmp_runs", "discarded"])
        self.assertEqual(res["count"], 0)
        self.assertIn(os.path.normcase(old), {os.path.normcase(i["path"]) for i in res["busy"]})


class Duplicates(StorageCase):
    def test_exact_duplicates(self):
        blob = os.urandom(S.DUP_MIN_BYTES + 5000)
        keep = touch(self.match("Mapa 1 - Resumen.mp4"), content=blob, days=30)
        gone = touch(self.match("_extras", "_descartados", "Mapa 1 - Resumen.mp4"), content=blob, days=40)
        older = touch(os.path.join(self.edits, "A", "edit.mp4"), content=blob[::-1], days=50)
        newer = touch(os.path.join(self.edits, "B", "edit.mp4"), content=blob[::-1], days=20)
        touch(os.path.join(self.edits, "C", "other.mp4"), size=len(blob), days=20)   # same size, different bytes
        res = self.preview(areas=["competitivo", "edits"], include=["duplicates"], older_than_days=0)
        self.assertEqual(self.paths(res), {os.path.normcase(gone), os.path.normcase(newer)})
        by = {os.path.normcase(i["path"]): i["meta"]["duplicate_of"] for i in res["items"]}
        self.assertEqual(by[os.path.normcase(gone)], keep)
        self.assertEqual(by[os.path.normcase(newer)], older)

    def test_tail_differs(self):
        a = os.urandom(S.DUP_CHUNK * 3)
        b = a[:-10] + b"0123456789"
        pa = touch(os.path.join(self.high, "a.mp4"), content=a)
        pb = touch(os.path.join(self.high, "b.mp4"), content=b)
        self.assertNotEqual(S.head_tail_hash(pa, len(a)), S.head_tail_hash(pb, len(b)))


class Retention(StorageCase):
    def test_only_temporaries_runs_and_discarded(self):
        tmp = touch(os.path.join(self.temp, "old.mp4"), days=20)
        run = touch(self.match("_extras", ".Mapa 1.tmp-zzz", "clip_01.mp4"), days=20)
        disc = touch(self.match("_extras", "_descartados", "Mapa 1.mp4"), days=20)
        main = touch(self.match("Mapa 1 - Resumen.mp4"), days=20)
        clip = touch(self.match("_extras", "Mapa 1", "clip_01.mp4"), days=20)
        fresh = touch(os.path.join(self.temp, "fresh.mp4"), days=3)
        res = R.run_retention(7)
        self.assertEqual(res["deleted"], 3)
        for p in (tmp, run, disc):
            self.assertFalse(os.path.exists(p))
        for p in (main, clip, fresh):
            self.assertTrue(os.path.exists(p))


if __name__ == "__main__":
    unittest.main()
