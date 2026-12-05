"""The League client's local API (LCU): Riot ID lookup, match history, game
detail and timeline, rank, champion names and the replay download.

Port and password come from the client's lockfile (`name:pid:port:password:
protocol`); the user is `riot` and the certificate is self-signed, so HTTPS
is not verified (it only talks to 127.0.0.1). The password is never printed
or stored.
"""
from __future__ import annotations

import base64
import json
import os
import ssl
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

LOCKFILE = os.environ.get("REELFORGE_LOL_LOCKFILE", r"C:\Riot Games\League of Legends\lockfile")
GAME_CFG = os.environ.get("REELFORGE_LOL_GAME_CFG", r"C:\Riot Games\League of Legends\Config\game.cfg")

# Ranked queues: solo/duo and flex.
QUEUES = {"solo": (420,), "flex": (440,), "ambas": (420, 440)}
QUEUE_NAMES = {420: "Solo/Dúo", 440: "Flex"}
# Client phases where a replay can open (not queueing, in champ select or in a game).
IDLE_PHASES = {"None", "Lobby", "EndOfGame", "PreEndOfGame", "WaitingForStats"}
# The component the client's own replay button sends.
COMPONENT = {"componentType": "replay-button_match-history"}


class ClientError(RuntimeError):
    """The client is closed or answered with an error (the message is for the user)."""


def _ctx() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


