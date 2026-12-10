"""
State Manager — Oyun durumunu JSON olarak yönetir.
Karakter, dünya, hikaye ve savaş durumunu serialize/deserialize eder.
"""
import json
import uuid
import random
from datetime import datetime
from pathlib import Path
from typing import Optional

from engine import progression as prog


SAVES_DIR = Path(__file__).parent.parent / "saves"

# Her sınıfın başlangıç HP zar tipi
CLASS_HP_DIE: dict[str, int] = dict(prog.CLASS_HIT_DIE)   # SRD 5.1 (engine/classes.py)

# Sınıfa göre başlangıç becerileri
CLASS_SKILLS: dict[str, list[str]] = {
    "Warrior":  ["Athletics", "Intimidation", "Survival"],
    "Rogue":    ["Stealth", "Lockpicking", "Deception", "Acrobatics"],
    "Wizard":   ["Arcana", "History", "Investigation"],
    "Cleric":   ["Medicine", "Religion", "Persuasion"],
    "Ranger":   ["Perception", "Stealth", "Nature"],
    "Paladin":  ["Athletics", "Persuasion", "Religion"],
}

# Her sınıfın başlangıç silahı
# Alanlar: name, damage, type, description, icon
LEGACY_INITIAL_WEAPONS: dict[str, dict] = {   # eski kayıtlarda
    "Warrior": {
        "name":        "Uzun Kılıç",
        "type":        "weapon",
        "damage":      "1d8+3",
        "description": "Savaşçıların vazgeçilmezi, ağır çelikten işlenmiş uzun kılıç.",
        "icon":        "⚔️",
        "equipped":    True,
    },
    "Paladin": {
        "name":        "Şövalye Kılıcı",
        "type":        "weapon",
        "damage":      "1d10+2",
        "description": "Kutsal işaretlerle bezenmiş, şövalyelere yaraşır iki el kılıcı.",
        "icon":        "🗡️",
        "equipped":    True,
    },
    "Ranger": {
        "name":        "Uzun Yay",
        "type":        "weapon",
        "damage":      "1d8+2",
        "description": "İzci yapımı, hassas nişan alabilen uzun yay.",
        "icon":        "🏹",
        "equipped":    True,
    },
    "Rogue": {
        "name":        "Hançer Çifti",
        "type":        "weapon",
        "damage":      "1d6+3",
        "description": "Her iki elde birer hançer; hız ve sessizlik için üretilmiş.",
        "icon":        "🗡️",
        "equipped":    True,
    },
    "Cleric": {
        "name":        "Kutsal Topuz",
        "type":        "weapon",
        "damage":      "1d8+1",
        "description": "Tanrı'nın gücünü taşıyan, sembolik kabartmalı demir topuz.",
        "icon":        "🔨",
        "equipped":    True,
    },
    "Wizard": {
        "name":        "Büyücü Asası",
        "type":        "weapon",
        "damage":      "1d4+2",
        "description": "Büyü enerjisini kanalize eden, kristal uçlu asa.",
        "icon":        "🪄",
        "equipped":    True,
    },
}

# Zırh türleri ve AC hesaplama kuralları:
#   light  → base_ac + DEX (tüm)
#   medium → base_ac + min(DEX, 2)
#   heavy  → base_ac (DEX eklenmez)
LEGACY_INITIAL_ARMORS: dict[str, dict] = {   # eski kayıtlarda
    "Warrior": {
        "name":        "Plaka Zırh",
        "type":        "armor",
        "armor_type":  "heavy",
        "base_ac":     16,
        "description": "Demirden dövülmüş tam kapak plaka zırh. Ağır ama koruyucu.",
        "icon":        "🛡️",
        "equipped":    True,
    },
    "Paladin": {
        "name":        "Kutsal Levha Zırh",
        "type":        "armor",
        "armor_type":  "heavy",
        "base_ac":     17,
        "description": "Kutsal sembollerle işlenmiş, şövalye levha zırhı.",
        "icon":        "🛡️",
        "equipped":    True,
    },
    "Ranger": {
        "name":        "Deri Zırh",
        "type":        "armor",
        "armor_type":  "medium",
        "base_ac":     13,
        "description": "Sertleştirilmiş kalın deri; hareketi kısıtlamadan koruma sağlar.",
        "icon":        "🧥",
        "equipped":    True,
    },
    "Cleric": {
        "name":        "Pul Zırh",
        "type":        "armor",
        "armor_type":  "medium",
        "base_ac":     14,
        "description": "Üst üste binen metal pullarla kaplı deri zırh; savaşan din adamlarının tercihi.",
        "icon":        "⛓️",
        "equipped":    True,
    },
    "Rogue": {
        "name":        "Hafif Deri Zırh",
        "type":        "armor",
        "armor_type":  "light",
        "base_ac":     11,
        "description": "İnce ve esnek deri zırh; hızı ön planda tutan hırsız tercihi.",
        "icon":        "🥷",
        "equipped":    True,
    },
    "Wizard": {
        "name":        "Büyülü Kaftan",
        "type":        "armor",
        "armor_type":  "light",
        "base_ac":     11,
        "description": "Büyü enerjisiyle dokunulmuş ince kumaş kaftan.",
        "icon":        "👘",
        "equipped":    True,
    },
}

