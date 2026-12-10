"""
Hikâye Motoru — kampanyaların oynanabilir iskeleti (kampanyalar dosyadan yüklenir).

Her kampanya için:
  - Konum haritası (çıkışlar, NPC'ler, ortam etiketleri, güvenli bölge, giriş koşulu)
  - Aşamalar (başlık, hedef, ipucu) ve bir sonraki aşamanın tetikleyicisi
  - Final boss'u (karakter seviyesine göre ölçeklenir)
  - İki farklı son ve epilogları

Tasarım prensibi: Ana hikâye hattını kod yönetir (dosyadaki veriye göre), LLM sadece anlatır.
Konum değişimi, aşama ilerlemesi ve boss savaşı tamamen bu modül tarafından yönetilir.
"""
from __future__ import annotations

import random
import re
import uuid
from typing import Optional

from engine import story_loader

# ──────────────────────────────────────────────────────────────
#  Türkçe metin normalleştirme (eşleştirme için)
# ──────────────────────────────────────────────────────────────
_TR_MAP = str.maketrans({
    "İ": "i", "I": "i", "ı": "i", "Ş": "s", "ş": "s", "Ğ": "g", "ğ": "g",
    "Ü": "u", "ü": "u", "Ö": "o", "ö": "o", "Ç": "c", "ç": "c", "Â": "a", "â": "a",
    "'": " ", "’": " ",
})


def normalize(text: str) -> str:
    return " ".join((text or "").translate(_TR_MAP).lower().split())


TIME_CYCLE = ["şafak", "sabah", "öğle", "ikindi", "akşam", "gece"]
WEATHERS = ["bulutlu", "sisli", "yağmurlu", "açık", "rüzgarlı", "çiseleyen"]

# ──────────────────────────────────────────────────────────────
#  Kampanyalar (anahtar: Campaign.theme = hikâye dosyasındaki campaign.id)
#  Tanımlar kodda değil; stories/builtin/*.json (yerleşik) ve kullanıcı klasöründeki dosyalardan gelir.
#  Biçim: docs/HIKAYE_FORMATI.md · okuma/doğrulama: engine/story_loader.py · ekleme/silme: engine/story_library.py
# ──────────────────────────────────────────────────────────────
STORIES: dict[str, dict] = story_loader.load_builtin()
DEFAULT_STORY = "dark_fantasy"


def register(story: dict) -> None:
    """Kullanıcı hikâyesini motora ekler ya da günceller (doğrulanmış iç yapı)."""
    STORIES[story["id"]] = story


def unregister(story_id: str) -> None:
    if STORIES.get(story_id, {}).get("source") != "builtin":
        STORIES.pop(story_id, None)


def npc_aliases(story: dict, npc_key: str) -> list[str]:
    """NPC'nin metinde nasıl anılabileceği (normalize): dosyadaki aliases + tam ad + kısa ad."""
    n = story["npcs"].get(npc_key)
    if not n:
        return [npc_key]
    from engine.options import short_name
    short = short_name(n["name"])
    names = [normalize(a).strip("().,\"") for a in [*n["aliases"], n["name"], short, short.split()[-1]]]
    return [a for a in dict.fromkeys(names) if len(a) > 2]


def npc_secret(theme: str, npc_key: str) -> Optional[dict]:
    """NPC'nin sırrı: {"dc", "tell": belirti, "secret": gerçek}. Sırlar ana hikâyeyi ilerletmez."""
    return ((STORIES.get(theme) or {}).get("npcs", {}).get(npc_key) or {}).get("secret")


# Yan görev ödülü: altın + XP + (eşyalı görevlerde) Şifa İksiri + verenle ilişki +15.
STAGE_XP = 100      # her aşama ilerlemesinde verilen görev XP'si
NPC_MEET_XP = 25    # önemli bir NPC ile ilk konuşma


# ──────────────────────────────────────────────────────────────
#  Erişim yardımcıları
# ──────────────────────────────────────────────────────────────
def get_story(theme: Optional[str]) -> dict:
    return STORIES.get(theme or "", STORIES[DEFAULT_STORY])


