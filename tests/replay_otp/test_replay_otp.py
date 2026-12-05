"""replay_otp without the client or the network: game filters and summaries,
the recording plan, the OTP choice, the FFmpeg commands, the game.cfg switch
and the validation."""
import os
import tempfile
import unittest

from modules.replay_otp import lcu, opgg, plan, render
from modules.replay_otp.schema import ReplayOtpParams

ME = "puuid-me"


def _part(pid, team, champ, lane, role, k=0, d=0, a=0, win=False):
    return {"participantId": pid, "teamId": team, "championId": champ,
            "timeline": {"lane": lane, "role": role},
            "stats": {"kills": k, "deaths": d, "assists": a, "win": win,
                      "totalMinionsKilled": 200, "neutralMinionsKilled": 10}}


def _game():
    lanes = [("TOP", "SOLO"), ("JUNGLE", "NONE"), ("MIDDLE", "SOLO"), ("BOTTOM", "CARRY"), ("BOTTOM", "SUPPORT")]
    parts, idents = [], []
    for i, (lane, role) in enumerate(lanes * 2):
        pid = i + 1
        team = 100 if pid <= 5 else 200
        champ = 99 if pid == 8 else 1000 + pid
        parts.append(_part(pid, team, champ, lane, role, *((13, 6, 21, True) if pid == 8 else (0, 0, 0, team == 200))))
        idents.append({"participantId": pid, "player": {"puuid": ME if pid == 8 else f"p{pid}",
                                                        "gameName": "eapc" if pid == 8 else f"x{pid}", "tagLine": "LAN"}})
    return {"gameId": 42, "gameCreationDate": "2026-12-04T01:54:00.000Z", "queueId": 440, "gameDuration": 2072,
            "gameVersion": "16.23.841.8428", "participants": parts, "participantIdentities": idents}


NAMES = {99: "Lux", 1003: "Viktor", 1001: "Illaoi"}


class GamesTest(unittest.TestCase):
    def test_position_aliases(self):
        self.assertEqual(plan.position("Medio"), "mid")
        self.assertEqual(plan.position("bot"), "adc")
        self.assertIsNone(plan.position(None))
        with self.assertRaises(ValueError):
            plan.position("centro")

    def test_filter_history_by_champion_queue_and_lane(self):
        hist = [
            {"gameId": 1, "queueId": 440, "gameCreation": 10, "participants": [_part(1, 200, 99, "MIDDLE", "SOLO")]},
            {"gameId": 2, "queueId": 440, "gameCreation": 30, "participants": [_part(1, 200, 99, "BOTTOM", "CARRY")]},
            {"gameId": 3, "queueId": 2400, "gameCreation": 40, "participants": [_part(1, 200, 99, "MIDDLE", "SOLO")]},
            {"gameId": 4, "queueId": 420, "gameCreation": 20, "participants": [_part(1, 200, 99, "MIDDLE", "SOLO")]},
            {"gameId": 5, "queueId": 420, "gameCreation": 50, "participants": [_part(1, 200, 7, "MIDDLE", "SOLO")]},
        ]
        self.assertEqual([g["gameId"] for g in plan.filter_history(hist, 99, (420, 440), "mid")], [4, 1])
        self.assertEqual([g["gameId"] for g in plan.filter_history(hist, 99, (420, 440), None)], [2, 4, 1])
        self.assertEqual([g["gameId"] for g in plan.filter_history(hist, 99, (440,), "adc")], [2])

    def test_summary_finds_lane_opponent_and_rivals(self):
        s = plan.summary(_game(), ME, NAMES)
        self.assertEqual((s["riot_id"], s["champion"], s["kda"], s["win"]), ("eapc#LAN", "Lux", "13/6/21", True))
        self.assertEqual(s["lane_opponent"], "Viktor")
        self.assertEqual(len(s["opponents"]), 5)
        self.assertEqual(s["opponents"][0], "Illaoi")
        self.assertEqual(s["cs"], 210)

    def test_credit(self):
        rank = {"solo": {"tier": "CHALLENGER", "division": "", "lp": 1831}}
        c = plan.credit(plan.summary(_game(), ME, NAMES), rank, "riot_id")
        self.assertEqual((c["rank"]["lp"], c["rank_queue"], c["result"], c["position"]), (1831, "solo", "victoria", "middle"))


