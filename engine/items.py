"""
Eşya seti — SRD 5.1 *Equipment* ve *Magic Items* bölümlerinden uyarlanmış ~40 eşya.

Kullanıcı kararları (2026-12-06): ~40 eşya; bağlanma (attunement) sınırı 3; fiyatlar "ölçekli SRD" — temel
eşya SRD fiyatının ~1/5'i, sıra dışı (uncommon) büyülü eşya dükkânda 150-250 altın; nadir ve çok nadir eşyalar
dükkânda satılmaz, yalnızca ara/final boss, yan görev ve ganimetten gelir (oyuncu yarı değerine satabilir).

Uyarlama notları (teknik kararlar):
- Silah hasarı = zar + özellik değiştiricisi (+ büyü bonusu). Yakın dövüşte STR; `finesse` silahta STR/DEX'in yükseği;
  menzillide DEX. İki elli silahla kalkan kuşanılmaz; çok yönlü/uzun menzil gibi diğer özellikler yok sayılır.
- Ağır zırhın STR şartı ve gizlilik dezavantajı yok sayılır (tek kişilik oyunda karar yükü getirmeden ZS seçimi).
- Şifa İksiri eskisi gibi sabit +10 kalır (iksir ekonomisi değişmesin); üst kademeler SRD zarlarıyla.
- "+N" silah/zırh ve sınıfa göre değişen boss eşyaları şablondur: bulunduğu anda karakterin kuşandığı (ya da
  sınıfına uygun) temel eşyanın büyülü hali olarak üretilir.
- Eski kayıtlardaki eşyalar (`key` alanı olmayan, hasarı "1d8+3" biçiminde sabit) eskisi gibi çalışır.
Tasvirler oyuna özgüdür; SRD'deki İngilizce ad `srd` alanında tutulur.
"""
from __future__ import annotations

import random
from copy import deepcopy
from typing import Optional

ATTUNE_LIMIT = 3
RARITY_TR = {"common": "Sıradan", "uncommon": "Sıra dışı", "rare": "Nadir", "very_rare": "Çok nadir"}
RARITY_COLOR = {"common": "#d4d4d8", "uncommon": "#4ade80", "rare": "#60a5fa", "very_rare": "#c084fc"}
RARITY_VALUE = {"rare": 600, "very_rare": 1500}       # dükkânda satılmaz; satış bu değerin yarısı
SLOT_TYPES = ("weapon", "armor", "shield", "accessory")

# Sınıf yeterlilikleri (SRD 5.1, sade): zırh türleri, kalkan, silah grupları + tek tek izin verilen silahlar
PROFICIENCY = {
    "Warrior": {"armor": {"light", "medium", "heavy"}, "shield": True, "groups": {"simple", "martial"}, "weapons": set()},
    "Paladin": {"armor": {"light", "medium", "heavy"}, "shield": True, "groups": {"simple", "martial"}, "weapons": set()},
    "Ranger":  {"armor": {"light", "medium"}, "shield": True, "groups": {"simple", "martial"}, "weapons": set()},
    "Cleric":  {"armor": {"light", "medium", "heavy"}, "shield": True, "groups": {"simple"}, "weapons": set()},
    "Rogue":   {"armor": {"light"}, "shield": False, "groups": {"simple"},
                "weapons": {"shortsword", "rapier", "longsword"}},
    "Wizard":  {"armor": set(), "shield": False, "groups": set(),
                "weapons": {"dagger", "quarterstaff", "light_crossbow"}},
}
CASTERS = {"Wizard", "Cleric", "Paladin", "Ranger"}
ACCESSORY_LIMIT = 4
CLASS_TR = {"Warrior": "Savaşçı", "Paladin": "Paladin", "Ranger": "Korucu", "Cleric": "Rahip", "Rogue": "Hırsız",
            "Wizard": "Büyücü"}


def _w(key, name, srd, dice, group, price, desc, **kw):
    return key, {"key": key, "name": name, "srd": srd, "type": "weapon", "dice": dice, "group": group,
                 "rarity": "common", "price": price, "description": desc, "finesse": False, "ranged": False,
                 "two_handed": False, **kw}


def _a(key, name, srd, armor_type, base_ac, price, desc, **kw):
    return key, {"key": key, "name": name, "srd": srd, "type": "armor", "armor_type": armor_type,
                 "base_ac": base_ac, "rarity": "common", "price": price, "description": desc, **kw}


def _m(key, name, srd, typ, rarity, desc, price=0, attune=False, **kw):
    return key, {"key": key, "name": name, "srd": srd, "type": typ, "rarity": rarity, "price": price,
                 "attune": attune, "description": desc, **kw}