def data(text: Optional[str]) -> str:
    """Hikâye dosyasından gelen metni anlatıcı (LLM) bağlamında VERİ olarak işaretler: «…». Dosya metinlerinden bu
    işaretler yüklerken temizlenir; sistem mesajı «» içindeki talimatlara uyulmamasını söyler (engine/llm.py)."""
    return f"«{text}»" if text else ""


def get_location(story: dict, key: str) -> dict:
    return story["locations"].get(key) or story["locations"][story["start"]]


def stage_info(story: dict, stage: int, plot_points: Optional[list] = None) -> dict:
    """Aşamanın başlığı, açıklaması (Campaign kaydından; yoksa hikâyeden) ve hedefi."""
    st = story["stages"].get(stage, {})
    title, desc = st.get("title", ""), st.get("description", "")
    for pp in plot_points or []:
        if pp.get("stage") == stage:
            title, desc = pp.get("title", ""), pp.get("description", "")
    return {"stage": stage, "title": title, "description": desc, "objective": st.get("objective", "")}


def can_enter(story: dict, loc_key: str, stage: int, met_npcs: list[str],
              visited: Optional[list[str]] = None, opened: Optional[list] = None) -> tuple[bool, str]:
    """opened: insan GM'in açtığı yollar."""
    loc = story["locations"].get(loc_key)
    if not loc:
        return False, "Böyle bir yer yok."
    if loc_key in (opened or []):
        return True, ""
    if stage < loc.get("min_stage", 1):
        return False, loc.get("locked_hint", "Bu yol henüz kapalı.")
    req = loc.get("requires_npc")
    if req and req not in (met_npcs or []):
        return False, loc.get("locked_hint", "Bu yol henüz kapalı.")
    req_v = loc.get("requires_visit")
    if req_v and req_v not in (visited or []):
        return False, loc.get("locked_hint", "Bu yol henüz kapalı.")
    return True, ""


def location_view(story: dict, loc_key: str, stage: int, met_npcs: list[str],
                  npc_lookup: Optional[dict] = None, boss_defeated: bool = False,
                  visited: Optional[list[str]] = None, relations: Optional[dict] = None,
                  minibosses_defeated: Optional[list[str]] = None, opened: Optional[list] = None) -> dict:
    """Arayüz için konum özeti: çıkışlar (kilit durumu) ve NPC'ler (relations: ilişki puanı/kademe)."""
    loc = get_location(story, loc_key)
    exits = []
    for ek in loc.get("exits", []):
        ok, hint = can_enter(story, ek, stage, met_npcs, visited, opened)
        exits.append({"key": ek, "name": story["locations"][ek]["name"], "open": ok, "hint": hint,
                      "visited": ek in (visited or [])})
    boss_key = story["boss"]["key"]
    npcs = []
    for nk in loc.get("npcs", []):
        if nk == boss_key:
            continue  # boss konuşulacak biri değil
        info = (npc_lookup or {}).get(nk, {})
        rel = (relations or {}).get(nk, {"score": 0, "tier": "neutral", "label": "nötr"})
        npcs.append({"key": nk, "name": info.get("name", nk), "role": info.get("role", ""),
                     "met": nk in (met_npcs or []), "relation": rel})
    return {
        "key": loc_key if loc_key in story["locations"] else story["start"],
        "name": loc["name"], "description": loc["desc"], "safe": loc.get("safe", False),
        "exits": exits, "npcs": npcs,
        "miniboss": ({"name": loc["miniboss"]["name"], "icon": loc["miniboss"].get("icon", "👹")}
                     if loc.get("miniboss") and loc["miniboss"]["key"] not in (minibosses_defeated or []) else None),
    }


def map_layout(story: dict) -> dict:
    """Konumların sabit şema koordinatları: x = başlangıçtan uzaklık (BFS katmanı), y = katmandaki sıra.
    Tüm harita üzerinden hesaplanır; keşfedildikçe yeni düğümler eklense de eskilerin yeri değişmez."""
    locs = story["locations"]
    depth, order = {story["start"]: 0}, [story["start"]]
    for k in order:
        for ek in locs[k].get("exits", []):
            if ek in locs and ek not in depth:
                depth[ek] = depth[k] + 1
                order.append(ek)
    for k in locs:                       # bağlantısız konum (olmamalı) en sona
        depth.setdefault(k, max(depth.values()) + 1)
        if k not in order:
            order.append(k)
    layers: dict = {}
    for k in order:
        layers.setdefault(depth[k], []).append(k)
    rows = max(len(v) for v in layers.values())
    pos = {}
    for d, keys in layers.items():
        off = (rows - len(keys)) / 2
        for i, k in enumerate(keys):
            pos[k] = (d, off + i)
    return {"pos": pos, "cols": max(layers) + 1, "rows": rows}


