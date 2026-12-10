"""
Görev ve Konum Paneli — kampanya hedefi, gidilebilecek yerler, konuşulabilecek kişiler,
dinlenme ve (güvenli bölgelerde) iksir alma.
"""
from typing import Callable, Optional
import flet as ft
from flet_app.theme import (
    SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED,
    GREEN_LIGHT, AMBER_LIGHT, PURPLE_LIGHT, panel_style, divider,
)


def _small_btn(text, on_click, color=GOLD_LIGHT, border=GOLD_DIM, tooltip=None, disabled=False):
    return ft.Button(
        text, on_click=on_click, tooltip=tooltip, disabled=disabled,
        style=ft.ButtonStyle(color=color, bgcolor=SURFACE2, overlay_color=GOLD + "22",
                             shape=ft.RoundedRectangleBorder(radius=8), side=ft.BorderSide(1, border),
                             padding=ft.Padding.symmetric(horizontal=10, vertical=8)),
    )


class QuestPanel(ft.Container):
    def __init__(self):
        self._title = ft.Text("", size=13, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD, font_family="Cinzel")
        self._stage = ft.Text("", size=11, color=TEXT_MUTED)
        self._bar = ft.ProgressBar(value=0, color=GOLD, bgcolor=SURFACE3, height=5)
        self._objective = ft.Text("", size=13, color=TEXT, no_wrap=False)
        self._side_title = ft.Text("YAN GÖREVLER", size=9, color=TEXT_MUTED, visible=False)
        self._side = ft.Column(spacing=4, tight=True)
        super().__init__(
            content=ft.Column([
                ft.Text("📜 GÖREV", size=9, color=TEXT_MUTED),
                self._title, self._stage, self._bar,
                ft.Row([ft.Text("🎯", size=13), ft.Container(content=self._objective, expand=True)],
                       vertical_alignment=ft.CrossAxisAlignment.START, spacing=6),
                self._side_title, self._side,
            ], spacing=5, tight=True),
            **panel_style(GOLD_DIM),
        )

    def refresh(self, campaign: dict, status: str):
        self._title.value = campaign.get("title", "")
        stage, mx = campaign.get("stage", 1), campaign.get("max_stage", 4)
        self._stage.value = f"Aşama {stage}/{mx} — {campaign.get('stage_title', '')}"
        self._bar.value = min(1.0, stage / mx if mx else 0)
        if status == "awaiting_choice":
            self._objective.value = "Kaderi belirleyecek seçimi yap."
        elif status == "completed":
            self._objective.value = "Kampanya tamamlandı."
            self._bar.value = 1.0
        else:
            self._objective.value = campaign.get("objective", "")
        self._side.controls.clear()
        for q in campaign.get("side_quests") or []:
            done, ready = q.get("status") == "done", q.get("status") == "ready"
            self._side.controls.append(ft.Column([
                ft.Text(("✔ " if done else "❗ " if ready else "◇ ") + q.get("title", ""), size=12,
                        color=TEXT_MUTED if done else AMBER_LIGHT if ready else GOLD_LIGHT),
                ft.Text(q.get("objective", ""), size=11, color=TEXT_MUTED, no_wrap=False, visible=not done),
            ], spacing=1, tight=True))
        self._side_title.visible = bool(self._side.controls)
        try:
            self.update()
        except Exception:
            pass