class WindowsTest(unittest.TestCase):
    TL = {"frames": [{"events": [
        {"type": "CHAMPION_KILL", "timestamp": 100000, "killerId": 8, "victimId": 3, "assistingParticipantIds": []},
        {"type": "CHAMPION_KILL", "timestamp": 105000, "killerId": 9, "victimId": 2, "assistingParticipantIds": [8]},
        {"type": "CHAMPION_KILL", "timestamp": 300000, "killerId": 3, "victimId": 8, "assistingParticipantIds": []},
        {"type": "BUILDING_KILL", "timestamp": 310000},
    ]}]}

    def test_events_of_the_player(self):
        self.assertEqual(plan.events(self.TL, 8), [(100.0, "kill"), (105.0, "assist")])
        self.assertEqual(plan.events(self.TL, 8, plan.ALL_KINDS)[-1], (300.0, "death"))

    def test_windows_join_and_widen_to_the_minimum(self):
        w = plan.windows([(100.0, "kill"), (105.0, "assist")], 2000, min_s=10, max_s=300)
        self.assertEqual(w, [{"start": 90.0, "end": 109.0, "events": ["kill", "assist"]}])
        w = plan.windows([(100.0, "kill")], 2000, min_s=40, max_s=300)
        self.assertEqual((w[0]["start"], w[0]["end"]), (70.0, 104.0))   # widened up to 30 s before

    def test_windows_drop_the_weakest_past_the_maximum(self):
        evts = [(100.0 * i, "assist") for i in range(1, 30)] + [(5000.0, "kill")]
        w = plan.windows(evts, 6000, min_s=10, max_s=60)
        self.assertLessEqual(sum(x["end"] - x["start"] for x in w), 60)
        self.assertIn("kill", [e for x in w for e in x["events"]])
        self.assertEqual(w, sorted(w, key=lambda x: x["start"]))

    def test_no_events_no_windows(self):
        self.assertEqual(plan.windows([], 2000), [])


class OpggTest(unittest.TestCase):
    @staticmethod
    def _row(name, play, tier, lp, division=1):
        return {"summoner": {"game_name": name, "tagline": "LAN", "league_stats": [
            {"game_type": "FLEXRANKED", "tier_info": {"tier": "CHALLENGER", "division": 1, "lp": 9999}},
            {"game_type": "SOLORANKED", "tier_info": {"tier": tier, "division": division, "lp": lp}}]},
            "most_champion_stat": {"play": play}}

    def test_best_rank_among_those_who_play_it_most(self):
        rows = [self._row("a", 900, "DIAMOND", 50, 2), self._row("b", 800, "MASTER", 120),
                self._row("c", 700, "MASTER", 300), self._row("d", 10, "CHALLENGER", 1500)]
        self.assertEqual(opgg.pick(rows, top=3)["riot_id"], "c#LAN")      # d plays it too little
        self.assertEqual(opgg.pick(rows, top=4)["riot_id"], "d#LAN")

    def test_division_counts_before_lp(self):
        self.assertGreater(opgg.rank_key({"tier": "DIAMOND", "division": 1, "lp": 0}),
                           opgg.rank_key({"tier": "DIAMOND", "division": 2, "lp": 99}))

    def test_empty(self):
        with self.assertRaises(RuntimeError):
            opgg.pick([])