class Client:
    def __init__(self, lockfile: str = LOCKFILE):
        try:
            with open(lockfile, encoding="utf-8") as f:
                parts = f.read().strip().split(":")
        except OSError:
            raise ClientError("El cliente de League no está abierto (no hay lockfile en "
                              f"{lockfile}). Ábrelo y deja la sesión iniciada.") from None
        if len(parts) < 5:
            raise ClientError("El lockfile del cliente no tiene el formato esperado.")
        self.port = parts[2]
        self._auth = "Basic " + base64.b64encode(f"riot:{parts[3]}".encode()).decode()
        self._ctx = _ctx()

    def request(self, method: str, path: str, body=None, timeout: float = 90):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"https://127.0.0.1:{self.port}{path}", data=data, method=method,
                                     headers={"Authorization": self._auth, "Content-Type": "application/json",
                                              "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, context=self._ctx, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("message", detail)
            except (ValueError, AttributeError):
                pass
            raise ClientError(f"El cliente respondió {exc.code} a {method} {path.split('?')[0]}: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            raise ClientError(f"No se pudo hablar con el cliente ({exc}). ¿Sigue abierto?") from None
        return json.loads(raw) if raw.strip() else None

    def get(self, path: str, **kw):
        return self.request("GET", path, **kw)

    def post(self, path: str, body=None, **kw):
        return self.request("POST", path, body if body is not None else {}, **kw)

    # ------------------------------------------------------------- lookups
    def puuid(self, riot_id: str) -> str:
        name, tag = split_riot_id(riot_id)
        q = urllib.parse.urlencode({"gameName": name, "tagLine": tag})
        found = self.get(f"/lol-summoner/v1/alias/lookup?{q}")
        if not found or not found.get("puuid"):
            raise ClientError(f"No existe el Riot ID {riot_id} (o no es de LAN).")
        return found["puuid"]

    def history(self, puuid: str, count: int = 20) -> list[dict]:
        data = self.get(f"/lol-match-history/v1/products/lol/{puuid}/matches?begIndex=0&endIndex={count}")
        return ((data or {}).get("games") or {}).get("games") or []

    def game(self, game_id: int) -> dict:
        return self.get(f"/lol-match-history/v1/games/{game_id}")

    def timeline(self, game_id: int) -> dict:
        return self.get(f"/lol-match-history/v1/game-timelines/{game_id}")

    def rank(self, puuid: str) -> dict:
        """{queue: {tier, division, lp, wins, losses}} for solo/duo and flex."""
        data = self.get(f"/lol-ranked/v1/ranked-stats/{puuid}") or {}
        out = {}
        for key, name in (("RANKED_SOLO_5x5", "solo"), ("RANKED_FLEX_SR", "flex")):
            q = (data.get("queueMap") or {}).get(key) or {}
            if q.get("tier"):
                division = q.get("division") or ""
                out[name] = {"tier": q["tier"], "division": "" if division == "NA" else division,
                             "lp": q.get("leaguePoints", 0), "wins": q.get("wins", 0), "losses": q.get("losses", 0)}
        return out

    def champions(self) -> list[dict]:
        return [c for c in self.get("/lol-game-data/assets/v1/champion-summary.json") if c.get("id", -1) > 0]

    # ------------------------------------------------------------- replays
    def replay_state(self, game_id: int) -> dict | None:
        try:
            return self.get(f"/lol-replays/v1/metadata/{game_id}")
        except ClientError as exc:
            if "404" in str(exc):
                return None
            raise

    def prepare_replay(self, game: dict, on_state=None, timeout: float = 600) -> dict:
        """Creates the metadata, downloads the .rofl if needed and returns once
        the state is `watch`. Raises ClientError on a state that can't be watched."""
        gid = game["gameId"]
        meta = self.replay_state(gid)
        if meta is None:
            version = ".".join(str(game["gameVersion"]).split(".")[:2])
            self.post(f"/lol-replays/v1/metadata/{gid}/create/gameVersion/{version}"
                      f"/gameType/CLASSIC/queueId/{game['queueId']}")
        t0 = time.time()
        asked = False
        while time.time() - t0 < timeout:
            meta = self.replay_state(gid) or {}
            state = meta.get("state", "")
            if on_state:
                on_state(meta)
            if state == "watch":
                return meta
            if state == "download" and not asked:
                self.post(f"/lol-replays/v1/rofls/{gid}/download", COMPONENT)
                asked = True
            elif state in ("incompatible", "missingOrExpired", "error", "lost", "unsupported"):
                raise ClientError(f"La repetición de la partida {gid} no se puede ver (estado «{state}»). "
                                  "Solo sirven partidas del parche actual.")
            time.sleep(1.0)
        raise ClientError(f"La repetición de la partida {gid} no terminó de bajar en {timeout:.0f} s.")

    def phase(self) -> str:
        return self.get("/lol-gameflow/v1/gameflow-phase") or "None"

    def assert_idle(self) -> None:
        """Refuses while the user is queueing, in champion select or in a game:
        the replay would fight the real game for the screen and port 2999."""
        phase = self.phase()
        if phase not in IDLE_PHASES:
            raise ClientError(f"Estás en una partida o en cola (fase «{phase}» del cliente). "
                              "La repetición se abre cuando el cliente está fuera de partida.")

    def watch(self, game_id: int) -> None:
        self.assert_idle()
        self.post(f"/lol-replays/v1/rofls/{game_id}/watch", COMPONENT)


def split_riot_id(riot_id: str) -> tuple[str, str]:
    if "#" not in riot_id:
        raise ValueError(f"El Riot ID tiene que llevar el tag: «nombre#TAG» (llegó «{riot_id}»).")
    name, tag = riot_id.rsplit("#", 1)
    if not name.strip() or not tag.strip():
        raise ValueError(f"Riot ID incompleto: «{riot_id}».")
    return name.strip(), tag.strip()


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKD", text or "")
    return "".join(c for c in text if c.isalnum() and not unicodedata.combining(c)).lower()


def find_champion(champions: list[dict], name: str) -> dict:
    """The champion by its name or alias, ignoring case, accents, spaces and
    apostrophes («kaisa», «Kai'Sa», «wukong», «MonkeyKing»)."""
    key = _norm(name)
    for c in champions:
        if key in (_norm(c.get("name", "")), _norm(c.get("alias", ""))):
            return c
    close = [c for c in champions if _norm(c.get("name", "")).startswith(key) or _norm(c.get("alias", "")).startswith(key)]
    if len(close) == 1:
        return close[0]
    raise ValueError(f"No encuentro el campeón «{name}».")


def replay_api_enabled(cfg_path: str = GAME_CFG) -> bool:
    """True when game.cfg has EnableReplayApi=1 (the game reads it on launch)."""
    try:
        with open(cfg_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.strip().lower().startswith("enablereplayapi"):
                    return line.split("=", 1)[1].strip() == "1"
    except OSError:
        pass
    return False


def enable_replay_api(cfg_path: str = GAME_CFG) -> str:
    """Sets EnableReplayApi=1 in game.cfg, keeping a copy (game.cfg.reelforge.bak)
    the first time. Returns the backup path. Only called when the user asks."""
    with open(cfg_path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    backup = cfg_path + ".reelforge.bak"
    if not os.path.exists(backup):
        with open(backup, "w", encoding="utf-8") as f:
            f.write(text)
    lines = text.splitlines()
    done = False
    for i, line in enumerate(lines):
        if line.strip().lower().startswith("enablereplayapi"):
            lines[i] = "EnableReplayApi=1"
            done = True
    if not done:
        idx = next((i for i, l in enumerate(lines) if l.strip().lower() == "[general]"), None)
        if idx is None:
            lines = ["[General]", "EnableReplayApi=1"] + lines
        else:
            lines.insert(idx + 1, "EnableReplayApi=1")
    with open(cfg_path, "w", encoding="utf-8", newline="\r\n") as f:
        f.write("\n".join(lines) + "\n")
    return backup
