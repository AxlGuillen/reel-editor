"""The single montage engine: a video is one JSON file of data, not a script.

spec (load and validate the JSON) → timeline (pure: what is on screen at every
frame) → render (video by pieces + one separate audio pass) → qa.
CLI: `python -m core.montage <video.json> [--check]`. Format in docs/motor.md.
"""
