"""FFmpeg commands of the module (pure builders; core/ffmpeg_runner runs them).

- capture: the screen (where the replay plays full screen) with ddagrab, the
  GPU's desktop duplication, straight to NVENC: 1920×1080 at 60 fps in real time.
- concat: the recorded stretches joined without re-encoding (same encoder).
- guide: the bottom part of the guides, 1080×1240, with vertical_convert's
  graph (the clip fills the frame, centred on the champion, which the fixed
  camera keeps in the middle) and the editing engine's color (LUT and look).
"""
from __future__ import annotations

import config
from core import ffmpeg_runner
from modules.editing import effects
from modules.vertical_convert.processor import build_filter_complex
from modules.vertical_convert.schema import VerticalConvertParams

FPS = 60
SIZE = (1920, 1080)
GUIDE_W, GUIDE_H = 1080, 1240
CANVAS_H = config.OUTPUT_HEIGHT          # vertical_convert works on 1080×1920
# vertical_convert scales the clip to W × scale wide; a 16:9 clip of height
# GUIDE_H needs scale = GUIDE_H·16 / (9·W). A hair over so it never falls short.
# Bitrate caps: with cq alone a 5-minute vertical weighed 1.07 GB (27 Mbps).
GUIDE_MAXRATE = "16M"
CAPTURE_MAXRATE = "40M"
GUIDE_SCALE = round(GUIDE_H * 16 / (9 * config.OUTPUT_WIDTH) + 0.001, 4)


def capture_command(out: str, seconds: float, output_idx: int = 0, fps: int = FPS) -> list[str]:
    """`seconds` of the screen, without the mouse."""
    enc = ffmpeg_runner.video_encode_flags(crf=16)
    src = f"ddagrab=output_idx={output_idx}:framerate={fps}:draw_mouse=0"
    vf = [] if "h264_nvenc" in enc else ["-vf", "hwdownload,format=bgra,format=yuv420p"]
    cap = ["-maxrate", CAPTURE_MAXRATE, "-bufsize", "80M"] if "h264_nvenc" in enc else []
    return [config.FFMPEG_PATH, "-y", "-f", "lavfi", "-i", src, "-t", f"{seconds:.3f}", *vf,
            *enc, *cap, "-g", str(fps * 2), "-an", out]


def transcode_command(src: str, out: str) -> list[str]:
    """The game recorder's lossless webm to h264, like a screen capture."""
    enc = ffmpeg_runner.video_encode_flags(crf=16)
    cap = ["-maxrate", CAPTURE_MAXRATE, "-bufsize", "80M"] if "h264_nvenc" in enc else []
    return [config.FFMPEG_PATH, "-y", "-i", src, "-an", "-vf", f"fps={FPS},format=yuv420p", *enc, *cap,
            "-g", str(FPS * 2), out]


def concat_command(list_file: str, out: str) -> list[str]:
    return [config.FFMPEG_PATH, "-y", "-f", "concat", "-safe", "0", "-i", list_file,
            "-c", "copy", "-movflags", "+faststart", out]


def concat_list(paths: list[str]) -> str:
    return "".join("file '{}'\n".format(p.replace("\\", "/").replace("'", "'\\''")) for p in paths)


def guide_params(enhance: int = 0) -> VerticalConvertParams:
    """vertical_convert with the clip filling 1240 px of height (no blurred
    bands) and no HUD plate (the replay interface is already hidden)."""
    return VerticalConvertParams(main_clip_scale=GUIDE_SCALE, enhance_intensity=enhance, hud=False)


def guide_graph(look: str = "vivid", lut: str = "", enhance: int = 0) -> str:
    y = (CANVAS_H - GUIDE_H) // 2
    color = effects.color(look, lut)
    tail = f"crop={GUIDE_W}:{GUIDE_H}:0:{y}" + (f",{color}" if color else "") + ",format=yuv420p,setsar=1"
    return build_filter_complex(guide_params(enhance), src="[0:v]", out="[vc]") + f";[vc]{tail}[out]"


def guide_command(master: str, out: str, look: str = "vivid", lut: str = "", enhance: int = 0,
                  seconds: float | None = None) -> list[str]:
    """The vertical with color. Runs with cwd=BASE_DIR (the LUT path is relative)."""
    dur = ["-t", f"{seconds:.3f}"] if seconds else []
    return [config.FFMPEG_PATH, "-y", "-i", master, *dur, "-filter_complex", guide_graph(look, lut, enhance),
            "-map", "[out]", "-an", *ffmpeg_runner.video_encode_flags(crf=18),
            "-maxrate", GUIDE_MAXRATE, "-bufsize", "32M", "-movflags", "+faststart", out]


def frame_command(video: str, t: float, out: str) -> list[str]:
    return [config.FFMPEG_PATH, "-y", "-ss", f"{t:.3f}", "-i", video, "-frames:v", "1", out]
