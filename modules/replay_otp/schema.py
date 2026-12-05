"""Parameters of replay_otp and their validation (messages for the user)."""
from __future__ import annotations

from dataclasses import dataclass, field

from modules.editing import effects
from modules.replay_otp import lcu, plan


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
        if problems:
            raise ValueError(" ".join(problems))
        return self
