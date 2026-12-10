"""
Combat Engine — Initiative tabanlı D&D 5e savaş sistemi.

Özellikler:
  - Initiative: DEX modifier + D20 (oyuncu ve tüm düşmanlar)
  - Düşman grupları: 2-3 düşman, şablon tabanlı
  - Otomatik düşman turları: Her oyuncu hamlesi sonrası tüm canlı düşmanlar saldırır
  - XP + Loot: Savaş bitince dağıtılır
  - Anahtar kelime tespiti: Otomatik savaş başlatma için
"""
import random
import re
import uuid
from copy import deepcopy
from typing import Optional

from engine.dice import DiceRoller

dice = DiceRoller()

# ------------------------------------------------------------------ #
#  Düşman Şablonları                                                   #
# ------------------------------------------------------------------ #
ENEMY_TEMPLATES: dict[str, dict] = {
    "goblin": {
        "name":      "Goblin",
        "hp":        7,
        "ac":        11,
        "atk_bonus": 2,
        "damage":    "1d4+1",
        "xp":        50,
        "icon":      "👺",
        "loot":      {"gold": (2, 8)},           # (min, max)
    },
    "ork": {
        "name":      "Ork Bekçi",
        "hp":        15,
        "ac":        13,
        "atk_bonus": 4,
        "damage":    "1d6+2",
        "xp":        100,
        "icon":      "👹",
        "loot":      {"gold": (5, 15)},
    },
    "bandit": {
        "name":      "Soyguncu",
        "hp":        11,
        "ac":        12,
        "atk_bonus": 3,
        "damage":    "1d4+2",
        "xp":        75,
        "icon":      "🗡",
        "loot":      {"gold": (4, 12)},
    },
    "skeleton": {
        "name":      "İskelet",
        "hp":        13,
        "ac":        13,
        "atk_bonus": 2,
        "damage":    "1d4+1",
        "xp":        50,
        "icon":      "💀",
        "loot":      {"gold": (0, 4)},
    },
    "dark_knight": {
        "name":      "Karanlık Şövalye",
        "hp":        32,
        "ac":        18,
        "atk_bonus": 7,
        "damage":    "1d10+4",
        "xp":        200,
        "icon":      "🤺",
        "loot":      {"gold": (20, 40)},
    },
    "spider": {
        "name":      "Dev Örümcek",
        "hp":        26,
        "ac":        14,
        "atk_bonus": 5,
        "damage":    "1d8+3",
        "xp":        100,
        "icon":      "🕷",
        "loot":      {"gold": (0, 5)},
    },
}

UNDEAD_TYPES = {"skeleton", "zombie", "ghoul", "wight", "shadow", "vampire_spawn", "undead_commander", "shadow_herald"}

# Otomatik savaş başlatma anahtar kelimeleri
COMBAT_KEYWORDS: set[str] = {
    # Türkçe
    "saldır", "saldırı", "vur", "dövüş", "kavga", "atak", "hücum",
    "öldür", "bıçakla", "vuruş", "darbe indir", "kılıcımı çek", "baltamı",
    "ok at", "ateş et", "büyü at", "büyüsaldır",
    # Türkçe ASCII (Yazım hataları için)
    "saldir", "saldiri", "dovus", "hucum", "oldur", "bicakla", "vurus",
    "buyu at", "buyusaldir",
    # İngilizce (oyuncu yazabilir)
    "attack", "fight", "kill", "slash", "stab", "shoot",
}


# ------------------------------------------------------------------ #
#  Yardımcı                                                            #
# ------------------------------------------------------------------ #
def detect_combat_trigger(action: str) -> bool:
    """Aksiyonda savaş anahtar kelimesi var mı kontrol eder."""
    lower = action.lower()
    return any(kw in lower for kw in COMBAT_KEYWORDS)


def detect_flee_attempt(action: str) -> bool:
    """Kaçma girişimi tespiti."""
    keywords = {"kaç", "kaçmak", "kaçalım", "geri", "geri çekil", "flee", "run", "retreat"}
    lower = action.lower()
    return any(kw in lower for kw in keywords)