class LocationPanel(ft.Container):
    """on_travel(key, name), on_talk(key, name), on_rest(), on_buy()"""

    def __init__(self, on_travel: Callable, on_talk: Callable, on_rest: Callable, on_buy: Callable):
        self._on_travel, self._on_talk, self._on_rest, self._on_buy = on_travel, on_talk, on_rest, on_buy
        self._name = ft.Text("", size=15, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD, font_family="Cinzel")
        self._safe = ft.Text("", size=10)
        self._desc = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False, italic=True)
        self._exits = ft.Column(spacing=6, tight=True)
        self._npcs = ft.Column(spacing=6, tight=True)
        self._npc_title = ft.Text("KİŞİLER", size=9, color=TEXT_MUTED)
        self._actions = ft.Row(spacing=6, wrap=True, run_spacing=6)
        self._miniboss = ft.Text("", size=12, color=AMBER_LIGHT, visible=False, no_wrap=False,
                                 tooltip="Ara boss: yenince bir sonraki aşama açılır. Saldırmak için hamlende 'saldır' yaz.")
        self._busy = False
        super().__init__(
            content=ft.Column([
                ft.Text("📍 KONUM", size=9, color=TEXT_MUTED),
                ft.Row([ft.Container(content=self._name, expand=True), self._safe]),
                self._desc,
                self._miniboss,
                divider(),
                ft.Text("YOLLAR", size=9, color=TEXT_MUTED),
                self._exits,
                self._npc_title,
                self._npcs,
                divider(),
                self._actions,
            ], spacing=6, tight=True),
            **panel_style(),
        )

    def refresh(self, location: dict, shop: Optional[dict], gold: int, enabled: bool):
        self._name.value = location.get("name", "?")
        safe = location.get("safe", False)
        self._safe.value = "🛡 Güvenli" if safe else "⚠ Tehlikeli"
        self._safe.color = GREEN_LIGHT if safe else AMBER_LIGHT
        self._desc.value = location.get("description", "")
        mb = location.get("miniboss")
        self._miniboss.value = f"{mb.get('icon', '👹')} Burada {mb['name']} bekliyor" if mb else ""
        self._miniboss.visible = bool(mb)

        self._exits.controls.clear()
        for ex in location.get("exits", []):
            label = f"{'➜' if ex['open'] else '🔒'} {ex['name']}" + (" ✓" if ex.get("visited") else "")
            self._exits.controls.append(_small_btn(
                label, lambda e, k=ex["key"], n=ex["name"]: self._on_travel(k, n),
                color=GOLD_LIGHT if ex["open"] else TEXT_MUTED,
                tooltip=None if ex["open"] else ex.get("hint", "Kapalı"),
                disabled=not enabled or self._busy,
            ))
        self._npcs.controls.clear()
        for n in location.get("npcs", []):
            rel = n.get("relation") or {}
            mark = {"friend": " 🤝", "cold": " ❄"}.get(rel.get("tier"), "")
            tip = n.get("role", "")
            if n.get("met"):
                tip += f" · İlişki: {rel.get('label', 'nötr')} ({rel.get('score', 0):+d})"
                if rel.get("tier") == "friend":
                    tip += " — dükkânda indirim"
                elif rel.get("tier") == "cold":
                    tip += " — ipucu vermiyor; ikna (CHA) zarıyla gönlünü al"
            self._npcs.controls.append(_small_btn(
                f"💬 {n['name']}{mark}" + ("" if n.get("met") else "  •yeni"),
                lambda e, k=n["key"], nm=n["name"]: self._on_talk(k, nm),
                color=PURPLE_LIGHT, border=PURPLE_LIGHT + "66", tooltip=tip,
                disabled=not enabled or self._busy,
            ))
        self._npc_title.visible = bool(location.get("npcs"))

        self._actions.controls.clear()
        self._actions.controls.append(_small_btn(
            "🏕 Dinlen", lambda e: self._on_rest(), color=GREEN_LIGHT, border=GREEN_LIGHT + "66",
            tooltip="Can ve manayı doldurur." + ("" if safe else " Tehlikeli bölgede pusuya düşebilirsin!"),
            disabled=not enabled or self._busy))
        if shop:
            self._actions.controls.append(_small_btn(
                "🛒 Dükkân" + (" (−%20)" if shop.get("discount") else ""), lambda e: self._on_buy(),
                color=AMBER_LIGHT, border=AMBER_LIGHT + "66",
                tooltip="İksir, silah ve zırh al; eşya sat" + (" · Dost bir tanıdığın var: %20 indirim"
                                                               if shop.get("discount") else ""),
                disabled=not enabled or self._busy))
        try:
            self.update()
        except Exception:
            pass

    def set_busy(self, busy: bool):
        self._busy = busy
        for col in (self._exits, self._npcs, self._actions):
            for b in col.controls:
                if isinstance(b, ft.Button) and busy:
                    b.disabled = True
        try:
            self.update()
        except Exception:
            pass
