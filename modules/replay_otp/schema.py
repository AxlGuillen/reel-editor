"""Parameters of replay_otp and their validation (messages for the user)."""
from __future__ import annotations

from dataclasses import dataclass, field

from modules.editing import effects
from modules.replay_otp import lcu, plan

# fieldOfView of the camera: the game uses 40; 28 chosen by Axl (05/12) from
# the 40/32/28/24 sheets: Lux much bigger and the fight still in frame.
DEFAULT_ZOOM = 28.0
RECORDERS = ("pantalla", "juego")


@dataclass
class ReplayOtpParams:
    champion: str
    riot_id: str = ""                 # empty → the OTP from op.gg's ranking
    position: str | None = None       # top / jungla / mid / adc / support
    queue: str = "ambas"              # solo / flex / ambas
    game_id: int | None = None        # empty → only list the games
    sample: bool = False              # record a short sample, not the whole thing
    sample_s: float = 20.0
    before: float = plan.BEFORE_S
    after: float = plan.AFTER_S
    min_s: float = plan.MIN_S
    max_s: float = plan.MAX_S
    kinds: tuple[str, ...] = field(default_factory=lambda: plan.EVENT_KINDS)
    look: str = "vivid"
    lut: str = ""
    enhance: int = 0                  # vertical_convert's enhancement, 0–100
    keep_open: bool = False           # leave the replay open at the end
    output_idx: int = 0               # the monitor where the replay plays
    zoom: float = DEFAULT_ZOOM        # the camera's fieldOfView (the game's own is 40)
    recorder: str = "pantalla"        # pantalla (ddagrab) / juego (the game's recorder)
    borderless_ok: bool = False       # the user's OK to set WindowMode=2 while recording

    def validate(self) -> "ReplayOtpParams":
        problems = []
        if not (self.champion or "").strip():
            problems.append("Falta el campeón.")
        if self.riot_id:
            try:
                lcu.split_riot_id(self.riot_id)
            except ValueError as exc:
                problems.append(str(exc))
        try:
            self.position = plan.position(self.position)
        except ValueError as exc:
            problems.append(str(exc))
        if self.queue not in lcu.QUEUES:
            problems.append(f"Cola desconocida: «{self.queue}». Opciones: {', '.join(lcu.QUEUES)}.")
        bad = [k for k in self.kinds if k not in plan.ALL_KINDS]
        if bad or not self.kinds:
            problems.append(f"Los eventos van de esta lista: {', '.join(plan.ALL_KINDS)}.")
        if not (0 <= self.before <= 60 and 0 <= self.after <= 30):
            problems.append("--antes va de 0 a 60 s y --despues de 0 a 30 s.")
        if not (30 <= self.min_s <= self.max_s <= 900):
            problems.append("La duración va de 30 a 900 s, con el mínimo ≤ el máximo.")
        if not (5 <= self.sample_s <= 60):
            problems.append("La muestra dura de 5 a 60 s.")
        if self.look not in effects.LOOKS:
            problems.append(f"Look desconocido: «{self.look}». Opciones: {', '.join(effects.LOOKS)}.")
        if self.lut and self.lut not in effects.luts():
            problems.append(f"No está el LUT «{self.lut}» en assets/luts.")
        if not (0 <= self.enhance <= 100):
            problems.append("El realce va de 0 a 100.")
        if not (10 <= self.zoom <= 60):
            problems.append("El zoom (fieldOfView) va de 10 a 60; el juego usa 40.")
        if self.recorder not in RECORDERS:
            problems.append(f"La grabadora es «pantalla» o «juego» (llegó «{self.recorder}»).")
        elif self.recorder == "juego" and not self.borderless_ok:
            problems.append("La grabadora del juego necesita WindowMode=2 (sin bordes) mientras graba: "
                            "confírmalo con --sin-bordes (se guarda una copia de game.cfg y se restaura al terminar).")
        if problems:
            raise ValueError(" ".join(problems))
        return self