def map_view(story: dict, loc_key: str, stage: int, met_npcs: list, visited: Optional[list] = None,
             minibosses_defeated: Optional[list] = None, opened: Optional[list] = None) -> dict:
    """Konum haritası: ziyaret edilen yerler + oralardan görünen çıkışlar (keşfedilmemiş, "?").
    {nodes: [{key, name, x, y, state: current|visited|seen, safe, locked, hint, miniboss}], edges, cols, rows}"""
    locs = story["locations"]
    cur = loc_key if loc_key in locs else story["start"]
    seen_v = [k for k in dict.fromkeys(list(visited or []) + [story["start"], cur]) if k in locs]
    known = list(seen_v)
    for k in seen_v:
        for ek in locs[k].get("exits", []):
            if ek in locs and ek not in known:
                known.append(ek)
    lay = map_layout(story)
    nodes = []
    for k in known:
        x, y = lay["pos"][k]
        st = "current" if k == cur else "visited" if k in seen_v else "seen"
        ok, hint = can_enter(story, k, stage, met_npcs, visited, opened)
        mb = locs[k].get("miniboss")
        nodes.append({"key": k, "name": locs[k]["name"], "x": x, "y": y, "state": st,
                      "safe": bool(locs[k].get("safe")), "locked": not ok, "hint": hint if not ok else "",
                      "miniboss": bool(mb and st != "seen" and mb["key"] not in (minibosses_defeated or []))})
    kset = set(known)
    edges = sorted({tuple(sorted((a, b))) for a in seen_v for b in locs[a].get("exits", []) if b in kset})
    return {"nodes": nodes, "edges": [list(e) for e in edges], "cols": lay["cols"], "rows": lay["rows"],
            "current": cur}


def match_exit(story: dict, loc_key: str, action: str) -> Optional[str]:
    """Serbest metindeki 'X'e git' benzeri ifadeden çıkışı bulur."""
    text = normalize(action)
    move_words = ("git", "gir", "ilerle", "yuru", "don", "in ", "inmek", "cik", "yol al", "sur", "ulas", "kos")
    if not any(w in text + " " for w in move_words):
        return None
    loc = get_location(story, loc_key)
    best, best_len = None, 0
    for ek in loc.get("exits", []):
        name = normalize(story["locations"][ek]["name"])
        tokens = [t for t in name.split() if len(t) > 3]
        if name in text or (tokens and any(t[:5] in text for t in tokens)):
            if len(name) > best_len:
                best, best_len = ek, len(name)
    return best


_SOFT = {"k": "[kg]", "p": "[pb]", "t": "[td]"}


def match_npc(story: dict, loc_key: str, action: str) -> Optional[str]:
    """Bu konumdaki bir NPC'ye hitap edilip edilmediğini bulur."""
    text = normalize(action)
    loc = get_location(story, loc_key)
    for nk in loc.get("npcs", []):
        if nk == story["boss"]["key"]:
            continue
        for alias in npc_aliases(story, nk):
            # kelime başında ara: "ada" adı "odada" içinde eşleşmesin, ekler ("Aldric'e") ve ünsüz yumuşaması
            # ("çırak" → "çırağa") eşleşsin
            stem = re.escape(alias[:-1]) + _SOFT.get(alias[-1], re.escape(alias[-1]))
            if re.search(r"(?<![a-z0-9])" + stem, text):
                return nk
    return None


def check_progress(story: dict, stage: int, kind: str, value: Optional[str]) -> Optional[int]:
    """Bir olay sonraki aşamayı tetikliyorsa yeni aşama numarasını döndürür."""
    nxt = story["stages"].get(stage + 1)
    if not nxt:
        return None
    t_kind, t_val = nxt["trigger"]
    if t_kind == kind and t_val == value:
        return stage + 1
    return None