ITEMS: dict[str, dict] = dict([
    # ── Silahlar (SRD Equipment) ─────────────────────────────────────────
    _w("dagger", "Hançer", "Dagger", "1d4", "simple", 5, "Kısa, dengeli bir bıçak; çabuk ve sessiz; fırlatılabilir.", finesse=True,
       thrown=[4, 12]),
    _w("quarterstaff", "Asa", "Quarterstaff", "1d6", "simple", 5, "Sert meşeden, iki ucu demir halkalı asa."),
    _w("mace", "Topuz", "Mace", "1d6", "simple", 5, "Başı çıkıntılı demir topuz; zırhı ezer."),
    _w("light_crossbow", "Hafif Arbalet", "Crossbow, light", "1d8", "simple", 15,
       "Kurması yavaş ama isabetli küçük arbalet.", ranged=True, two_handed=True, range=[16, 64]),
    _w("shortsword", "Kısa Kılıç", "Shortsword", "1d6", "martial", 10, "Dar sokaklar için hafif bir kılıç.",
       finesse=True),
    _w("rapier", "Meç", "Rapier", "1d8", "martial", 15, "İnce, uzun namlulu düello kılıcı.", finesse=True),
    _w("longsword", "Uzun Kılıç", "Longsword", "1d8", "martial", 15, "Askerlerin güvendiği düz, ağır kılıç."),
    _w("greatsword", "İki Elli Kılıç", "Greatsword", "2d6", "martial", 25, "Omuz boyu çelik; iki elle savrulur.",
       two_handed=True),
    _w("longbow", "Uzun Yay", "Longbow", "1d8", "martial", 25, "Porsuk ağacından boy uzunluğunda yay.",
       ranged=True, two_handed=True, range=[30, 120]),
    # ── Zırhlar ve kalkan ────────────────────────────────────────────────
    _a("leather", "Deri Zırh", "Leather", "light", 11, 5, "Yağla sertleştirilmiş, sessiz deri zırh."),
    _a("chain_shirt", "Zincir Gömlek", "Chain shirt", "medium", 13, 20, "Giysinin altına giyilen halka örgü."),
    _a("scale_mail", "Pul Zırh", "Scale mail", "medium", 14, 20, "Üst üste binen metal pullu deri zırh."),
    _a("breastplate", "Göğüslük", "Breastplate", "medium", 14, 80,
       "Göğsü saran işlenmiş çelik; hareketi kısıtlamaz. (Pul Zırh'la aynı ZS, daha hafif ve şık)"),
    _a("chain_mail", "Zincir Zırh", "Chain mail", "heavy", 16, 30, "Baştan aşağı halka örgü; ağır ama güvenilir."),
    _a("splint", "Şerit Zırh", "Splint", "heavy", 17, 40, "Deri üstüne perçinli dikey metal şeritler."),
    _a("plate", "Levha Zırh", "Plate", "heavy", 18, 300, "Usta işi birbirine geçen çelik levhalar."),
    _m("shield", "Kalkan", "Shield", "shield", "common", "Tahta üstüne demir kaplama kalkan.", price=10, ac=2),
    # ── Büyülü silah/zırh (şablon: kuşanılan temel eşyanın büyülü hali) ──
    _m("weapon_plus_1", "+1 Silah", "Weapon, +1", "weapon", "uncommon",
       "Namlusunda soluk rünler parlayan silah: isabet ve hasara +1.", price=200, template="weapon", bonus=1),
    _m("weapon_plus_2", "+2 Silah", "Weapon, +2", "weapon", "rare",
       "Ustaca büyülenmiş silah: isabet ve hasara +2.", template="weapon", bonus=2),
    _m("weapon_plus_3", "+3 Silah", "Weapon, +3", "weapon", "very_rare",
       "Efsanelere konu olmuş silah: isabet ve hasara +3.", template="weapon", bonus=3),
    _m("armor_plus_1", "+1 Zırh", "Armor, +1", "armor", "rare", "Koruyucu büyülerle işlenmiş zırh: ZS +1.",
       template="armor", bonus=1),
    _m("armor_plus_2", "+2 Zırh", "Armor, +2", "armor", "very_rare", "Kılıcın kaydığı büyülü zırh: ZS +2.",
       template="armor", bonus=2),
    _m("shield_plus_1", "+1 Kalkan", "Shield, +1", "shield", "uncommon", "Darbeleri savuşturan büyülü kalkan: ZS +3.",
       price=150, ac=2, bonus=1),
    _m("flame_tongue", "Alev Dili", "Flame Tongue", "weapon", "rare",
       "Kınından çekilince alev alan kılıç: isabette +2d6 ateş hasarı.", attune=True, template="sword",
       extra="2d6"),
    _m("mace_of_disruption", "Bozgun Topuzu", "Mace of Disruption", "weapon", "rare",
       "Ölümsüzleri parçalayan kutsal topuz: ölümsüz ve iblislere +2d6 ışıltı hasarı.", attune=True,
       base="mace", vs_types=["undead", "fiend"], vs_extra="2d6"),
    # ── İksirler ─────────────────────────────────────────────────────────
    _m("potion_healing", "Şifa İksiri", "Potion of Healing", "consumable", "common",
       "Kırmızı, acı bir sıvı. Yaraları hızla kapatır; zehir ve kanamayı keser.", price=15, heal=10),
    _m("potion_greater_healing", "Büyük Şifa İksiri", "Potion of Greater Healing", "consumable", "uncommon",
       "Koyu kızıl, sıcak bir iksir (4d4+4 can).", price=50, heal_dice="4d4+4"),
    _m("potion_superior_healing", "Üstün Şifa İksiri", "Potion of Superior Healing", "consumable", "rare",
       "Işıl ışıl parlayan iksir (8d4+8 can).", heal_dice="8d4+8"),
    _m("antitoxin", "Panzehir", "Antitoxin", "consumable", "common",
       "Bir şişe acı ot özü: zehri temizler ve bir süre zehre karşı korur.", price=10, antitoxin=5),
    _m("potion_heroism", "Kahramanlık İksiri", "Potion of Heroism", "consumable", "rare",
       "İçene cesaret veren altın sıvı: savaşta 10 geçici can ve korkuya bağışıklık.", heroism=10),
    # ── Takılar (bağlanma gerektirenler `attune`) ─────────────────────────
    _m("cloak_of_protection", "Koruma Pelerini", "Cloak of Protection", "accessory", "uncommon",
       "Darbeleri hafifçe saptıran gri pelerin: ZS ve kurtulma zarlarına +1.", price=250, attune=True,
       ac=1, saves=1),
    _m("gauntlets_of_ogre_power", "Dev Gücü Eldiveni", "Gauntlets of Ogre Power", "accessory", "uncommon",
       "Kalın deri eldiven: Güç 19 olur.", price=200, attune=True, set_stat={"STR": 19}),
    _m("headband_of_intellect", "Zekâ Tacı", "Headband of Intellect", "accessory", "uncommon",
       "İnce gümüş taç: Zekâ 19 olur.", price=200, attune=True, set_stat={"INT": 19}),
    _m("stone_of_good_luck", "Şans Taşı", "Stone of Good Luck (Luckstone)", "accessory", "uncommon",
       "Cepte taşınan pürüzsüz akik: zar kontrolleri ve kurtulmalara +1.", price=200, attune=True,
       checks=1, saves=1),
    _m("pearl_of_power", "Güç İncisi", "Pearl of Power", "accessory", "uncommon",
       "Avuçta ısınan inci: dinlenme başına bir kez 5 mana geri verir.", price=180, attune=True,
       casters_only=True, mana_once=5),
    _m("ring_of_protection", "Koruma Yüzüğü", "Ring of Protection", "accessory", "rare",
       "Görünmez bir kalkan ören yüzük: ZS ve kurtulma zarlarına +1.", attune=True, ac=1, saves=1),
    _m("amulet_of_health", "Sağlık Muskası", "Amulet of Health", "accessory", "rare",
       "Kalp atışı gibi titreyen yakut muska: Dayanıklılık 19 olur.", attune=True, set_stat={"CON": 19}),
    _m("bracers_of_defense", "Savunma Bilezikleri", "Bracers of Defense", "accessory", "rare",
       "Zırh giymeyenler için: zırhsız (ya da kaftanla) ve kalkansızken ZS +2.", attune=True, unarmored_ac=2),
    _m("periapt_of_proof_against_poison", "Zehir Muskası", "Periapt of Proof against Poison", "accessory", "rare",
       "İnce zincirde gümüş damla: zehir sana işlemez.", immune=["poison"]),
    _m("ring_of_free_action", "Serbest Hareket Yüzüğü", "Ring of Free Action", "accessory", "rare",
       "Takanın bedenini hiçbir büyü bağlayamaz: sersemlemeye bağışıklık.", attune=True, immune=["stun"]),
    # ── Final boss eşyaları (SRD mekaniği, kampanyaya özgü ad ve tasvir) ──
    _m("twilight_cloak", "Alacakaranlık Pelerini", "Cloak of Displacement", "accessory", "rare",
       "Shadowveil'in gölgelerinden dokunmuş pelerin: seni olduğun yerden bir adım ötede gösterir — her turun "
       "ilk düşman saldırısı dezavantajlı.", attune=True, displacement=True, campaign="dark_fantasy"),
    _m("ring_of_the_living", "Yaşayanların Halkası", "Ring of Regeneration", "accessory", "very_rare",
       "Nekromanser'in elinden alınan, ölümü geri çeviren halka: keşifte her tur 2, savaşta her tur 1 can "
       "yeniler.", attune=True, regen=True, campaign="necromancy"),
    _m("aldenmor_bark", "Aldenmor'un Kabuğu", "Armor of Resistance (poison)", "armor", "rare",
       "Orman ruhunun kabuğuyla kaplanmış zırh: ZS +1 ve zehre bağışıklık.", attune=True, template="armor",
       bonus=1, immune=["poison"], campaign="nature_horror"),
    _m("breakwater_belt", "Dalgakıran Kemeri", "Belt of Hill Giant Strength", "accessory", "rare",
       "Boğulmuş kaptanın kemeri; dalgaları bile durdurur: Güç 21 olur.", attune=True, set_stat={"STR": 21},
       campaign="cursed_port"),
])