# Köken hikayeleri
ORIGINS: dict[str, dict] = {
    "exile": {
        "quest": "Sürgün edildiğim topraklara geri dönmenin ve adımı temizlemenin yolunu bul",
        "epilogue": "Seni sürgün eden topraklara haber ulaşıyor: adın artık bir hainin değil, bir kurtarıcının adı olarak anılıyor. Eve dönüş yolu ilk kez açık.",
        "items": [
            {"name": "Eski Mektup", "type": "quest_item", "description": "Krali mühürlü, sırrı olan bir mektup"},
            {"name": "Küçük Hançer", "type": "weapon", "damage": "1d4", "description": "Aileden kalma, köhne ama güvenilir"},
        ],
    },
    "wanderer": {
        "quest": "Efsanevi Karanlık Tapınak'ın gizli girişini bul ve içindeki sırrı öğren",
        "epilogue": "Karanlık Tapınak'ın sırrı hâlâ uzakta, ama bu macerada bulduğun eski bir işaret yolunun doğru olduğunu fısıldıyor. Çantanı yeniden omzuna alıyorsun.",
        "items": [
            {"name": "Yolcu Sırt Çantası", "type": "misc", "description": "Temel malzemeler içeriyor"},
            {"name": "Şifa Merhemi", "type": "consumable", "heal": 8, "count": 2},
        ],
    },
    "avenger": {
        "quest": "Ailemi yok eden Karanlık Lord'u bul ve hesap sor",
        "epilogue": "Karanlık Lord'un izi bu karanlığın derinliklerinde bir kez daha belirdi. Hesap henüz kapanmadı, ama artık nereye bakacağını biliyorsun.",
        "items": [
            {"name": "Aile Madalyonu", "type": "quest_item", "description": "Anılar ve öfkeyle dolu"},
            {"name": "Kısa Kılıç", "type": "weapon", "damage": "1d6", "description": "Babanın kılıcı"},
        ],
    },
}


ORIGINS.update({
    "noble": {
        "quest": "Ailenin lekelenen onurunu geri kazan ve adını yeniden yücelt",
        "epilogue": "Hanenin lekeli adı meyhanelerde yeniden saygıyla anılıyor. Mühür yüzüğünü takarken ilk kez utanç değil, gurur duyuyorsun.",
        "items": [
            {"name": "Mühür Yüzüğü", "type": "quest_item", "description": "Soylu hanenin armasını taşıyan altın yüzük"},
            {"name": "Kese Dolusu Altın", "type": "misc", "description": "Yolculuk için ailenin verdiği harçlık"},
        ],
        "gold_bonus": 40,
    },
    "scholar": {
        "quest": "Yasak bir kitapta okuduğun kadim sırrın doğru olup olmadığını öğren",
        "epilogue": "Yasak kitapta okuduğun sırrın bir parçası gözlerinin önünde gerçek oldu. Günlüğüne yeni bir sayfa ekliyorsun: \"Doğruymuş.\"",
        "items": [
            {"name": "Yıpranmış Günlük", "type": "quest_item", "description": "Notlar, çizimler ve çözülmemiş şifreler"},
            {"name": "Şifa Merhemi", "type": "consumable", "heal": 8, "count": 1},
        ],
    },
    "soldier": {
        "quest": "Savaşta kaybettiğin birliğinin son emrini yerine getir",
        "epilogue": "Birliğinin son emri neydi bilmiyorsun, ama bugün masumları korudun. Künyeyi avucunda sıkarken, eski yoldaşlarının bundan memnun olacağını düşünüyorsun.",
        "items": [
            {"name": "Asker Künyesi", "type": "quest_item", "description": "Üzerinde silik bir birlik numarası"},
            {"name": "Sargı Bezi", "type": "consumable", "heal": 6, "count": 2},
        ],
    },
    "criminal": {
        "quest": "Peşindeki eski çeteden kurtul ve yeni bir hayat kur",
        "epilogue": "Peşindeki çete, bu maceradan sonra adını korkuyla anıyor. Belki de yeni bir hayat, sandığından daha yakındır.",
        "items": [
            {"name": "Maymuncuk Seti", "type": "misc", "description": "Kilitlerin sessiz düşmanı"},
            {"name": "Çalıntı Mücevher", "type": "misc", "description": "Satılırsa iyi para eder ama dikkat çeker"},
        ],
    },
})