_END_TURN = re.compile(r"\b(?:tur|sıra)(?:u|m|yı|umu|mı)?\s+(?:bitir|geç|sonlandır|pas)\w*|^\W*(?:pas(?:\s+geç\w*)?|bekl(?:e|iyorum|erim))\W*$")


def detect_end_turn(action: str) -> bool:
    """Haritada savaş: "turu geç", "turumu bitiriyorum", "pas", "bekliyorum"."""
    return bool(_END_TURN.search(action.replace("I", "ı").replace("İ", "i").lower()))


def _roll_initiative(dex_modifier: int) -> int:
    return random.randint(1, 20) + dex_modifier


# ------------------------------------------------------------------ #
#  Combat Engine                                                       #
# ------------------------------------------------------------------ #
class CombatEngine:

    def start_combat(
        self,
        enemy_type: str,
        count:      int,
        character:  dict,
    ) -> dict:
        """
        Savaşı başlatır.
        Returns: Güncellenmesi gereken combat state bloğu.
        
        count: 2 veya 3 tavsiye edilir.
        """
        count = max(1, min(count, 4))  # 1-4 arası sınırla
        template = ENEMY_TEMPLATES.get(enemy_type, ENEMY_TEMPLATES["goblin"])

        enemies = []
        for i in range(count):
            enemy = {
                "id":        f"{enemy_type}_{uuid.uuid4().hex[:6]}",
                "type":      enemy_type,
                "name":      template["name"] if count == 1 else f"{template['name']} #{i+1}",
                "icon":      template["icon"],
                "hp":        {"current": template["hp"], "max": template["hp"]},
                "ac":        template["ac"],
                "atk_bonus": template["atk_bonus"],
                "damage":    template["damage"],
                "xp":        template["xp"],
                "loot":      template.get("loot", {"gold": (0, 5)}),
                "alive":     True,
            }
            enemies.append(enemy)

        # Initiative rolleri
        char_dex_mod  = character.get("modifiers", {}).get("DEX", 0)
        player_init   = _roll_initiative(char_dex_mod)

        order = [
            {
                "id":         "player",
                "name":       character.get("name", "Oyuncu"),
                "initiative": player_init,
                "type":       "player",
            }
        ]
        for e in enemies:
            e_dex = 0  # Düşmanların DEX modifier'ı şablona eklenebilir ileride
            order.append({
                "id":         e["id"],
                "name":       e["name"],
                "initiative": _roll_initiative(e_dex),
                "type":       "enemy",
            })

        # Yüksekten düşüğe sırala (eşitlikte oyuncu önce)
        order.sort(key=lambda x: (x["initiative"], x["type"] == "player"), reverse=True)

        return {
            "in_combat":          True,
            "round":              1,
            "current_turn_index": 0,
            "initiative_order":   order,
            "enemies":            enemies,
        }

    def apply_player_attack(
        self,
        character: dict,
        combat_state: dict,
        target_id: Optional[str] = None,
    ) -> dict:
        """
        Oyuncunun Saldır aksiyonu — kurallar engine/abilities.weapon_attack_action'da (Ekstra Saldırı,
        Sinsi Saldırı, savaş tarzları, kritik eşiği…). Eski dönüş biçimi korunur (CLI uyumu).
        Returns: {"atk_result", "hit", "damage", "target", "target_died", "lines"}
        """
        from engine import abilities
        r = abilities.weapon_attack_action(character, combat_state, target_id)
        tgt = r["target"]
        return {"atk_result": r["atk"], "hit": r["hit"], "damage": r["damage"], "target": tgt,
                "target_died": bool(tgt) and not tgt.get("alive", True), "lines": r["lines"]}

    def apply_player_skill(
        self,
        character: dict,
        combat_state: dict,
        target_id: Optional[str] = None,
        skill_id: str = "",
    ) -> dict:
        """
        Sınıf özelliği ya da büyü (engine/abilities.use_ability). Kullanılamıyorsa normal saldırıya düşer.
        Dönüşte iyileşme eski biçimdeki gibi negatif hasar olarak da verilir.
        """
        from engine import abilities
        try:
            r = abilities.use_ability(character, combat_state, skill_id, target_id)
        except abilities.AbilityError:
            return self.apply_player_attack(character, combat_state, target_id)
        tgt = r["target"]
        dmg = r["damage"] if r["damage"] else -r.get("heal", 0)
        return {"atk_result": r["atk"] or dice.roll("d20", 0, label="SKILL"), "hit": r["hit"], "damage": dmg,
                "target": tgt, "target_died": bool(tgt) and not tgt.get("alive", True), "lines": r["lines"]}

    def apply_enemy_attacks(
        self,
        character:    dict,
        combat_state: dict,
    ) -> tuple[list[dict], int]:
        """
        Tüm canlı düşmanların oyuncuya saldırışını hesaplar.
        
        Returns: (enemy_actions_list, total_damage_taken)
          enemy_actions_list: [{name, hit, damage, atk_roll, player_ac}]
        """
        enemies      = combat_state.get("enemies", [])
        player_ac    = character.get("ac", 10) + combat_state.pop("player_ac_bonus", 0)
        total_dmg    = 0
        enemy_actions: list[dict] = []

        for enemy in enemies:
            if not enemy.get("alive", True):
                enemy_actions.append({
                    "name":    enemy["name"],
                    "alive":   False,
                    "hit":     False,
                    "damage":  0,
                    "atk_roll": 0,
                    "player_ac": player_ac,
                })
                continue

            # Düşman saldırı zarı
            atk_total = random.randint(1, 20) + enemy.get("atk_bonus", 4)
            hit       = atk_total >= player_ac
            dmg       = 0

            if hit:
                dmg        = dice.roll_damage(enemy.get("damage", "1d6+2"))
                total_dmg += dmg

            enemy_actions.append({
                "id":        enemy.get("id"),
                "type":      enemy.get("type", ""),   # durum etkileri için (engine/status_effects.py)
                "name":      enemy["name"],
                "icon":      enemy.get("icon", "⚔"),
                "alive":     True,
                "hit":       hit,
                "damage":    dmg,
                "atk_roll":  atk_total,
                "player_ac": player_ac,
            })

        return enemy_actions, total_dmg

    def advance_round(self, combat_state: dict) -> dict:
        """
        Round sayısını artırır.
        (Bu sistemde oyuncu 1 hamle = tüm düşmanlar da 1 hamle modeli)
        """
        combat_state["round"] += 1
        return combat_state

    def check_combat_end(
        self,
        combat_state: dict,
        character:    dict,
    ) -> str:
        """
        'victory' | 'defeat' | 'ongoing' döndürür.
        """
        enemies = combat_state.get("enemies", [])
        if all(not e.get("alive", True) for e in enemies):
            return "victory"
        if character.get("hp", {}).get("current", 1) <= 0:
            return "defeat"
        return "ongoing"

    def resolve_combat_end(
        self,
        combat_state: dict,
        character:    dict,
    ) -> dict:
        """
        Savaş bitince XP ve altın hesaplar.
        Returns: {xp_gained, gold_gained}
        """
        enemies    = combat_state.get("enemies", [])
        xp_gained  = sum(e.get("xp", 0)  for e in enemies)
        gold_gained = sum(
            random.randint(*e.get("loot", {}).get("gold", (0, 0)))
            for e in enemies
        )
        return {"xp_gained": xp_gained, "gold_gained": gold_gained}

    def end_combat(self, combat_state: dict) -> dict:
        """Temiz combat state döndürür (savaş bitti)."""
        return {
            "in_combat":          False,
            "round":              0,
            "current_turn_index": 0,
            "initiative_order":   [],
            "enemies":            [],
        }

    def flee_attempt(
        self,
        character: dict,
        dc: int = 12,
    ) -> dict:
        """
        Kaçma girişimi — DEX kontrol DC 12.
        Returns: {success, roll_total, roll_raw, modifier}
        """
        dex_mod    = character.get("modifiers", {}).get("DEX", 0)
        atk_result = dice.roll("d20", dex_mod, label="DEX")
        success    = atk_result.total >= dc
        return {
            "success":  success,
            "roll_raw": atk_result.raw,
            "modifier": dex_mod,
            "total":    atk_result.total,
            "dc":       dc,
        }


# ------------------------------------------------------------------ #
#  Global motor örneği                                                 #
# ------------------------------------------------------------------ #
combat_engine = CombatEngine()