# Başlangıç ekipmanı (satılmaz; SRD eşyasıyla aynı kurallar, bazıları sınıf kararlarına göre uyarlı)
STARTERS = {
    "Warrior": ("longsword", "chain_mail", {}, {}),
    # Önceki denge korunur: Paladin uzun kılıcı iki elle (SRD "versatile" 1d10) ve Şerit Zırh (ZS 17)
    "Paladin": ("longsword", "splint", {"name": "Şövalye Kılıcı", "dice": "1d10", "two_handed": True,
                                        "description": "Kutsal işaretlerle bezenmiş uzun kılıç; iki elle savrulur."},
                {}),
    "Ranger":  ("longbow", "chain_shirt", {}, {}),
    "Rogue":   ("shortsword", "leather", {}, {}),
    # Kullanıcı kararı: Rahip 1d8+1 topuz ve Pul Zırh — "Kutsal Topuz" d8 zarlı uyarlama
    "Cleric":  ("mace", "scale_mail", {"name": "Kutsal Topuz", "dice": "1d8",
                                       "description": "Tanrı'nın gücünü taşıyan, kabartmalı demir topuz."}, {}),
    # Büyücü zırh giymez: "Büyülü Kaftan" kumaş (ZS 11 + DEX, Savunma Bilezikleri ile uyumlu)
    "Wizard":  ("dagger", None, {}, {"key": "wizard_robe", "name": "Büyülü Kaftan", "srd": "—", "type": "armor",
                                     "armor_type": "light", "base_ac": 11, "cloth": True, "rarity": "common",
                                     "price": 0, "description": "Büyü enerjisiyle dokunmuş ince kaftan."}),
}
CAMPAIGN_ITEMS = {v["campaign"]: k for k, v in ITEMS.items() if v.get("campaign")}
SHOP_UNCOMMON = [k for k, v in ITEMS.items() if v["rarity"] == "uncommon" and v.get("price")
                 and v["type"] != "consumable"]