# Her karaktere verilen başlangıç iksiri
STARTER_POTION = {"key": "potion_healing", "name": "Şifa İksiri", "type": "consumable", "heal": 10, "count": 2,
                  "rarity": "common", "srd": "Potion of Healing",
                  "description": "Kırmızı, acı bir sıvı. Yaraları hızla kapatır."}

# başlangıç ekipmanı SRD eşyalarıdır (engine/items.py → STARTERS). Eski sabit hasarlı sözlükler
# eski kayıtlarda yaşamaya devam eder; aşağıdaki tablolar CLI ve testler için yeni kitten türetilir.
def _starter_tables():
    from engine import items as _itm
    ws, ars = {}, {}
    for c in ("Warrior", "Paladin", "Ranger", "Rogue", "Cleric", "Wizard"):
        ws[c], ars[c] = _itm.starter_kit(c)
    return ws, ars


CLASS_INITIAL_WEAPONS, CLASS_INITIAL_ARMORS = _starter_tables()


def prog_items_starter(char_class: str) -> tuple[dict, dict]:
    from engine import items as _itm
    return _itm.starter_kit(char_class)


def _calc_modifier(value: int) -> int:
    return (value - 10) // 2


def _calc_ac(armor: dict, dex_modifier: int) -> int:
    """Zırh tipine ve DEX modifikatörüne göre AC hesaplar.

    light  → base_ac + DEX (tüm)
    medium → base_ac + min(DEX, 2)
    heavy  → base_ac (DEX eklenmez)
    """
    base   = armor.get("base_ac", 10)
    a_type = armor.get("armor_type", "light")
    if a_type == "heavy":
        return base
    if a_type == "medium":
        return base + min(dex_modifier, 2)
    # light (varsayılan)
    return base + dex_modifier


