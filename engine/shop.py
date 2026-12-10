"""
Dükkân ve ekipman (→ SRD 5.1 eşya seti, bkz. engine/items.py).

- Güvenli konumlarda küçük stok: Şifa İksiri (15), Panzehir (10), 3. seviyeden Büyük Şifa İksiri (50),
  sınıfın kullanabildiği en fazla 4 temel silah/zırh/kalkan, 2. seviyeden 2 sıra dışı büyülü eşya (150-250).
  Stok kampanya + konum + seviye bandına göre sabittir (yeniden ziyarette değişmez).
- Nadir/çok nadir eşyalar satılmaz; ara/final boss, yan görev ve ganimetten gelir.
- Satış: değerin yarısı (nadir 600 → 300, çok nadir 1500 → 750). Başlangıç ve görev eşyaları satılmaz.
- O konumda ilişkisi "dost" olan bir NPC varsa alışta %20 indirim (engine/game_state.npc_tier).
- Eski kayıtlardaki ilk dükkân eşyaları (sabit hasarlı) aynen çalışır ve yarı fiyatına satılır.
"""
from __future__ import annotations

from typing import Optional

from engine import items as itm

POTION_PRICE = itm.ITEMS["potion_healing"]["price"]
FRIEND_DISCOUNT = 0.20
POTION_ID = "potion"          # eski istemciler (frontend/CLI) "potion" kimliğiyle iksir alır


def catalog(char: dict, campaign_id=None, location_key: str = "") -> list[dict]:
    """Bu konumdaki satın alınabilir eşyalar (fiyatlar indirimsiz). Her kayıtta `id` alanı vardır."""
    out = []
    for it in itm.shop_stock(char, campaign_id, location_key):
        it = dict(it)
        it["id"] = POTION_ID if it["key"] == "potion_healing" else it["key"]
        out.append(it)
    return out


def find(char: dict, item_id: str, campaign_id=None, location_key: str = "") -> Optional[dict]:
    return next((i for i in catalog(char, campaign_id, location_key) if i["id"] == item_id), None)


def buy_price(item: dict, discount: bool) -> int:
    return max(1, round(item["price"] * (1 - FRIEND_DISCOUNT))) if discount else item["price"]


def sell_price(item: dict) -> int:
    """Satılabiliyorsa fiyatı, değilse 0 (başlangıç/görev/boss görev eşyaları)."""
    if item.get("starter") or item.get("type") == "quest_item":
        return 0
    if item.get("key") in itm.ITEMS or item.get("rarity"):
        return itm.value(item) // 2
    # Eski eşyalar
    if item.get("type") == "consumable" and item.get("name") == "Şifa İksiri":
        return POTION_PRICE // 2
    if item.get("price") and item.get("type") in ("weapon", "armor"):
        return item["price"] // 2
    return 0


def inventory_item(cat_item: dict) -> dict:
    """Katalog kaydını envanter eşyasına çevirir."""
    it = {k: v for k, v in cat_item.items() if k not in ("id",)}
    it["shop_id"] = cat_item["id"]
    return it


def equip(char: dict, inv_index: int) -> tuple[dict, Optional[dict]]:
    """Envanterdeki eşyayı kuşanır (silah/zırh/kalkan/takı). (kuşanılan, ilk çıkarılan) döndürür.
    ZS/hasar/özellikler items + progression.recompute ile yeniden hesaplanır. Hata → ValueError."""
    new, removed = itm.equip(char, inv_index)
    return new, (removed[0] if removed else None)


def unequip(char: dict, slot: str, index: int = 0) -> dict:
    return itm.unequip(char, slot, index)


def starter_weapon(char_class: str) -> dict:
    return itm.starter_kit(char_class)[0]


def compare(char: dict, item: dict) -> list[str]:
    """Kuşanırsa değişecek değerler: ["ZS 14 → 15", "Hasar 1d8+3 → 1d8+4"] (arayüz karşılaştırması)."""
    import copy
    if item.get("type") not in itm.SLOT_TYPES or not itm.can_use(char, item):
        return []
    trial = copy.deepcopy(char)
    trial["inventory"] = list(trial.get("inventory") or []) + [copy.deepcopy(item)]
    try:
        itm.equip(trial, len(trial["inventory"]) - 1)
    except ValueError as e:
        return [str(e)]
    out = []
    if trial.get("ac") != char.get("ac"):
        out.append(f"ZS {char.get('ac')} → {trial.get('ac')}")
    w0 = (char.get("equipment") or {}).get("weapon") or {}
    w1 = (trial.get("equipment") or {}).get("weapon") or {}
    if w0.get("damage") != w1.get("damage") or item.get("type") == "weapon":
        b0, b1 = itm.weapon_attack_bonus(char, w0) if w0 else 0, itm.weapon_attack_bonus(trial, w1) if w1 else 0
        if w0.get("damage") != w1.get("damage"):
            out.append(f"Hasar {w0.get('damage', '1d4')} → {w1.get('damage', '1d4')}")
        if b0 != b1:
            out.append(f"İsabet +{b0} → +{b1}")
    for k, v in (trial.get("modifiers") or {}).items():
        if v != (char.get("modifiers") or {}).get(k, v):
            out.append(f"{k} {(char.get('modifiers') or {}).get(k):+d} → {v:+d}")
    if trial["hp"]["max"] != char["hp"]["max"]:
        out.append(f"Can üst sınırı {char['hp']['max']} → {trial['hp']['max']}")
    return out