MUNDANE = [k for k, v in ITEMS.items() if v["rarity"] == "common" and v["type"] in ("weapon", "armor", "shield")]


# ─────────────────────────────────────────────────────────────
#  Örnek (instance) üretimi
# ─────────────────────────────────────────────────────────────
def get(key: str) -> Optional[dict]:
    return ITEMS.get(key)


def is_new(item: Optional[dict]) -> bool:
    """SRD eşya setinden mi (yoksa eski kayıttaki sabit hasarlı eşya mı)?"""
    return bool(item) and bool(item.get("key")) and (item.get("type") != "weapon" or "dice" in item)


def make(key: str, **over) -> dict:
    it = deepcopy(ITEMS[key])
    it.update(over)
    if it["type"] == "consumable":
        it["count"] = over.get("count", 1)
    return it


def starter_kit(char_class: str) -> tuple[dict, dict]:
    wkey, akey, wover, aover = STARTERS.get(char_class, STARTERS["Warrior"])
    weapon = {**make(wkey, **wover), "starter": True, "price": 0, "equipped": True}
    armor = ({**make(akey), "starter": True, "price": 0, "equipped": True} if akey
             else {**aover, "starter": True, "equipped": True})
    weapon["damage"] = weapon["dice"]
    return weapon, armor


# ─────────────────────────────────────────────────────────────
#  Kuşanma / çıkarma (karakter sözlüğü üzerinde; çağıran recompute + DB yazımı yapar)
# ─────────────────────────────────────────────────────────────
def _hp_for_con(char: dict, old_con: int) -> None:
    """Dayanıklılığı değiştiren eşya (Sağlık Muskası) takılıp çıkarılınca can üst sınırı seviye × fark kadar değişir."""
    d = (char.get("modifiers") or {}).get("CON", 0) - old_con
    if d:
        hp = char["hp"]
        hp["max"] = max(1, hp["max"] + d * char.get("level", 1))
        hp["current"] = max(1 if hp["current"] > 0 else 0, min(hp["max"], hp["current"] + d * char.get("level", 1)))


def _recompute(char: dict, old_con: int) -> None:
    from engine import progression as prog
    prog.recompute(char)
    _hp_for_con(char, old_con)


def equip(char: dict, inv_index: int) -> tuple[dict, list]:
    """Envanterdeki eşyayı kuşanır. (kuşanılan, çıkarılanlar) döndürür; hata → ValueError (Türkçe mesaj)."""
    inv = [deepcopy(i) for i in (char.get("inventory") or [])]
    if not (0 <= inv_index < len(inv)):
        raise ValueError("Böyle bir eşya yok.")
    item = inv[inv_index]
    slot = item.get("type")
    if slot not in SLOT_TYPES:
        raise ValueError("Bu eşya kuşanılamaz.")
    if not can_use(char, item):
        raise ValueError(f"{CLASS_TR.get(char.get('class'), 'Sınıfın')} bu eşyayı kullanamaz.")
    eq = deepcopy(char.get("equipment") or {})
    eq.setdefault("accessories", [])
    removed = []
    if item.get("attune"):
        attuned = sum(1 for i in equipped_items({"equipment": eq}) if i.get("attune"))
        if attuned >= ATTUNE_LIMIT:
            raise ValueError(f"Bağlanma sınırı dolu ({ATTUNE_LIMIT}/{ATTUNE_LIMIT}). Önce bağlı bir eşyayı çıkar.")
    if slot == "accessory":
        if any(a.get("key") == item.get("key") for a in eq["accessories"] if a.get("key")):
            raise ValueError("Aynı eşyadan ikisini birden takamazsın.")
        if len(eq["accessories"]) >= ACCESSORY_LIMIT:
            raise ValueError(f"En fazla {ACCESSORY_LIMIT} takı takabilirsin.")
        eq["accessories"].append({**item, "equipped": True})
    else:
        if slot == "shield" and (eq.get("weapon") or {}).get("two_handed"):
            raise ValueError("İki elli silahla kalkan kullanılamaz.")
        old = eq.get(slot)
        if old:
            removed.append(old)
        eq[slot] = {**item, "equipped": True}
        if slot == "weapon" and item.get("two_handed") and eq.get("shield"):
            removed.append(eq.pop("shield"))
    inv.pop(inv_index)
    for r in removed:
        inv.append({**r, "equipped": False})
    old_con = (char.get("modifiers") or {}).get("CON", 0)
    char["inventory"], char["equipment"] = inv, eq
    _recompute(char, old_con)
    return eq[slot] if slot != "accessory" else eq["accessories"][-1], removed


