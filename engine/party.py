"""
Grup (party) temeli.

Oturum = GameSave (hikâye durumu gruba aittir); karakterler party_members ile gruba üyedir.
Tek oyunculu oyun "1 kişilik grup"tur: tüm kod yolları bugünkü tek karakter davranışıyla birebir aynıdır.

Savaşta oyuncu tarafı bir listedir (combat["party_combatants"]):
    [{"id": "player" | "pc_<char_id>", "character_id", "name", "buffs": {...}, "conc": ...}, ...]
Büyü/özellik kodu (engine/abilities.py) "o an sırası gelen" oyuncunun savaş içi durumunu combat["buffs"] ve
combat["conc"] alanlarında okur. focus() bu iki alanı üyeler arasında takas eder; tek kişide hiç değişmez.
"""
from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session

from database.models import Character, GameSave, PartyMember

MAX_PARTY = 6


# ──────────────────────────────────────────────────────────────
#  Üyelik
# ──────────────────────────────────────────────────────────────
def ensure_party(db: Session, save: GameSave) -> None:
    """Eski kayıtları 1 kişilik gruba taşır (idempotent): üyesi olmayan kayda kurucusu eklenir."""
    if save.id is None:
        db.flush()
    has = db.query(PartyMember.id).filter(PartyMember.save_id == save.id).first()
    if has:
        return
    taken = db.query(PartyMember).filter(PartyMember.character_id == save.character_id).first()
    if taken:            # kurucu başka bir gruba katılmış — bu kayıt üyesiz kalır
        return
    db.add(PartyMember(save_id=save.id, character_id=save.character_id, seat=0))
    db.flush()


def migrate_all(db: Session) -> int:
    """Başlangıçta: üyesi olmayan bütün kayıtları 1 kişilik gruba çevirir. Eklenen üye sayısını döndürür."""
    have = {sid for (sid,) in db.query(PartyMember.save_id).distinct()}
    members = {cid for (cid,) in db.query(PartyMember.character_id)}
    n = 0
    for save in db.query(GameSave).all():
        if save.id in have or save.character_id in members:
            continue
        db.add(PartyMember(save_id=save.id, character_id=save.character_id, seat=0))
        members.add(save.character_id)
        n += 1
    if n:
        db.flush()
    return n


def save_for(db: Session, character: Character) -> Optional[GameSave]:
    """Karakterin grubu (oturumu): önce üyelik, yoksa kendi kurduğu kayıt."""
    m = db.query(PartyMember).filter(PartyMember.character_id == character.id).first()
    if m:
        save = db.get(GameSave, m.save_id)
        if save:
            return save
    return db.query(GameSave).filter(GameSave.character_id == character.id).first()


def members(db: Session, save: GameSave) -> list[Character]:
    """Grup üyeleri koltuk sırasıyla (lider önce). Üyelik yoksa (taşınmamış kayıt) yalnızca kurucu."""
    rows = db.query(PartyMember).filter(PartyMember.save_id == save.id).order_by(PartyMember.seat,
                                                                                PartyMember.id).all()
    if not rows:
        ch = db.get(Character, save.character_id)
        return [ch] if ch else []
    chars = [db.get(Character, r.character_id) for r in rows]
    return [c for c in chars if c is not None]


def add_member(db: Session, save: GameSave, character: Character) -> PartyMember:
    """Karakteri gruba ekler (aynı kampanyaya bağlanır). Başka bir gruptaysa oradan ayrılır."""
    ensure_party(db, save)
    current = members(db, save)
    if any(c.id == character.id for c in current):
        return db.query(PartyMember).filter(PartyMember.character_id == character.id).first()
    if len(current) >= MAX_PARTY:
        raise ValueError(f"Grup en fazla {MAX_PARTY} kişi olabilir.")
    db.query(PartyMember).filter(PartyMember.character_id == character.id).delete()
    character.campaign_id = save.campaign_id
    seat = 1 + max((r.seat for r in db.query(PartyMember).filter(PartyMember.save_id == save.id)), default=-1)
    m = PartyMember(save_id=save.id, character_id=character.id, seat=seat)
    db.add(m)
    db.flush()
    return m


def remove_member(db: Session, character: Character) -> None:
    db.query(PartyMember).filter(PartyMember.character_id == character.id).delete()
    db.flush()


def view(db: Session, save: GameSave, chars: Optional[list[Character]] = None) -> dict:
    """Arayüz/API için grup özeti."""
    chars = chars if chars is not None else members(db, save)
    return {"id": save.id, "size": len(chars), "leader_id": save.character_id,
            "members": [{"id": c.id, "name": c.name, "class": c.char_class, "level": c.level,
                         "hp": {"current": c.hp_current, "max": c.hp_max}} for c in chars]}


# ──────────────────────────────────────────────────────────────
#  Savaş: oyuncu tarafı listesi
# ──────────────────────────────────────────────────────────────
def combatant_id(char_dict: dict, party_size: int) -> str:
    """Tek kişide bugünkü "player" kimliği korunur (arayüz/CLI bununla çalışır)."""
    return "player" if party_size <= 1 else f"pc_{char_dict.get('id')}"


def make_combatants(chars: list[dict]) -> list[dict]:
    n = len(chars)
    return [{"id": combatant_id(c, n), "character_id": c.get("id"), "name": c.get("name", "Oyuncu"),
             "buffs": {}, "conc": None} for c in chars]


def combatants(combat: dict) -> list[dict]:
    return list(combat.get("party_combatants") or [])


def focus(combat: dict, character_id) -> None:
    """Sırası gelen oyuncunun savaş içi durumunu (buffs/conc) combat'a yükler, öncekininkini yerine koyar.
    Tek kişilik grupta (ya da liste yokken) hiçbir şey yapmaz."""
    pcs = combat.get("party_combatants") or []
    if len(pcs) <= 1:
        return
    cur = combat.get("focus")
    if cur == character_id:
        return
    for pc in pcs:
        if pc.get("character_id") == cur:
            pc["buffs"] = combat.get("buffs") or {}
            pc["conc"] = combat.get("conc")
    for pc in pcs:
        if pc.get("character_id") == character_id:
            combat["buffs"] = pc.get("buffs") or {}
            combat["conc"] = pc.get("conc")
            pc["buffs"], pc["conc"] = {}, None          # tek kopya: odaktayken combat'tadır
    combat["focus"] = character_id


def link(combat: dict, chars: list[dict], me) -> None:
    """Hamle boyunca yardım edilebilecek üyeler: combat["allies"] = {token kimliği: karakter sözlüğü}. Kaçan ve bu savaşta
    artık kalkamayacak üyeler yoktur. Kaydedilmez (unfocus siler)."""
    by = {c["id"]: c for c in chars}
    combat["allies"] = {pc["id"]: by[pc["character_id"]] for pc in combat.get("party_combatants") or []
                        if pc["character_id"] != me and pc["character_id"] in by and not pc.get("fled")
                        and (pc.get("down") or {}).get("state") != "out"}


def unfocus(combat: dict) -> None:
    """Kaydetmeden önce: odaktaki oyuncunun durumunu listeye geri yazar (çok kişilik grupta)."""
    combat.pop("allies", None)
    pcs = combat.get("party_combatants") or []
    if len(pcs) <= 1 or combat.get("focus") is None:
        return
    for pc in pcs:
        if pc.get("character_id") == combat["focus"]:
            pc["buffs"] = combat.get("buffs") or {}
            pc["conc"] = combat.get("conc")
    combat["buffs"], combat["conc"], combat["focus"] = {}, None, None
