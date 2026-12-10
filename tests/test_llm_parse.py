"""Test: LLM parse_dm_response fonksiyonu"""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from engine.llm import parse_dm_response, DMResponse
import json

# Test 1: Geçerli JSON parse
raw1 = json.dumps({
    "narration": "Karanlık tavernada ışık titriyor.",
    "options": ["Gir", "Bekle"],
    "dice_check": None
})
r1 = parse_dm_response(raw1)
assert r1.narration == "Karanlık tavernada ışık titriyor."
assert len(r1.options) == 2
print("OK: Geçerli JSON parse")

# Test 2: Dice check ile
raw2 = json.dumps({
    "narration": "Gölge uzanıyor.",
    "options": ["Kaç"],
    "dice_check": {"stat": "DEX", "dc": 13, "reason": "Kaçmak için"}
})
r2 = parse_dm_response(raw2)
assert r2.dice_check is not None
assert r2.dice_check.stat == "DEX"
print("OK: Dice check parse")

# Test 3: Bozuk JSON → fallback
r3 = parse_dm_response("Bu tamamen bozuk")
assert r3.narration
print("OK: Bozuk JSON fallback")

# Test 4: Akan JSON'dan anlatım çıkarma; Markdown yıldızları oyuncuya gitmez
from engine.llm import NarrationExtractor
raw4 = json.dumps({"narration": "Gölge **BotWarrior**'a uzanıyor.\nSessizlik.", "options": ["Kaç", "Savaş"]},
                  ensure_ascii=False)
ex = NarrationExtractor()
shown = "".join(ex.feed(raw4[i:i + 3]) for i in range(0, len(raw4), 3))
rest, resp = ex.finish()
assert "*" not in shown + rest and shown.startswith("Gölge BotWarrior'a uzanıyor.\nSessizlik"), shown
assert "*" not in resp.narration and resp.options == ["Kaç", "Savaş"]
assert ex.emitted == shown
print("OK: Akış çıkarıcı + Markdown temizliği")

print()
print(">>> LLM parse testi BASARILI!")