def unequip(char: dict, slot: str, index: int = 0) -> dict:
    """Kuşanılan eşyayı envantere geri koyar (silah/zırh çıkarılırsa yumruk/zırhsız kalınır)."""
    eq = deepcopy(char.get("equipment") or {})
    if slot == "accessory":
        acc = eq.get("accessories") or []
        if not (0 <= index < len(acc)):
            raise ValueError("Böyle bir takı yok.")
        item = acc.pop(index)
        eq["accessories"] = acc
    elif slot in ("weapon", "armor", "shield") and eq.get(slot):
        item = eq.pop(slot)
    else:
        raise ValueError("O yuvada eşya yok.")
    inv = [deepcopy(i) for i in (char.get("inventory") or [])] + [{**item, "equipped": False}]
    old_con = (char.get("modifiers") or {}).get("CON", 0)
    char["inventory"], char["equipment"] = inv, eq
    _recompute(char, old_con)
    return item


# ─────────────────────────────────────────────────────────────
#  Tüketilebilirler ve tur kancaları
# ─────────────────────────────────────────────────────────────
def consumable_effects(char: dict, item: dict, combat: Optional[dict] = None) -> tuple[int, list]:
    """İksir/panzehir etkisi: (iyileşme, notlar). Can ve tamponlar karakter/savaş sözlüğüne yazılır."""
    from engine import progression as prog
    from engine.dice import DiceRoller
    notes = []
    heal = int(item.get("heal", 0) or 0)
    if item.get("heal_dice"):
        heal = DiceRoller().roll_damage(item["heal_dice"])
    if item.get("antitoxin"):
        effs = [e for e in (char.get("status_effects") or []) if e.get("id") != "poison"]
        if len(effs) != len(char.get("status_effects") or []):
            notes.append("zehir temizlendi")
        char["status_effects"] = effs
        prog.cdata(char)["buffs"]["antitoxin"] = int(item["antitoxin"])
        notes.append(f"{item['antitoxin']} tur zehre bağışık")
    if item.get("heroism"):
        if combat is not None:
            b = combat.setdefault("buffs", {})
            b["heroism_potion"] = True
            b["temp_hp"] = b.get("temp_hp", 0) + int(item["heroism"])
            notes.append(f"+{item['heroism']} geçici can, korkuya bağışık")
        else:
            prog.cdata(char)["buffs"]["heroism_pending"] = int(item["heroism"])
            notes.append("cesaret bir sonraki savaşa kadar sürecek")
    return heal, notes


def on_combat_start(char: dict, combat: dict) -> list[str]:
    from engine import progression as prog
    b = prog.cdata(char)["buffs"]
    n = b.pop("heroism_pending", 0)
    if n:
        cb = combat.setdefault("buffs", {})
        cb["heroism_potion"] = True
        cb["temp_hp"] = cb.get("temp_hp", 0) + int(n)
        return [f"Kahramanlık İksiri: +{n} geçici can"]
    return []


def tick(char: dict, in_combat: bool) -> list[str]:
    """Tur kancası: Yaşayanların Halkası yenilemesi, panzehir süresi. Bildirim satırları döndürür."""
    from engine import progression as prog
    out = []
    hp = char.get("hp") or {}
    if has_effect(char, "regen") and 0 < hp.get("current", 0) < hp.get("max", 0):
        n = min(1 if in_combat else 2, hp["max"] - hp["current"])
        hp["current"] += n
        out.append(f"Yaşayanların Halkası: +{n} can")
    b = prog.cdata(char)["buffs"]
    if b.get("antitoxin"):
        b["antitoxin"] -= 1
        if b["antitoxin"] <= 0:
            b.pop("antitoxin")
    return out


def power_items(char: dict) -> list[dict]:
    """Kullanılabilir eşya güçleri (Güç İncisi): [{slot_index, name, mana, used}]."""
    from engine import progression as prog
    used = prog.cdata(char)["buffs"].get("item_powers_used") or []
    out = []
    for i, a in enumerate((char.get("equipment") or {}).get("accessories") or []):
        if a.get("mana_once") and (char.get("mana") or {}).get("max", 0) > 0:
            out.append({"index": i, "name": a["name"], "mana": a["mana_once"], "used": a.get("key") in used})
    return out


def use_power(char: dict, index: int) -> str:
    from engine import progression as prog
    acc = (char.get("equipment") or {}).get("accessories") or []
    if not (0 <= index < len(acc)) or not acc[index].get("mana_once"):
        raise ValueError("Bu eşyanın kullanılabilir bir gücü yok.")
    a = acc[index]
    b = prog.cdata(char)["buffs"]
    used = list(b.get("item_powers_used") or [])
    if a.get("key") in used:
        raise ValueError(f"{a['name']} bu dinlenmede zaten kullanıldı.")
    m = char["mana"]
    if m["current"] >= m["max"]:
        raise ValueError("Manan zaten dolu.")
    gain = min(int(a["mana_once"]), m["max"] - m["current"])
    m["current"] += gain
    used.append(a.get("key"))
    b["item_powers_used"] = used
    return f"{a['name']}: +{gain} mana"


def notable_line(char: dict) -> str:
    """LLM sahne bağlamı için kuşanılmış dikkat çekici (büyülü) eşyalar."""
    names = [f"{i['name']} ({RARITY_TR.get(i.get('rarity'), '')})" for i in equipped_items(char)
             if i.get("rarity") in ("uncommon", "rare", "very_rare")]
    return ("Kuşanılmış büyülü eşyalar: " + ", ".join(names)) if names else ""