class RenderTest(unittest.TestCase):
    def test_capture_is_screen_to_nvenc_without_audio(self):
        cmd = render.capture_command("x.mp4", 12.5)
        joined = " ".join(cmd)
        self.assertIn("ddagrab=output_idx=0:framerate=60:draw_mouse=0", joined)
        self.assertIn("-t 12.500", joined)
        self.assertIn("-an", cmd)

    def test_guide_fills_1080x1240_with_color(self):
        g = render.guide_graph("vivid")
        self.assertIn("crop=1080:1240:0:340", g)
        self.assertTrue(g.endswith("[out]"))
        self.assertIn("eq=saturation", g)                       # the editing look
        fg = int(1080 * render.GUIDE_SCALE / 2 + 0.5) * 2       # vertical_convert's clip width
        self.assertGreaterEqual(fg * 9 // 16, 1240)             # tall enough: no blurred bands

    def test_guide_neutral_has_no_color_chain(self):
        g = render.guide_graph("neutral")
        self.assertIn("crop=1080:1240:0:340,format=yuv420p", g)

    def test_concat_list_escapes(self):
        self.assertEqual(render.concat_list([r"C:\a\b's.mp4"]), "file 'C:/a/b'\\''s.mp4'\n")


class ClientHelpersTest(unittest.TestCase):
    CHAMPS = [{"id": 145, "name": "Kai'Sa", "alias": "Kaisa"}, {"id": 62, "name": "Wukong", "alias": "MonkeyKing"},
              {"id": 99, "name": "Lux", "alias": "Lux"}]

    def test_find_champion(self):
        self.assertEqual(lcu.find_champion(self.CHAMPS, "kaisa")["id"], 145)
        self.assertEqual(lcu.find_champion(self.CHAMPS, "Kai'Sa")["id"], 145)
        self.assertEqual(lcu.find_champion(self.CHAMPS, "monkeyking")["id"], 62)
        with self.assertRaises(ValueError):
            lcu.find_champion(self.CHAMPS, "Teemo")

    def test_split_riot_id(self):
        self.assertEqual(lcu.split_riot_id("eapc#LAN"), ("eapc", "LAN"))
        self.assertEqual(lcu.split_riot_id("a#b#LAN"), ("a#b", "LAN"))
        with self.assertRaises(ValueError):
            lcu.split_riot_id("eapc")

    def test_enable_replay_api_keeps_a_copy(self):
        with tempfile.TemporaryDirectory() as d:
            cfg = os.path.join(d, "game.cfg")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write("[General]\nEnableReplayApi=0\nWindowMode=0\n")
            self.assertFalse(lcu.replay_api_enabled(cfg))
            backup = lcu.enable_replay_api(cfg)
            self.assertTrue(lcu.replay_api_enabled(cfg))
            with open(backup, encoding="utf-8") as f:
                self.assertIn("EnableReplayApi=0", f.read())
            with open(cfg, encoding="utf-8") as f:
                self.assertIn("WindowMode=0", f.read())

    def test_refuses_to_open_a_replay_in_game(self):
        class Fake(lcu.Client):
            def __init__(self, phase):
                self._phase, self.posted = phase, []

            def get(self, path, **kw):
                return self._phase

            def post(self, path, body=None, **kw):
                self.posted.append(path)

        busy = Fake("InProgress")
        with self.assertRaises(lcu.ClientError):
            busy.watch(1)
        self.assertEqual(busy.posted, [])
        idle = Fake("Lobby")
        idle.watch(1)
        self.assertEqual(idle.posted, ["/lol-replays/v1/rofls/1/watch"])

    def test_closed_client(self):
        with self.assertRaises(lcu.ClientError):
            lcu.Client(os.path.join(tempfile.gettempdir(), "no-existe", "lockfile"))


class SchemaTest(unittest.TestCase):
    def test_valid(self):
        p = ReplayOtpParams(champion="Lux", riot_id="eapc#LAN", position="medio").validate()
        self.assertEqual(p.position, "mid")

    def test_problems_together(self):
        with self.assertRaises(ValueError) as cm:
            ReplayOtpParams(champion="Lux", riot_id="eapc", queue="aram", look="sepia", min_s=500, max_s=100).validate()
        msg = str(cm.exception)
        for part in ("tag", "Cola", "Look", "duración"):
            self.assertIn(part, msg)


if __name__ == "__main__":
    unittest.main()
