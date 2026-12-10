"""
Hazır seçenekler — seçenekleri kod üretir, LLM yalnızca cümleleştirir.

candidates(ctx): sahnede gerçekten yapılabilecek hamleler (ara boss/yan görev savaşı, sırrı olan NPC'yi
sorgulama, NPC'ler, açık çıkışlar, keşfedilmemiş nokta, işe yarar keşif büyüleri/sınıf özellikleri, dinlenme).
Her aday: {"kind", "text", "need": [eşleşme kökleri]} — text, tıklanınca motorun tanıyacağı biçimdedir
(match_npc / match_exit / detect_ooc_spell / detect_combat_trigger).

select(): farklı türden en fazla 3 aday; son 3 turda gösterilenler ve oyuncunun son eylemine benzeyenler elenir.
En az 2 anlamlı seçenek yoksa hiç gösterilmez.
validate_llm(): LLM'in yazdığı seçeneklerden yalnızca bir adaya karşılık gelenleri tutar.
"""
from __future__ import annotations

from typing import Optional

from engine.story import normalize

MAX_OPTIONS = 3
MIN_OPTIONS = 2
RECENT_TURNS = 3
_HONORIFICS = {"bey", "hanim", "efendi", "usta", "aga"}

# Önemli olandan önce gelene doğru (aynı türden yalnızca bir seçenek seçilir)
KIND_ORDER = ("fight", "secret", "npc_new", "quest", "exit_new", "explore", "ability", "rest", "npc", "exit")

_FEATURE_TEXT = {
    "divine_sense": "Kötülüğü sez (İlahi Algı)",
    "primeval_awareness": "Doğayı dinle (Kadim Farkındalık)",
    "arcane_recovery": "Zihnimi topla (Gizemli Toparlanma)",
    "lay_on_hands": "Ellerimle iyileş (El ile Şifa)",
}
_HEAL = {"lay_on_hands", "cure_wounds", "mass_cure_wounds"}
_SCENE_SPELLS = {"detect_magic", "divine_sense", "primeval_awareness", "guidance", "light", "zone_of_truth"}


def _stems(text: str) -> set:
    return {w[:5] for w in normalize(text).replace("(", " ").replace(")", " ").replace(",", " ").split()
            if len(w) > 2}


def similar(a: str, b: str) -> bool:
    """Basit kelime örtüşmesi (kökler ilk 5 harf): aynı ya da büyük ölçüde örtüşen ifadeler."""
    sa, sb = _stems(a), _stems(b)
    if not sa or not sb:
        return False
    inter = len(sa & sb)
    return inter / len(sa | sb) >= 0.5 or (inter >= 2 and inter >= min(len(sa), len(sb)))


def short_name(name: str) -> str:
    """"Yaşlı Tüccar Aldric" → "Aldric", "Liman Ağası Halil Bey" → "Halil", "Druid'in Hayaleti" aynen."""
    words = name.split()
    while len(words) > 1 and normalize(words[-1]) in _HONORIFICS:
        words = words[:-1]
    return words[-1] if len(words) >= 3 else " ".join(words)


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]


def _ability_text(ab: dict) -> Optional[str]:
    from engine import spells as sp
    if ab["id"] in _FEATURE_TEXT:
        return _FEATURE_TEXT[ab["id"]]
    s = sp.SPELLS.get(ab["id"])
    if not s or not s.get("words"):
        return None
    w = s["words"][0]
    return f"{s['name']} büyüsünü yap" if normalize(w) == normalize(s["name"]) else f"{_cap(w)} ({s['name']})"