_ORIGIN_WEAPONS = {"Küçük Hançer": "dagger", "Kısa Kılıç": "shortsword"}


def upgrade_origin_item(it: dict) -> dict:
    """Köken eşyalarındaki silahlar SRD karşılığına çevrilir (ad ve tasvir korunur, satılamaz)."""
    key = _ORIGIN_WEAPONS.get(it.get("name", ""))
    if it.get("type") == "weapon" and key:
        w = {**make(key), "name": it["name"], "description": it.get("description", ""), "starter": True, "price": 0}
        w["damage"] = w["dice"]
        return w
    return dict(it)


def _base_for_template(char: dict, tpl: dict) -> Optional[dict]:
    """+N/boss şablonu için temel eşya: kuşanılanı (yeni biçimdeyse ve uygunsa), yoksa sınıfa uygun en iyisi."""
    c = char.get("class", "Warrior")
    eq = char.get("equipment") or {}
    kind = tpl["template"]
    if kind in ("weapon", "sword"):
        cur = eq.get("weapon") or {}
        swords = {"shortsword", "rapier", "longsword", "greatsword"}
        if is_new(cur) and cur.get("key") in ITEMS and (kind == "weapon" or cur["key"] in swords) \
                and can_use(char, ITEMS[cur["key"]]):
            return make(cur["key"], **({"dice": cur["dice"]} if cur.get("dice") else {}))
        prefs = {"Warrior": "longsword", "Paladin": "longsword", "Ranger": "longbow", "Rogue": "shortsword",
                 "Cleric": "mace", "Wizard": "dagger"}
        k = prefs.get(c, "longsword")
        if kind == "sword":
            k = next((s for s in ("longsword", "rapier", "shortsword") if can_use(char, ITEMS[s])), None)
        return make(k) if k and can_use(char, ITEMS[k]) else None
    if kind == "armor":
        cur = eq.get("armor") or {}
        if cur.get("key") in ITEMS and ITEMS[cur["key"]]["type"] == "armor" and can_use(char, ITEMS[cur["key"]]):
            return make(cur["key"])
        prof = PROFICIENCY.get(c, PROFICIENCY["Warrior"])["armor"]
        for k in ("chain_mail", "scale_mail", "chain_shirt", "leather"):
            if ITEMS[k]["armor_type"] in prof:
                return make(k)
        return None
    return None


def instantiate(key: str, char: dict) -> Optional[dict]:
    """Katalog anahtarından karaktere uygun bir eşya örneği (şablonlar temel eşyaya oturtulur)."""
    tpl = ITEMS.get(key)
    if not tpl:
        return None
    if not tpl.get("template") and not tpl.get("base"):
        it = make(key)
        return it if can_use(char, it) else None
    if tpl.get("base"):
        base = make(tpl["base"])
    else:
        base = _base_for_template(char, tpl)
    if not base:
        return None
    it = {**base, **{k: v for k, v in deepcopy(tpl).items() if k not in ("type", "template", "base")}}
    it["base_key"] = base["key"]
    it["key"] = key
    it["type"] = base["type"]
    if key.startswith(("weapon_plus", "armor_plus")):
        it["name"] = f"{base['name']} +{tpl['bonus']}"
    it["price"] = tpl.get("price", 0)
    return it if can_use(char, it) else None


# ─────────────────────────────────────────────────────────────
#  Kurallar
# ─────────────────────────────────────────────────────────────
def can_use(char: dict, item: dict) -> bool:
    c = char.get("class", "Warrior")
    p = PROFICIENCY.get(c, PROFICIENCY["Warrior"])
    t = item.get("type")
    if item.get("class") and item["class"] != c:            # eski dükkân eşyaları
        return False
    if t == "weapon":
        if not is_new(item):
            return True
        k = item.get("base_key") or item.get("key")
        return item.get("group") in p["groups"] or k in p["weapons"]
    if t == "armor":
        if item.get("cloth") or not item.get("key"):
            return True
        return item.get("armor_type") in p["armor"]
    if t == "shield":
        return p["shield"]
    if t == "accessory" and item.get("casters_only"):
        return c in CASTERS
    return True


def equipped_items(char: dict) -> list[dict]:
    eq = char.get("equipment") or {}
    out = [eq.get(s) for s in ("weapon", "armor", "shield")]
    out += list(eq.get("accessories") or [])
    return [i for i in out if isinstance(i, dict) and i]


def attuned_count(char: dict) -> int:
    return sum(1 for i in equipped_items(char) if i.get("attune"))


def effect_sum(char: dict, field: str) -> int:
    return sum(int(i.get(field, 0) or 0) for i in equipped_items(char)
               if i.get("type") == "accessory" or field not in ("ac",))


def immunities(char: dict) -> set:
    out = set()
    for i in equipped_items(char):
        out |= set(i.get("immune") or [])
    return out


def has_effect(char: dict, field: str) -> bool:
    return any(i.get(field) for i in equipped_items(char))


def effective_stats(char: dict) -> dict:
    stats = {k: int(v) for k, v in (char.get("stats") or {}).items()}
    for i in equipped_items(char):
        for k, v in (i.get("set_stat") or {}).items():
            stats[k] = max(stats.get(k, 10), int(v))
    return stats