class StateManager:
    def __init__(self, save_path: Optional[str] = None):
        SAVES_DIR.mkdir(exist_ok=True)
        self.save_path = (
            Path(save_path) if save_path else SAVES_DIR / "game_state.json"
        )

    # ------------------------------------------------------------------ #
    #  Yeni Oyun                                                           #
    # ------------------------------------------------------------------ #
    def create_new_game(self, character_config: dict) -> dict:
        """
        Karakter yapılandırmasından tam bir oyun durumu oluşturur ve kaydeder.

        character_config beklenen anahtarlar:
          name, race, class, stats (dict), origin ('exile'|'wanderer'|'avenger')
        """
        char_class = character_config.get("class", "Warrior")
        race       = character_config.get("race", "Human")
        stats      = character_config.get("stats", self._default_stats(char_class))
        origin_key = character_config.get("origin", "wanderer")
        origin     = ORIGINS.get(origin_key, ORIGINS["wanderer"])

        modifiers     = {k: _calc_modifier(v) for k, v in stats.items()}
        max_hp        = CLASS_HP_DIE.get(char_class, 8) + modifiers.get("CON", 0)
        max_hp        = max(max_hp, 1)
        max_mana      = 10 + modifiers.get("INT", 0) * 2
        start_weapon, start_armor = prog_items_starter(char_class)
        ac            = _calc_ac(start_armor, modifiers.get("DEX", 0))

        sheet = {"class": char_class, "level": 1, "stats": dict(stats),
                 "equipment": {"weapon": start_weapon, "armor": start_armor},
                 "hp": {"current": max_hp, "max": max_hp}, "mana": {"current": 999, "max": 999}}
        prog.init_class_data(sheet, character_config.get("spells"))
        skills_learned, max_mana, ac = sheet["skills_learned"], sheet["mana"]["max"], sheet["ac"]

        state = {
            "meta": {
                "version":          "1.0",
                "session_id":       str(uuid.uuid4()),
                "created_at":       datetime.now().isoformat(),
                "playtime_seconds": 0,
                "origin":           origin_key,
            },
            "character": {
                "name":           character_config.get("name", "Kahraman"),
                "race":           race,
                "class":          char_class,
                "level":          1,
                "experience":     0,
                "proficiency":    2,
                "hp":             {"current": max_hp, "max": max_hp},
                "mana":           {"current": max_mana, "max": max_mana},
                "stats":          stats,
                "modifiers":      modifiers,
                "ac":             ac,
                "equipment": {
                    "weapon": start_weapon,
                    "armor":  start_armor,
                },
                "skills":         CLASS_SKILLS.get(char_class, []),
                "skills_learned": skills_learned,
                "class_data":     sheet["class_data"],
                "inventory":      origin.get("items", []),
                "gold":           50,
                "status_effects": [],
            },
            "world": {
                "current_location": random.choice([
                    "Shadowveil Tavernası", "Zehirli Bataklık", "Terk Edilmiş Maden", 
                    "Gölgeli Orman", "Kanlı Liman", "Harabe Tapınak", "Yeraltı Mezarlığı", "Sürgünler Vadisi"
                ]),
                "time_of_day":      "akşam",
                "weather":          "bulutlu",
                "active_quest":     origin.get("quest", "Bilinmeyeni keşfet"),
                "completed_quests": [],
                "world_flags":      {},
                "location_history": [],
            },
            "npcs": {
                "tavern_keeper": {
                    "name":     "Rowan",
                    "role":     "Taverna Sahibi",
                    "relationship": 0.1,
                    "personality": {
                        "openness": 0.4, "conscientiousness": 0.8,
                        "extraversion": 0.6, "agreeableness": 0.7,
                        "neuroticism": 0.2,
                    },
                    "secrets": [],
                    "dialogue_history_turns": [],
                }
            },
            "story": {
                "summary":        f"{character_config.get('name', 'Kahraman')} maceraya ilk adımını atıyor...",
                "history":        [],
                "context_window": 10,
            },
            "combat": {
                "in_combat":           False,
                "round":               0,
                "current_turn_index":  0,
                "initiative_order":    [],
                "enemies":             [],
            },
        }

        self.save(state)
        return state

    # ------------------------------------------------------------------ #
    #  CRUD                                                                #
    # ------------------------------------------------------------------ #
    def load(self) -> Optional[dict]:
        if not self.save_path.exists():
            return None
        with open(self.save_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def save(self, state: dict) -> None:
        SAVES_DIR.mkdir(exist_ok=True)
        with open(self.save_path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)

    def exists(self) -> bool:
        return self.save_path.exists()

    def update_playtime(self, seconds: int) -> None:
        state = self.load()
        if state:
            state["meta"]["playtime_seconds"] += seconds
            self.save(state)

    # ------------------------------------------------------------------ #
    #  Seviye Atlamaç (Level Up)                                           #
    # ------------------------------------------------------------------ #
    def check_and_apply_level_up(self, state: dict) -> list[str]:
        """XP'ye göre seviye atlama — kurallar engine/progression.apply_level_up'ta (DB yoluyla aynı kod).
        Kazanılan özellik adlarını döndürür; boş liste → seviye atlanmadı."""
        summary = prog.apply_level_up(state["character"])
        return list(summary["features"]) if summary else []

    # ------------------------------------------------------------------ #
    #  Yardimci                                                            #
    # ------------------------------------------------------------------ #
    @staticmethod
    def _default_stats(char_class: str) -> dict[str, int]:
        defaults = {
            "Warrior":  {"STR": 16, "DEX": 12, "CON": 14, "INT": 8,  "WIS": 10, "CHA": 10},
            "Rogue":    {"STR": 10, "DEX": 16, "CON": 12, "INT": 13, "WIS": 11, "CHA": 14},
            "Wizard":   {"STR": 8,  "DEX": 12, "CON": 10, "INT": 17, "WIS": 14, "CHA": 12},
            "Cleric":   {"STR": 12, "DEX": 10, "CON": 13, "INT": 12, "WIS": 16, "CHA": 14},
            "Ranger":   {"STR": 12, "DEX": 15, "CON": 13, "INT": 11, "WIS": 14, "CHA": 10},
            "Paladin":  {"STR": 15, "DEX": 10, "CON": 13, "INT": 10, "WIS": 12, "CHA": 15},
        }
        return defaults.get(char_class, defaults["Warrior"])
