"""
Zar gerekli mi? — D&D kuralı: sonuç belirsizse ve başarısızlığın bir bedeli varsa zar atılır,
yoksa eylem kendiliğinden başarılı olur.

decide() serbest metinli bir savaş dışı hamle için kararı verir:
  {"roll": bool, "category", "stat", "dc", "reason", "kind"}
kind: "auto" (zarsız) · "risky" (kod kuralı: riskli eylem) · "insight" (sırrı olan NPC'yi sorgulama)

DM'in (LLM) istediği zarlar ayrıca `validate_llm_check` ile doğrulanır; oyuncu düğmeye basarsa atılır
(engine/turn.py → _check_turn). Hikâye ilerlemesi ve kilitli yollar asla bu zarlara bağlanmaz.
"""
from __future__ import annotations

from typing import Optional

from engine import mock_dm
from engine.story import normalize

VALID_STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
LLM_DC_RANGE = (5, 25)
STAT_TR = {"STR": "Güç", "DEX": "Çeviklik", "CON": "Dayanıklılık", "INT": "Zekâ", "WIS": "Sağduyu",
           "CHA": "Karizma"}

# normalize edilmiş (Türkçe harfsiz, küçük) anahtar kelimeler. Tek kelime → kelime başı eşleşmesi
# ("kir" → kır, kırarım…), boşluklu ifade → metin içinde aranır; "=" ile biten → kelimenin tamamı.
_LOCK = ("kilit", "maymuncuk", "tuzak", "kurcala", "zorla ac", "sandigi ac")
_FORCE = ("kir=", "kirar", "kiriyor", "kirmay", "zorla", "kanirt")
_CLIMB = ("tirman", "atla", "sicra", "uzerinden gec", "halatla")
_LIE = ("yalan", "kandir", "blof", "uydur", "rol yap", "kilik degistir")
_THREAT = ("tehdit", "gozdag", "korkut", "sindir")
_PERSUADE = ("ikna", "pazarlik", "rusvet", "yalvar", "razi et")
_INSIGHT = ("yalan mi", "yalan soyl", "dogru mu", "sakl", "sir=", "sirr", "sirlar", "gercegi", "durust", "niyet",
            "sez", "suz", "gozlerine bak", "ne biliyor")
_LOOK = ("ara=", "ariyorum", "incel", "arastir", "bak", "gozlemle", "kesfet", "dinle", "kokla", "kontrol")


def _has(text: str, words) -> bool:
    tokens = text.split()
    for w in words:
        if " " in w:
            if w in text:
                return True
        elif w.endswith("="):
            if w[:-1] in tokens:
                return True
        elif any(t.startswith(w) for t in tokens):
            return True
    return False


def is_looking(action: str) -> bool:
    """Bakınma/arama hamlesi mi? (ilgi noktaları)"""
    return _has(normalize(action), _LOOK)


def decide(action: str, *, npc_key: Optional[str] = None, npc_tier: str = "neutral",
           npc_has_secret: bool = False, safe: bool = True, secret_dc: int = 14) -> dict:
    """Serbest metinli savaş dışı hamle için zar kararı."""
    text = normalize(action)
    category = mock_dm.categorize_action(action)
    if npc_key and category not in ("combat", "stealth"):
        category = "social"
    elif category in ("default", "rest") and _has(text, _LOOK):
        category = "explore"                 # "inceliyorum", "arıyorum"; "kuyuyu incele" dinlenme ("uyu") değildir

    def roll(cat: str, stat: str, dc: int, reason: str, kind: str = "risky") -> dict:
        return {"roll": True, "category": cat, "stat": stat, "dc": dc, "reason": reason, "kind": kind}

    # Sırrı olan NPC'yi sorgulamak: Sağduyu (WIS)
    if npc_key and npc_has_secret and _has(text, _INSIGHT):
        return roll("social", "WIS", secret_dc, "Karşındakinin bir şey saklayıp saklamadığını sezmek", "insight")
    # Yalan / tehdit her zaman; ikna yalnızca isteksiz (soğuk) NPC'de ya da NPC yokken
    if _has(text, _LIE):
        return roll("social", "CHA", 13 + (2 if npc_tier == "cold" else 0), "Yalanını yutturmak")
    if _has(text, _THREAT):
        return roll("social", "CHA", 13 + (2 if npc_tier == "cold" else 0), "Gözdağı vermek")
    if _has(text, _PERSUADE) and (npc_tier == "cold" or not npc_key):
        return roll("social", "CHA", 14 if npc_tier == "cold" else 12, "İsteksiz birini ikna etmek")
    # Kilit/tuzak, zorla açma, tırmanma/atlama
    if _has(text, _LOCK):
        return roll("explore", "DEX", 14, "Kilit ya da tuzakla uğraşmak")
    if _has(text, _FORCE) and not npc_key:
        return roll("move", "STR", 13, "Zor bir engeli kaba kuvvetle aşmak")
    if _has(text, _CLIMB):
        return roll("move", "STR" if "tirman" in text else "DEX", 12, "Tehlikeli tırmanış ya da atlayış")
    # Tehlikeli yerde gizlenme ve arama
    if not safe and category == "stealth":
        return roll("stealth", "DEX", 14, "Düşmanlara yakalanmadan gizlenmek")
    if not safe and not npc_key and (category in ("explore", "magic") or _has(text, _LOOK)):
        return roll("explore", "WIS", 12, "Tehlikeli bir yerde gözden kaçanı fark etmek")
    # Geri kalan her şey (selamlaşma, dost/nötr NPC'den bilgi, eşya alma, güvenli yerde bakınma, yürüme,
    # dinlenme…) kendiliğinden başarılı
    return {"roll": False, "category": category, "stat": None, "dc": None, "reason": "", "kind": "auto"}


def validate_llm_check(dc_hint) -> Optional[dict]:
    """LLM'in dice_check önerisi: izinli nitelik ve ZK 5-25; değilse None (reddedilir)."""
    if not isinstance(dc_hint, dict):
        return None
    stat = str(dc_hint.get("stat", "")).strip().upper()
    if stat not in VALID_STATS:
        return None
    try:
        dc = int(dc_hint.get("dc"))
    except (TypeError, ValueError):
        return None
    if not LLM_DC_RANGE[0] <= dc <= LLM_DC_RANGE[1]:
        return None
    reason = " ".join(str(dc_hint.get("reason") or "").split())[:120] or "Belirsiz bir durum"
    return {"stat": stat, "dc": dc, "reason": reason, "stat_tr": STAT_TR[stat]}


def offer_label(check: dict) -> str:
    return f"🎲 {check.get('stat_tr') or STAT_TR.get(check['stat'], check['stat'])} zarı at (ZK {check['dc']})"