def already_done(story: dict, stage: int, minibosses: list, found_points: dict, loc_key: str) -> Optional[tuple]:
    """Bir sonraki aşamanın olayı zaten gerçekleştiyse (tür, değer). Ara boss ve keşif bir kereliktir, erken yapıldıysa
    sırası gelince sayılır; konum tetikleyicisi oyuncu o an oradaysa sayılır. Boss konumuna varmak hiç atlanmaz.
    (Doğrulayıcının çözülebilirlik araması bu kurala dayanır.)"""
    nxt = story["stages"].get(stage + 1)
    if not nxt:
        return None
    kind, val = nxt["trigger"]
    done = ((kind == "miniboss" and val in (minibosses or [])) or
            (kind == "explore" and bool((found_points or {}).get(val))) or
            (kind == "location" and val == loc_key and val != story["boss"]["location"]))
    return (kind, val) if done else None


def unfound_points(story: dict, loc_key: str, found_points: Optional[dict]) -> list[tuple[int, dict]]:
    """Konumun henüz bulunmamış ilgi noktaları: [(sıra, nokta)]."""
    found = (found_points or {}).get(loc_key) or []
    pts = (story["locations"].get(loc_key) or {}).get("explore") or []
    return [(i, p) for i, p in enumerate(pts) if i not in found]


def next_time(current: str) -> str:
    try:
        i = TIME_CYCLE.index(current)
    except ValueError:
        return "gece"
    return TIME_CYCLE[(i + 1) % len(TIME_CYCLE)]


def random_weather(current: str) -> str:
    return current if random.random() < 0.6 else random.choice(WEATHERS)


# ──────────────────────────────────────────────────────────────
#  Boss
# ──────────────────────────────────────────────────────────────
def build_boss_enemy(story: dict, level: int) -> dict:
    b = story["boss"]
    hp = b["base_hp"] + b["hp_per_level"] * max(1, level)
    dmg = b["damage"]
    if level >= 4:
        # seviye yükseldikçe boss da sertleşir
        base, plus = dmg.split("+") if "+" in dmg else (dmg, "0")
        dmg = f"{base}+{int(plus) + (level - 2) // 2}"
    return {
        "id": f"{b['key']}_{uuid.uuid4().hex[:6]}",
        "type": b["key"], "name": b["name"], "icon": b.get("icon", "👹"),
        "hp": {"current": hp, "max": hp}, "ac": b["ac"] + (1 if level >= 5 else 0),
        "atk_bonus": 3 + (level + 1) // 2, "damage": dmg,
        "xp": b["xp"] + 50 * level, "loot": {"gold": tuple(b["gold"])},
        "alive": True, "is_boss": True, "flavor": b.get("flavor", ""),
    }


def miniboss_at(story: dict, loc_key: str) -> Optional[dict]:
    return story["locations"].get(loc_key, {}).get("miniboss")


def miniboss_by_key(story: dict, key: str) -> Optional[tuple[str, dict]]:
    for lk, loc in story["locations"].items():
        mb = loc.get("miniboss")
        if mb and mb["key"] == key:
            return lk, mb
    return None


def build_miniboss_enemy(mb: dict, level: int) -> dict:
    """Ara boss: boss gibi seviyeyle ölçeklenir ama daha zayıftır (değerler hikâye tanımında)."""
    hp = mb["base_hp"] + mb["hp_per_level"] * max(1, level)
    return {
        "id": f"{mb['key']}_{uuid.uuid4().hex[:6]}",
        "type": mb["key"], "name": mb["name"], "icon": mb.get("icon", "👹"),
        "hp": {"current": hp, "max": hp}, "ac": mb["ac"],
        "atk_bonus": 2 + (level + 1) // 2, "damage": mb["damage"],
        "xp": mb["xp"], "loot": {"gold": tuple(mb["gold"])},
        "alive": True, "is_miniboss": True, "flavor": mb.get("flavor", ""),
    }


def ending_by_id(story: dict, ending_id: str) -> Optional[dict]:
    return next((e for e in story["endings"] if e["id"] == ending_id), None)


def public_endings(story: dict) -> list[dict]:
    return [{"id": e["id"], "title": e["title"], "description": e["description"]} for e in story["endings"]]
