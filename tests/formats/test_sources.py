"""Data sources: the soloqvalorant adapter on a synthetic page, the diff and the clip helpers."""
import io
import json
import os
import shutil
import tempfile
import time
import unittest
import urllib.error
from unittest import mock

from modules.formats import sources
from modules.formats.sources import base, soloqvalorant


def row(slug, ladder, place, w, l, results, twitch=None, kick=None, **kw):
    return {"slug": slug, "displayName": slug.split("-")[0].title(), "ladder": ladder, "place": place,
            "wins": w, "losses": l, "tier": "Immortal", "division": 1, "rr": 100, "recentResults": results,
            "twitchLogin": twitch, "kickSlug": kick, "live": [],
            "compForm": {"aces": 2, "mk": 9, "acs": 250, "agents": [{"name": "Jett", "games": 5}]}, **kw}


def page(tables):
    """An /arena page as Next.js sends it: the data split in escaped push() chunks."""
    payload = 'x:{"props":{' + ",".join(f'"rows":{json.dumps(t)}' for t in tables) + '}}'
    half = len(payload) // 2
    chunks = [payload[:half], payload[half:]]
    return "<html><body>" + "".join(
        f'<script>self.__next_f.push([1,{json.dumps(c)}])</script>' for c in chunks) + "</body></html>"


TODAY = [[row("guardy-pro", "pro", 1, 32, 6, "WWLWWW", twitch="guardyval", kick="guardyval"),
          row("horcus-pro", "pro", 11, 20, 12, "WLLL", twitch="horcus")],
         [row("santi-high", "high", 1, 25, 5, "WWWW", twitch="santipatico_"),
          row("abuela-casual", "casual", 24, 3, 20, "LLLLLL", kick="abuela")]]
YESTERDAY = [[row("guardy-pro", "pro", 4, 21, 3, "WWLW"), row("horcus-pro", "pro", 11, 16, 10, "WL")],
             [row("santi-high", "high", 1, 20, 5, "WW")]]


class Arena(unittest.TestCase):
    def setUp(self):
        self.src = sources.get("soloqvalorant")

    def test_parse_and_normalize(self):
        tables = soloqvalorant.parse_arena(page(TODAY))
        self.assertEqual([len(t) for t in tables], [2, 2])
        rows = self.src.normalize({"tablas": tables})
        g = rows[0]
        self.assertEqual((g["id"], g["nombre"], g["categoria"], g["puesto"]), ("guardy-pro", "Guardy", "pro", 1))
        self.assertEqual(g["rango"], "Inmortal 1")
        self.assertEqual(g["plataformas"], {"twitch": "guardyval", "kick": "guardyval"})
        self.assertEqual(rows[2]["categoria"], "elo")                 # "high" is Elo alto

    def test_table_reads_only_the_public_page(self):
        seen = []

        def fake_get(url, timeout=60):
            seen.append(url)
            return page(TODAY)
        with mock.patch.object(self.src, "get", side_effect=fake_get):
            t = self.src.table()
        self.assertEqual(seen, ["https://soloqvalorant.com/arena"])
        self.assertEqual(len(t["filas"]), 4)

    def test_never_api_and_only_its_host(self):
        with self.assertRaisesRegex(ValueError, "/api/"):
            base.check_public("https://soloqvalorant.com/api/players", self.src.allowed_hosts)
        with self.assertRaisesRegex(ValueError, "fuera"):
            base.check_public("https://evil.example/arena", self.src.allowed_hosts)
        with self.assertRaises(ValueError):
            self.src.get("https://soloqvalorant.com/api/arena")

    def test_block_is_not_forced(self):
        calls = []

        def blocked(*a, **k):
            calls.append(1)
            raise urllib.error.HTTPError("https://soloqvalorant.com/arena", 403, "Forbidden", {}, io.BytesIO())
        with mock.patch("urllib.request.urlopen", side_effect=blocked):
            with self.assertRaises(sources.SourceBlocked):
                self.src.get("https://soloqvalorant.com/arena")
        self.assertEqual(len(calls), 1)

    def test_changed_page_is_a_clear_error(self):
        with mock.patch.object(self.src, "get", return_value="<html>nada</html>"):
            with self.assertRaisesRegex(RuntimeError, "cambió"):
                self.src.fetch_raw()

    def test_load_raw_and_normalized(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        raw = os.path.join(tmp, "tabla.json")
        with open(raw, "w", encoding="utf-8") as fh:
            json.dump({"leido": "2026-11-19T00:00:00Z", "tablas": TODAY}, fh)
        t = self.src.load(raw)
        self.assertEqual(len(t["filas"]), 4)
        again = os.path.join(tmp, "norm.json")
        sources.save(t, again)
        self.assertEqual(self.src.load(again)["filas"], t["filas"])


class Diff(unittest.TestCase):
    def test_changes_since_yesterday(self):
        src = sources.get("soloqvalorant")
        today = {"filas": src.normalize({"tablas": TODAY})}
        before = {"filas": src.normalize({"tablas": YESTERDAY})}
        d = {r["id"]: r for r in sources.diff(today, before)}
        g = d["guardy-pro"]
        self.assertEqual((g["sube"], g["hoy_v"], g["hoy_d"], g["racha"]), (3, 11, 3, "3W"))
        self.assertEqual(d["abuela-casual"]["nuevo"], True)
        self.assertEqual(d["abuela-casual"]["peor_racha_d"], 6)
        self.assertEqual([r["id"] for r in sources.top(today["filas"], "pro", 10)], ["guardy-pro", "horcus-pro"])


class Clips(unittest.TestCase):
    def test_list_clips_last_24h_most_viewed_first(self):
        src = sources.get("soloqvalorant")
        table = {"filas": src.normalize({"tablas": TODAY})}
        now = time.time()

        def lister(url, limit=40):
            if "guardyval/clips" in url and "twitch" in url:
                return [{"title": "ACE", "view_count": 50, "timestamp": now - 3600, "url": "https://clip/1"},
                        {"title": "viejo", "view_count": 999, "timestamp": now - 3 * 86400, "url": "https://clip/2"}]
            if "kick.com/abuela" in url:
                return [{"title": "lol", "view_count": 80, "timestamp": now - 60, "url": "https://clip/3"}]
            return []
        clips = sources.list_clips(src, table, lister=lister)
        self.assertEqual([c["titulo"] for c in clips], ["lol", "ACE"])
        self.assertEqual(clips[1]["plataforma"], "twitch")
        self.assertEqual(sources.clip_name(3, clips[1]), "03_guardyval_ace.mp4")

    def test_selection(self):
        self.assertEqual(sources.parse_selection("top:3", 10), [0, 1, 2])
        self.assertEqual(sources.parse_selection("4, 7", 10), [4, 7])
        with self.assertRaises(ValueError):
            sources.parse_selection("12", 10)

    def test_unknown_source(self):
        with self.assertRaisesRegex(ValueError, "No hay una fuente"):
            sources.get("otra")


if __name__ == "__main__":
    unittest.main()
