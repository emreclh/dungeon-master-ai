"""
Zar Mekanizması — D4'ten D100'e tüm zar tipleri
DiceResult dataclass ile sonuç sarmalanır.
"""
import random
from dataclasses import dataclass, field
from typing import Literal, Optional

DieType = Literal["d4", "d6", "d8", "d10", "d12", "d20", "d100"]


@dataclass
class DiceResult:
    die: str
    raw: int
    modifier: int
    total: int
    is_critical_hit: bool = False
    is_critical_fail: bool = False
    label: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "die": self.die,
            "raw": self.raw,
            "modifier": self.modifier,
            "total": self.total,
            "is_critical_hit": self.is_critical_hit,
            "is_critical_fail": self.is_critical_fail,
            "label": self.label,
        }

    def describe(self) -> str:
        """İnsan okunabilir sonuç açıklaması."""
        parts = [f"{self.die.upper()}: {self.raw}"]
        if self.modifier != 0:
            parts.append(f"{'+'if self.modifier > 0 else ''}{self.modifier}")
        parts.append(f"= {self.total}")
        if self.is_critical_hit:
            parts.append("🎯 KRİTİK BAŞARI!")
        elif self.is_critical_fail:
            parts.append("💀 KRİTİK BAŞARISIZLIK!")
        return " ".join(parts)


class DiceRoller:
    DIE_FACES: dict[str, int] = {
        "d4": 4, "d6": 6, "d8": 8,
        "d10": 10, "d12": 12, "d20": 20, "d100": 100
    }

    def roll(self, die: DieType = "d20", modifier: int = 0,
             label: Optional[str] = None) -> DiceResult:
        """Belirtilen zar tipini atar."""
        faces = self.DIE_FACES[die]
        raw = random.randint(1, faces)
        total = raw + modifier
        return DiceResult(
            die=die,
            raw=raw,
            modifier=modifier,
            total=total,
            is_critical_hit=(die == "d20" and raw == 20),
            is_critical_fail=(die == "d20" and raw == 1),
            label=label,
        )

    def roll_with_advantage(self, modifier: int = 0,
                             label: Optional[str] = None) -> DiceResult:
        """Avantajlı atış — iki zardan yüksek olanı seç."""
        r1, r2 = random.randint(1, 20), random.randint(1, 20)
        best = max(r1, r2)
        return DiceResult(
            die="d20", raw=best, modifier=modifier, total=best + modifier,
            is_critical_hit=(best == 20), is_critical_fail=(best == 1),
            label=label,
        )

    def roll_with_disadvantage(self, modifier: int = 0,
                                label: Optional[str] = None) -> DiceResult:
        """Dezavantajlı atış — iki zardan düşük olanı seç."""
        r1, r2 = random.randint(1, 20), random.randint(1, 20)
        worst = min(r1, r2)
        return DiceResult(
            die="d20", raw=worst, modifier=modifier, total=worst + modifier,
            is_critical_hit=(worst == 20), is_critical_fail=(worst == 1),
            label=label,
        )

    def determine_check(
        self,
        stat: str,
        modifiers: dict,
        dc: int = 15,
        mode: str = "normal",
    ) -> tuple[DiceResult, bool]:
        """
        Stat check yapar.
        mode: 'normal' | 'advantage' | 'disadvantage'
        """
        modifier = modifiers.get(stat, 0)
        if mode == "advantage":
            result = self.roll_with_advantage(modifier, label=stat)
        elif mode == "disadvantage":
            result = self.roll_with_disadvantage(modifier, label=stat)
        else:
            result = self.roll("d20", modifier, label=stat)
        return result, result.total >= dc

    def roll_stat_block(self) -> dict[str, int]:
        """
        D&D 5e stat blok üretimi:
        Her stat için 4d6 at, en düşüğü çıkar, topla.
        """
        stat_names = ["STR", "DEX", "CON", "INT", "WIS", "CHA"]
        stats = {}
        for stat in stat_names:
            rolls = [random.randint(1, 6) for _ in range(4)]
            stats[stat] = sum(sorted(rolls)[1:])  # En düşüğü at
        return stats

    def roll_damage(self, damage_expr: str) -> int:
        """
        Hasar ifadesini çözümler. '2d6+3', '1d8', '1d4-1' formatları.
        """
        damage_expr = damage_expr.lower().strip()
        bonus = 0

        if "+" in damage_expr:
            parts = damage_expr.split("+")
            bonus = int(parts[1])
            damage_expr = parts[0]
        elif "-" in damage_expr and not damage_expr.startswith("-"):
            parts = damage_expr.split("-")
            bonus = -int(parts[1])
            damage_expr = parts[0]

        if "d" in damage_expr:
            count, faces = damage_expr.split("d")
            count = int(count) if count else 1
            faces = int(faces)
            total = sum(random.randint(1, faces) for _ in range(count))
            return max(0, total + bonus)

        return max(0, int(damage_expr) + bonus)
