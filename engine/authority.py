"""
Yetkili karar — turun çözümünde "kodun kararı" ile "geçerli olan karar" ayrılır.

Tur motoru (engine/turn.py) her önemli kararı önce kodla verir, sonra Authority.rule() ile onaylatır:
    "check"   — zar atılsın mı, hangi nitelik/ZK (engine/checks.decide çıktısı)
    "roll"    — zar sonucu başarı mı (d20 + değiştirici ≥ ZK)
    "travel"  — yol açık mı (story.can_enter)
Yapay zekâlı modda yetki koddadır: CodeAuthority kararı değiştirmeden döndürür (davranış aynı).
    "fight"     — keşifteki saldırı hamlesi savaş açsın mı
    "encounter" — yolda/dinlenirken rastgele karşılaşma çıksın mı
GMAuthority aynı yerlere takılır; insan GM kodun kararını onaylar ya da değiştirir (kilidi açar, zarı yok
sayar, kendi zarını ister). Her karar kaydedilir (rulings); kodunkinden farklı olanlar GM günlüğüne yazılır.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class Ruling:
    kind: str
    code: dict                 # kodun kararı
    final: dict                # geçerli karar
    by: str = "code"           # "code" | "gm"


class Authority:
    """Varsayılan: kod yetkili. Alt sınıflar decide() ile kararı değiştirebilir."""
    name = "code"
    actor = None               # hamlesi işlenen karakter (grup turunda engine/turn yazar)

    def __init__(self):
        self.rulings: list = []

    def decide(self, kind: str, decision: dict) -> dict:
        return decision

    def rule(self, kind: str, decision: dict) -> dict:
        final = self.decide(kind, dict(decision))
        self.rulings.append(Ruling(kind, dict(decision), dict(final), "code" if final == decision else self.name))
        return final


class CodeAuthority(Authority):
    pass


GM_MODES = ("code", "none", "fail", "roll")


class GMAuthority(Authority):
    """İnsan GM'in bu tur için kararları.
    orders: {karakter_id: {"mode": "code" | "none" (zarsız başarılı) | "fail" (zarsız başarısız) | "roll", "stat", "dc"}}
    encounter: "code" | "none" | "force" — rastgele karşılaşma. GM'in onayladığı yolculukta kilitli yol açılır."""
    name = "gm"

    def __init__(self, orders: Optional[dict] = None, encounter: str = "code"):
        super().__init__()
        self.orders, self.encounter = orders or {}, encounter

    def decide(self, kind: str, decision: dict) -> dict:
        order = self.orders.get(self.actor) or {}
        mode = order.get("mode", "code")
        if kind == "travel":
            return {**decision, "ok": True, "hint": ""}
        if kind == "encounter" and self.encounter != "code":
            return {**decision, "fight": self.encounter == "force"}
        if kind == "fight" and mode != "code":
            return {**decision, "start": False}
        if kind == "check":
            if mode in ("none", "fail"):
                return {**decision, "roll": False, "stat": None, "dc": None, "success": mode == "none"}
            if mode == "roll":
                return {**decision, "roll": True, "stat": order["stat"], "dc": order["dc"]}
        return decision