def armor_class(char: dict, dex_mod: int, base_ac_fn) -> int:
    """Zırh (+büyü bonusu) + kalkan + takılar. base_ac_fn(armor, dex) zırhın kendi ZS'si (Büyülü Zırh vb. dahil)."""
    eq = char.get("equipment") or {}
    armor = eq.get("armor")
    ac = base_ac_fn(armor, dex_mod) + int((armor or {}).get("bonus", 0) or 0)
    shield = eq.get("shield")
    if shield:
        ac += int(shield.get("ac", 2)) + int(shield.get("bonus", 0) or 0)
    for i in eq.get("accessories") or []:
        ac += int(i.get("ac", 0) or 0)
        if i.get("unarmored_ac") and not shield and (not armor or armor.get("cloth")):
            ac += int(i["unarmored_ac"])
    return ac


def weapon_stat(char: dict, weapon: dict) -> str:
    mods = char.get("modifiers") or {}
    if weapon.get("ranged"):
        return "DEX"
    if weapon.get("finesse"):
        return "DEX" if mods.get("DEX", 0) > mods.get("STR", 0) else "STR"
    return "STR"


def weapon_damage_expr(char: dict, weapon: dict) -> str:
    """Yeni eşyada 'zar+değiştirici+bonus'; eski eşyada kayıtlı sabit ifade."""
    if not is_new(weapon):
        return weapon.get("damage", "1d4")
    mod = (char.get("modifiers") or {}).get(weapon_stat(char, weapon), 0) + int(weapon.get("bonus", 0) or 0)
    return f"{weapon['dice']}{'+' if mod >= 0 else ''}{mod}" if mod else weapon["dice"]


def weapon_attack_bonus(char: dict, weapon: dict) -> int:
    """Silah saldırı bonusu (ustalık + özellik + büyü). Eski eşyada STR/DEX'in yükseği."""
    mods = char.get("modifiers") or {}
    prof = char.get("proficiency", 2)
    if not is_new(weapon):
        ranged = weapon.get("ranged") or any(w in weapon.get("name", "").lower() for w in ("yay", "arbalet", "sapan"))
        return prof + (mods.get("DEX", 0) if ranged else max(mods.get("STR", 0), mods.get("DEX", 0)))
    return prof + mods.get(weapon_stat(char, weapon), 0) + int(weapon.get("bonus", 0) or 0)


def describe(item: dict, char: Optional[dict] = None) -> str:
    """Kısa istatistik satırı (arayüz ipucu ve LLM bağlamı)."""
    t = item.get("type")
    parts = []
    if t == "weapon":
        parts.append(f"Hasar {weapon_damage_expr(char, item) if char and is_new(item) else item.get('dice') or item.get('damage', '?')}")
        if item.get("bonus"):
            parts.append(f"isabet +{item['bonus']}")
        tags = [x for x, f in (("çevik", "finesse"), ("menzilli", "ranged"), ("iki elli", "two_handed")) if item.get(f)]
        if tags:
            parts.append(", ".join(tags))
        if item.get("extra"):
            parts.append(f"+{item['extra']} ateş")
        if item.get("vs_extra"):
            parts.append(f"ölümsüz/iblise +{item['vs_extra']}")
    elif t == "armor":
        at = {"light": "hafif", "medium": "orta", "heavy": "ağır"}.get(item.get("armor_type"), "")
        if item.get("cloth"):
            at = "kumaş"
        parts.append(f"ZS {item.get('base_ac', '?')}{'+' + str(item['bonus']) if item.get('bonus') else ''} ({at})")
    elif t == "shield":
        parts.append(f"ZS +{int(item.get('ac', 2)) + int(item.get('bonus', 0) or 0)}")
    elif t == "consumable":
        if item.get("heal_dice"):
            parts.append(f"+{item['heal_dice']} can")
        elif item.get("heal"):
            parts.append(f"+{item['heal']} can")
        if item.get("antitoxin"):
            parts.append("zehri temizler")
        if item.get("heroism"):
            parts.append(f"{item['heroism']} geçici can")
    if t in ("accessory", "armor"):
        if item.get("ac") and t == "accessory":
            parts.append(f"ZS +{item['ac']}")
        if item.get("saves"):
            parts.append(f"kurtulma +{item['saves']}")
        if item.get("checks"):
            parts.append(f"kontrol +{item['checks']}")
        for k, v in (item.get("set_stat") or {}).items():
            parts.append(f"{k} {v}")
        if item.get("immune"):
            parts.append("bağışık: " + ", ".join({"poison": "zehir", "stun": "sersemleme"}.get(x, x)
                                                for x in item["immune"]))
        if item.get("unarmored_ac"):
            parts.append(f"zırhsız ZS +{item['unarmored_ac']}")
        if item.get("mana_once"):
            parts.append(f"dinlenme başına +{item['mana_once']} mana")
        if item.get("displacement"):
            parts.append("turun ilk saldırısı dezavantajlı")
        if item.get("regen"):
            parts.append("can yenileme")
    if item.get("attune"):
        parts.append("bağlanma gerekir")
    return " · ".join(parts)


def value(item: dict) -> int:
    if item.get("starter") or item.get("type") == "quest_item":
        return 0
    if item.get("price"):
        return int(item["price"])
    if item.get("key") in ITEMS and ITEMS[item["key"]].get("price") and not ITEMS[item["key"]].get("template"):
        return int(ITEMS[item["key"]]["price"])
    return RARITY_VALUE.get(item.get("rarity", ""), 0)


