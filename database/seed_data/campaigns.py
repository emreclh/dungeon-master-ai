"""
Kampanya şablonları (seed) — `stories/builtin/*.json` dosyalarından üretilir.

İçerik burada değil, hikâye dosyalarındadır (biçim: docs/HIKAYE_FORMATI.md, yükleyici: engine/story_loader.py).
"""
from engine.story import STORIES
from engine.story_loader import campaign_row

CAMPAIGN_TEMPLATES = [campaign_row(s) for s in STORIES.values() if s.get("source") == "builtin"]