def candidates(ctx) -> list[dict]:
    """ctx: engine.turn._Ctx (story, save, loc, npcs, char, world, campaign)."""
    from engine import abilities
    from engine import side_quests as sq
    from engine import story as story_mod
    from engine.turn import _pending_miniboss, _hidden_spell_here

    out: list[dict] = []
    save, loc, story = ctx.save, ctx.loc, ctx.story
    loc_key = save.location_key
    theme = ctx.campaign.theme if ctx.campaign else ""
    met = set(save.met_npcs or [])
    world = ctx.world

    mb = _pending_miniboss(ctx, loc_key)
    if mb:
        out.append({"kind": "fight", "text": f"{mb['name']} ile savaş: saldır", "need": ["saldi"]})
    elif sq.pending_fight_here(save, story, loc_key):
        out.append({"kind": "fight", "text": "Pusudaki düşmanlara saldır", "need": ["saldi"]})

    revealed = set(world.get("secrets_found") or [])
    for nk in loc.get("npcs", []):
        if nk == story["boss"]["key"] or nk not in ctx.npcs:
            continue
        nm = short_name(ctx.npcs[nk]["name"])
        need = [w[:5] for w in normalize(nm).split() if len(w) > 2][:1] or [normalize(nm)[:5]]
        if nk in met and nk not in revealed and story_mod.npc_secret(theme, nk):
            out.append({"kind": "secret", "text": f"{nm} bir şey saklıyor mu, sez", "need": need + ["sakla"],
                        "npc": nk})
        ready = [q for q in sq.defs(story) if q["giver"] == nk and sq.status(save, q["id"]) == "ready"]
        if ready:
            out.append({"kind": "quest", "text": f"{nm} ile konuş, görevi teslim et", "need": need, "npc": nk})
        out.append({"kind": "npc" if nk in met else "npc_new",
                    "text": f"{nm} ile konuş" if nk in met else f"{nm} ile tanış", "need": need, "npc": nk})

    visited = set(save.visited or [])
    for ek in loc.get("exits", []):
        ok, _ = story_mod.can_enter(story, ek, save.campaign_stage, save.met_npcs or [], save.visited or [],
                                    (save.gm or {}).get("open"))
        if not ok:
            continue
        name = story["locations"][ek]["name"]
        need = [w[:5] for w in normalize(name).split() if len(w) > 3][:2]
        out.append({"kind": "exit" if ek in visited else "exit_new", "text": f"{name} yönüne git",
                    "need": need, "exit": ek})

    explored = set(world.get("explored") or [])
    if loc_key not in explored or _hidden_spell_here(ctx) or \
            story_mod.unfound_points(story, loc_key, world.get("found_points")):
        out.append({"kind": "explore", "text": "Etrafı dikkatle incele", "need": ["incel", "arast", "ara"]})

    hp = ctx.char.get("hp") or {}
    mana = ctx.char.get("mana") or {}
    low_hp = hp.get("current", 1) < 0.5 * max(1, hp.get("max", 1))
    used_here = set((world.get("ooc_used") or {}).get(loc_key, []))
    for ab in abilities.usable_abilities(ctx.char, False):
        if not ab.get("usable") or ab["id"] in used_here:
            continue
        if ab["id"] in _HEAL and not low_hp:
            continue
        if ab["id"] == "arcane_recovery" and mana.get("current", 0) >= 0.5 * max(1, mana.get("max", 1)):
            continue
        if ab["id"] not in _HEAL | _SCENE_SPELLS | {"arcane_recovery"}:
            continue
        text = _ability_text(ab)
        if text and abilities.detect_ooc_spell(ctx.char, text) == ab["id"]:
            out.append({"kind": "ability", "text": text, "need": list(_stems(text))[:3], "ability": ab["id"]})

    if low_hp and loc.get("safe"):
        out.append({"kind": "rest", "text": "Dinlen ve yaralarını sar", "need": ["dinle"]})
    return out


def recent_shown(world: dict) -> list[str]:
    return [o for turn in (world.get("recent_options") or [])[-RECENT_TURNS:] for o in turn]


def _blocked(text: str, recent: list[str], last_action: str) -> bool:
    return any(similar(text, r) for r in recent) or (last_action and similar(text, last_action))


def select(cands: list[dict], recent: list[str], last_action: str = "") -> list[str]:
    """Farklı türden en fazla 3 seçenek; tekrar/benzer olanlar elenir; 2'den azsa boş liste."""
    chosen, kinds = [], set()
    by_kind = sorted(cands, key=lambda c: KIND_ORDER.index(c["kind"]) if c["kind"] in KIND_ORDER else 99)
    for c in by_kind:
        base = c["kind"].replace("_new", "")
        if base in kinds or _blocked(c["text"], recent, last_action):
            continue
        if any(similar(c["text"], x) for x in chosen):
            continue
        chosen.append(c["text"])
        kinds.add(base)
        if len(chosen) >= MAX_OPTIONS:
            break
    return chosen if len(chosen) >= MIN_OPTIONS else []


def _matches(text: str, cand: dict) -> bool:
    n = normalize(text)
    tokens = n.split()
    return all(any(t.startswith(k) or k in n for t in tokens) for k in cand["need"][:1]) if cand["need"] else False


def validate_llm(llm_opts: list, cands: list[dict], recent: list[str], last_action: str = "") -> list[str]:
    """LLM'in seçeneklerinden yalnızca bir adaya karşılık gelen, tekrar etmeyen ve farklı türde olanları tutar."""
    out, used_kinds = [], set()
    for o in llm_opts or []:
        if not isinstance(o, str) or not o.strip():
            continue
        o = " ".join(o.split())[:80]
        cand = next((c for c in cands if _matches(o, c) and c["kind"].replace("_new", "") not in used_kinds), None)
        if not cand or _blocked(o, recent, last_action) or any(similar(o, x) for x in out):
            continue
        out.append(o)
        used_kinds.add(cand["kind"].replace("_new", ""))
        if len(out) >= MAX_OPTIONS:
            break
    return out if len(out) >= MIN_OPTIONS else []


def prompt_section(cands: list[dict]) -> str:
    """LLM kullanıcı mesajına eklenen aday listesi."""
    if not cands:
        return ""
    lines = [f"- [{c['kind'].replace('_new', '')}] {c['text']}" for c in cands]
    return ("[SEÇENEK ADAYLARI — options alanını SADECE bunlardan doldur]\n" + "\n".join(lines) +
            "\nBu listeden FARKLI türlerden en fazla 3 tanesini seç ve karakterin sesine uygun, en fazla 6 kelimelik "
            "kısa bir ifadeyle yaz. Kişi ve yer adlarını AYNEN koru; listede olmayan hamle önerme. "
            "Uygun aday yoksa options'ı boş bırak.")


def remember(world: dict, shown: list[str]) -> dict:
    """Gösterilen seçenekleri dünyaya yazar (son 3 tur). Yeni dict döndürür."""
    hist = list(world.get("recent_options") or []) + [list(shown or [])]
    return {**world, "recent_options": hist[-RECENT_TURNS:]}