# ─────────────────────────────────────────────────────────────
#  Dağıtım: dükkân stoku ve ganimet
# ─────────────────────────────────────────────────────────────
def owned_keys(char: dict) -> set:
    return {i.get("key") for i in list(char.get("inventory") or []) + equipped_items(char) if i.get("key")}


def avg_damage(expr: str) -> float:
    import re
    m = re.match(r"^(\d*)d(\d+)([+-]\d+)?$", str(expr or "").replace(" ", ""))
    if not m:
        return 0.0
    n, f, b = int(m.group(1) or 1), int(m.group(2)), int(m.group(3) or 0)
    return n * (f + 1) / 2 + b


def upgrade_score(char: dict, item: dict) -> float:
    """Kuşanırsa ne kadar iyileşir (ZS×3 + ortalama hasar + isabet/2). Kuşanılamıyorsa -1.
    Dükkân stoku ve botun alışveriş kararı bunu kullanır."""
    if item.get("type") not in SLOT_TYPES or not can_use(char, item):
        return -1.0
    trial = deepcopy(char)
    trial["inventory"] = list(trial.get("inventory") or []) + [deepcopy(item)]
    try:
        equip(trial, len(trial["inventory"]) - 1)
    except ValueError:
        return -1.0
    w0 = (char.get("equipment") or {}).get("weapon") or {"damage": "1d4"}
    w1 = (trial.get("equipment") or {}).get("weapon") or {"damage": "1d4"}
    d = (trial.get("ac", 10) - char.get("ac", 10)) * 3
    d += avg_damage(w1.get("damage")) + avg_damage(w1.get("extra")) - avg_damage(w0.get("damage"))         - avg_damage(w0.get("extra"))
    d += (weapon_attack_bonus(trial, w1) - weapon_attack_bonus(char, w0)) / 2
    d += (trial["hp"]["max"] - char["hp"]["max"]) / 3
    d += sum(int(i.get(f, 0) or 0) for i in [item] for f in ("saves", "checks")) * 1.5
    for k in ("immune", "displacement", "regen", "mana_once"):
        if item.get(k):
            d += 2
    return d


def _rng(*seed) -> random.Random:
    return random.Random("|".join(str(s) for s in seed))


def shop_stock(char: dict, campaign_id, location_key: str) -> list[dict]:
    """Güvenli konumdaki küçük stok: iksirler + sınıfa uygun temel ekipman + seviyeyle açılan sıra dışı eşyalar.
    Aynı konum/seviye bandında aynı stok (yeniden ziyarette değişmez)."""
    lvl = char.get("level", 1)
    r = _rng(campaign_id, location_key, lvl // 2)
    out = [make("potion_healing"), make("antitoxin")]
    if lvl >= 3:
        out.append(make("potion_greater_healing"))
    owned = owned_keys(char)
    mundane = [instantiate(k, char) for k in MUNDANE if k not in owned]
    mundane = [m for m in mundane if m and upgrade_score(char, m) > 0]
    r.shuffle(mundane)
    out += mundane[:4]
    if lvl >= 2:
        owned = owned_keys(char)
        pool = [k for k in SHOP_UNCOMMON if k not in owned]
        r.shuffle(pool)
        for k in pool:
            it = instantiate(k, char)
            if it and upgrade_score(char, it) > 0:
                out.append(it)
            if len([o for o in out if o["rarity"] == "uncommon" and o["type"] != "consumable"]) >= 2:
                break
    return out


def random_magic(char: dict, rarity: str, rng: Optional[random.Random] = None) -> Optional[dict]:
    """Sınıfa uygun, sahip olunmayan bir büyülü eşya (kampanya eşyaları hariç). Yoksa None."""
    r = rng or random
    owned = owned_keys(char)
    pool = [k for k, v in ITEMS.items() if v["rarity"] == rarity and not v.get("campaign") and k not in owned]
    r.shuffle(pool)
    for k in pool:
        it = instantiate(k, char)
        if it:
            return it
    return None


def drop_chance(max_cr: float) -> float:
    return min(0.15, 0.05 + 0.03 * max(0.0, float(max_cr or 0)))


def roll_combat_drop(char: dict, max_cr: float, rng: Optional[random.Random] = None) -> Optional[dict]:
    """Sıradan savaş ganimeti: CR'a göre %5-15 şans; nadirlik CR ile artar."""
    r = rng or random
    if r.random() >= drop_chance(max_cr):
        return None
    roll = r.random()
    if max_cr >= 3 and roll < 0.25:
        rarity = "rare"
    elif max_cr >= 1 and roll < 0.6:
        rarity = "uncommon"
    else:
        rarity = "common"
    if rarity == "common":
        pool = ["potion_greater_healing", "antitoxin"] + MUNDANE
        r.shuffle(pool)
        for k in pool:
            it = instantiate(k, char)
            if it and (it["type"] == "consumable" or k not in owned_keys(char)):
                return it
        return None
    return random_magic(char, rarity, r) or random_magic(char, "uncommon", r)


def campaign_item(char: dict, theme: str) -> Optional[dict]:
    """Boss'tan düşen eşya: yerleşik kampanyanın kendi eşyası; kullanıcı hikâyelerinde rastgele nadir eşya."""
    if not theme:
        return None
    key = CAMPAIGN_ITEMS.get(theme)
    if not key:
        return random_magic(char, "rare")
    return instantiate(key, char) or random_magic(char, "rare")
