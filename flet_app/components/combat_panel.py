"""
Savaş Paneli — hedef seçimi, saldırı, sınıf özellikleri ve büyüler (seviyeye göre gruplu), eşya/parşömen, kaçma.
Kullanılamayan yetenek gri ve nedenli; Paladin için "İlahi Çarpı (isabet ederse)", büyü yükseltme seçimi.
"""
from typing import Callable, Optional
import flet as ft
from flet_app.components.grid_canvas import foe_hp
from flet_app.theme import (
    muted_text,
    SURFACE2, SURFACE3, BORDER, RED, RED_LIGHT, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED,
    GREEN_LIGHT, PURPLE_LIGHT, hp_color, panel_style, divider,
)


def _btn(text: str, on_click, color: str = GOLD_LIGHT, border: str = GOLD, bg: str = "#1a0f00",
         tooltip: Optional[str] = None, disabled: bool = False, expand: bool = False) -> ft.Button:
    # expand=False bile gönderilirse Flet düğmeyi Expanded'a sarar; sarılı (wrap) Row içinde bu Flutter yerleşim
    # hatasıdır ve tüm bölüm gri/boş kutu olarak çizilir. Bu yüzden yalnızca True iken verilir.
    return ft.Button(
        text, on_click=on_click, tooltip=tooltip, disabled=disabled, expand=True if expand else None,
        style=ft.ButtonStyle(color=color, bgcolor=bg, overlay_color=border + "33",
                             shape=ft.RoundedRectangleBorder(radius=8), side=ft.BorderSide(1, border),
                             padding=ft.Padding.symmetric(horizontal=10, vertical=8)),
    )


COND_TR = {
    "asleep": "uyuyor", "incapacitated": "kahkahadan kıvranıyor", "paralyzed": "felç", "entranced": "büyülenmiş",
    "turned": "kaçıyor", "commanded": "emre uyuyor", "banished": "sürgünde", "restrained": "ağa takılı",
    "blinded": "kör", "frightened": "korkmuş", "hindered": "yavaşlamış", "slowed": "ağırlaşmış",
    "guided": "işaretli", "chilled": "titriyor",
}


def _reach_text(s: dict) -> str:
    """Haritada menzil ve alan (kare)."""
    parts = []
    if s.get("range"):
        parts.append("dokunuş" if s["range"] == 1 else f"menzil {s['range']} kare")
    if s.get("teleport"):
        parts.append(f"{s['teleport']} kareye kadar ışınlanma")
    a = s.get("area")
    if a:
        parts.append({"sphere": "küre, yarıçap {}", "cone": "koni, {}", "cube": "küp, {}", "line": "çizgi, {}"}[a["shape"]]
                     .format(a["size"]) + " kare")
    return ", ".join(parts)


def _tr_upper(text: str) -> str:
    """Türkçe büyük harf (i → İ, ı → I)."""
    return text.replace("i", "İ").replace("ı", "I").upper()


class CombatPanel(ft.Container):
    """on_action(payload: dict) — /action'a gönderilecek savaş hamlesi."""

    def __init__(self, on_action: Callable[[dict], None], on_target: Optional[Callable] = None,
                 on_aim: Optional[Callable] = None):
        """Haritada: on_target(id) hedef değişti; on_aim(payload, yetenek) alan büyüsü/ışınlanma için kare
        seçtirir (True dönerse hamle gönderilmez, harita gönderir)."""
        self._on_action = on_action
        self._on_target, self._on_aim = on_target, on_aim
        self.grid = False
        self.heal_uid: Callable = lambda: None    # grup panelinde seçilen arkadaş ("pc_<id>") ya da None
        self._target: Optional[str] = None
        self._skills: list = []
        self._last: Optional[tuple] = None
        self._busy = False
        self._round_lbl = ft.Text("Tur 1", size=12, color=TEXT_MUTED, font_family="Consolas")
        self._boss_lbl = ft.Text("", size=11, color=GOLD_LIGHT, weight=ft.FontWeight.BOLD)
        self._init_col = ft.Column(spacing=2, tight=True)
        self._init_hdr = ft.Text("İNİSİYATİF", size=9, color=TEXT_MUTED)
        self._enemy_col = ft.Column(spacing=6, tight=True)
        self._skill_row = ft.Column(spacing=4, tight=True)
        self._smite = ft.Dropdown(label="İlahi Çarpı (isabet ederse)", width=230, dense=True, visible=False,
                                  options=[ft.DropdownOption(key="0", text="Kapalı")], value="0")
        self._upcast = ft.Dropdown(label="Büyü seviyesi", width=170, dense=True, visible=False,
                                   options=[ft.DropdownOption(key="0", text="Temel")], value="0",
                                   tooltip="Yükseltilebilir büyüleri daha yüksek seviyeden yap (daha çok mana)")
        self._conc_lbl = ft.Text("", size=11, color=PURPLE_LIGHT, visible=False)
        self._item_row = ft.Row(spacing=6, run_spacing=6, wrap=True)
        self._btn_attack = _btn("⚔ Saldır", lambda e: self.attack(), expand=True)
        self._btn_flee = _btn("🏃 Kaç", lambda e: self._send({"combat_action": "flee", "action": "Kaçmaya çalışıyorum"}),
                              color=RED_LIGHT, border=RED, bg="#1a0505", expand=True)
        super().__init__(
            content=ft.Column(
                [
                    ft.Row([ft.Text("⚔ SAVAŞ", size=14, color=RED_LIGHT, weight=ft.FontWeight.BOLD),
                            self._round_lbl], alignment=ft.MainAxisAlignment.SPACE_BETWEEN),
                    self._boss_lbl,
                    ft.Text("DÜŞMANLAR (hedef seçmek için tıkla)", size=9, color=TEXT_MUTED),
                    self._enemy_col,
                    divider(RED + "44"),
                    ft.Row([self._btn_attack, self._btn_flee], spacing=6),
                    self._smite,
                    ft.Row([ft.Text("YETENEKLER VE BÜYÜLER", size=9, color=TEXT_MUTED, expand=True)]),
                    self._conc_lbl,
                    self._upcast,
                    self._skill_row,
                    ft.Text("EŞYALAR", size=9, color=TEXT_MUTED),
                    self._item_row,
                    divider(),
                    self._init_hdr,
                    self._init_col,
                ],
                spacing=6, tight=True, scroll=ft.ScrollMode.AUTO,
            ),
            **panel_style(RED + "88"),
            visible=False,
        )

    def _send(self, payload: dict):
        if self._busy:
            return
        if self._target and payload.get("combat_action") in ("attack", "skill", "scroll"):
            payload["target_id"] = self._target
        if payload.get("combat_action") in ("attack", "skill") and self._smite.visible and self._smite.value not in (None, "0"):
            payload["smite_level"] = int(self._smite.value)
        if payload.get("upcast") and self._upcast.visible and self._upcast.value not in (None, "0"):
            lvl = int(self._upcast.value)
            if lvl > (payload.get("spell_level") or 0):
                payload["cast_level"] = lvl
        payload.pop("upcast", None)
        payload.pop("spell_level", None)
        skill = next((s for s in self._skills if s["id"] == payload.get("skill_id")), None)
        if self.grid and skill and (skill.get("area") or skill.get("teleport")) and self._on_aim:
            self._on_aim(payload, skill)
            return
        heals = payload.pop("heals", False) or bool(skill and skill.get("ally"))
        if heals and self.heal_uid():
            payload["target_id"] = self.heal_uid()
        self._on_action(payload)

    @property
    def target(self) -> Optional[str]:
        return self._target

    def attack(self):
        self._send({"combat_action": "attack", "action": "Saldırıyorum"})

    def set_busy(self, busy: bool):
        self._busy = busy
        for b in [self._btn_attack, self._btn_flee, *self._skill_buttons(), *self._item_row.controls]:
            if isinstance(b, ft.Button):
                b.disabled = busy or bool(getattr(b, "data", None) == "nomana")
        try:
            self.update()
        except Exception:
            pass

    def _skill_buttons(self) -> list:
        out = []
        for row in self._skill_row.controls:
            out += [c for c in getattr(row, "controls", []) if isinstance(c, ft.Button)]
        return out

    def _select(self, enemy_id: str, combat: dict, character: dict, skills: list, sheet: Optional[dict] = None):
        self._target = enemy_id
        self.refresh(combat, character, skills, sheet)
        if self._on_target:
            self._on_target(enemy_id)

    def set_target(self, enemy_id: str):
        """Haritada hedef seçildi."""
        self._target = enemy_id
        if self._last:
            self.refresh(*self._last)

    def refresh(self, combat: dict, character: dict, skills: list, sheet: Optional[dict] = None):
        in_combat = bool(combat and combat.get("in_combat"))
        self._skills, self._last = skills or [], (combat, character, skills, sheet)
        self._init_hdr.visible = self._init_col.visible = not self.grid      # haritada şerit olarak üstte
        self.visible = in_combat
        if not in_combat:
            self._target = None
            try:
                self.update()
            except Exception:
                pass
            return
        self._btn_attack.disabled = self._busy
        self._btn_flee.disabled = self._busy
        self._round_lbl.value = f"Tur {combat.get('round', 1)}"
        self._boss_lbl.value = "☠ FİNAL SAVAŞI" if combat.get("is_boss") else ""
        alive = [e for e in combat.get("enemies", []) if e.get("alive", True)]
        if self._target not in [e["id"] for e in alive]:
            self._target = alive[0]["id"] if alive else None

        self._enemy_col.controls.clear()
        if not alive:                                        # insan GM'li oyunda savaş sisi
            self._enemy_col.controls.append(muted_text("Görünürde düşman yok; çevreye bak.", 11))
        for enemy in alive:
            hp = foe_hp(enemy)
            cur, mx = hp.get("current", 0), max(1, hp.get("max", 1))
            selected = enemy["id"] == self._target
            self._enemy_col.controls.append(ft.Container(
                content=ft.Column([
                    ft.Row([
                        ft.Text(enemy.get("icon", "👹"), size=13),
                        ft.Text(enemy.get("name", "?"), size=12, color=RED_LIGHT, expand=True,
                                weight=ft.FontWeight.BOLD if selected else None),
                        ft.Text("" if "wound" in enemy else f"ZS {enemy.get('ac', 12)}", size=10, color=TEXT_MUTED, font_family="Consolas"),
                    ], spacing=4, tight=True),
                    ft.Container(
                        content=ft.Container(bgcolor=hp_color(cur, mx), border_radius=3,
                                             width=190 * cur / mx, height=5),
                        bgcolor=SURFACE3, border_radius=3, width=190, height=5, alignment=ft.Alignment(-1, 0),
                    ),
                    ft.Text((enemy.get("wound") or f"Can {cur}/{mx}") + (f"  · {', '.join(COND_TR.get(k, k) for k in (enemy.get('conds') or {}))}"
                                                  if enemy.get("conds") else ""),
                            size=10, color=TEXT_MUTED, font_family="Consolas", no_wrap=False),
                ], spacing=2, tight=True),
                border=ft.Border.all(1, GOLD if selected else BORDER),
                border_radius=6, padding=ft.Padding.all(6), bgcolor=SURFACE2 if selected else None,
                on_click=lambda e, eid=enemy["id"]: self._select(eid, combat, character, skills, sheet),
                tooltip="Hedef olarak seç",
            ))

        sheet = sheet or {}
        mana = character.get("mana", {}).get("current", 0)
        mx_lvl = int(sheet.get("max_spell_level") or 0)
        has_smite = any(f.get("id") == "divine_smite" for f in sheet.get("features") or [])
        self._smite.visible = has_smite
        if has_smite:
            costs = {1: 2, 2: 3, 3: 5, 4: 6, 5: 7}
            keep = self._smite.value
            self._smite.options = [ft.DropdownOption(key="0", text="Kapalı")] + [
                ft.DropdownOption(key=str(L), text=f"{L}. sv ({costs[L]} mana)") for L in range(1, mx_lvl + 1)
                if costs[L] <= max(mana, 0) or str(L) == keep]
            if keep not in [o.key for o in self._smite.options]:
                self._smite.value = "0"
        upcastable = [s for s in skills if s.get("upcast")]
        self._upcast.visible = bool(upcastable)
        if upcastable:
            keep = self._upcast.value
            self._upcast.options = [ft.DropdownOption(key="0", text="Temel")] + [
                ft.DropdownOption(key=str(L), text=f"{L}. seviye") for L in range(2, mx_lvl + 1)]
            if keep not in [o.key for o in self._upcast.options]:
                self._upcast.value = "0"
        conc = (combat.get("conc") or {}).get("spell")
        self._conc_lbl.visible = bool(conc)
        self._conc_lbl.value = f"◎ Konsantrasyon: {next((s['name'] for s in skills if s['id'] == conc), conc)}" \
            if conc else ""
        self._skill_row.controls.clear()
        groups: dict = {}
        for s in skills:
            groups.setdefault(s.get("group") or "Yetenekler", []).append(s)
        for g, items in groups.items():
            row = ft.Row(spacing=6, run_spacing=6, wrap=True)
            for s in items:
                ok = s.get("usable", mana >= s.get("cost", 0))
                cost = f" ({s['cost']})" if s.get("cost") else ""
                res = f" [{s['resource']}]" if s.get("resource") else ""
                tags = (["bonus aksiyon" if self.grid else "bonus aksiyon + saldırı"] if s.get("bonus") else []) + \
                    ([_reach_text(s)] if self.grid and _reach_text(s) else []) + \
                    (["konsantrasyon"] if s.get("concentration") else [])
                tip = s.get("description", "") + (f"\n({', '.join(tags)})" if tags else "") + \
                    (f"\nMana: {s['cost']}" if s.get("cost") else "") + (f"\n⚠ {s['reason']}" if not ok else "")
                b = _btn(f"{'🔮' if s['type'] == 'spell' else '✦'} {s['name']}{cost}{res}",
                         lambda e, sid=s["id"], nm=s["name"], up=bool(s.get("upcast")), lv=s.get("level") or 0:
                         self._send({"combat_action": "skill", "skill_id": sid, "action": f"{nm} kullanıyorum",
                                     "upcast": up, "spell_level": lv}),
                         color=PURPLE_LIGHT if s["type"] == "spell" else GOLD_LIGHT,
                         border=PURPLE_LIGHT if s["type"] == "spell" else GOLD, bg=SURFACE2,
                         tooltip=tip, disabled=not ok or self._busy)
                b.data = None if ok else "nomana"
                row.controls.append(b)
            self._skill_row.controls.append(ft.Text(_tr_upper(g), size=8, color=TEXT_MUTED))
            self._skill_row.controls.append(row)
        if not skills:
            self._skill_row.controls.append(ft.Text("Kullanılabilir yetenek yok", size=11, color=TEXT_MUTED))

        self._item_row.controls.clear()
        usable = [i for i in character.get("inventory", []) if i.get("type") == "consumable" and i.get("count", 1) > 0]
        for idx, it in enumerate(usable):
            self._item_row.controls.append(_btn(
                f"🧪 {it['name']} x{it.get('count', 1)}",
                lambda e, i=idx, nm=it["name"], h=bool(it.get("heal") or it.get("heal_dice")):
                self._send({"combat_action": "item", "item_index": i,
                                                            "action": f"{nm} kullanıyorum", "heals": h}),
                color=GREEN_LIGHT, border=GREEN_LIGHT, bg=SURFACE2, tooltip=f"+{it.get('heal', 0)} can",
                disabled=self._busy))
        for inv_idx, it in enumerate(character.get("inventory", [])):
            if it.get("type") != "scroll":
                continue
            self._item_row.controls.append(_btn(
                f"📜 {it['name']}", lambda e, i=inv_idx, nm=it["name"]: self._send(
                    {"combat_action": "scroll", "scroll_index": i, "action": f"{nm} okuyorum"}),
                color=PURPLE_LIGHT, border=PURPLE_LIGHT, bg=SURFACE2,
                tooltip=(it.get("description") or "") + "\nParşömen okunur ve yok olur (mana harcanmaz).",
                disabled=self._busy))
        if not self._item_row.controls:
            self._item_row.controls.append(ft.Text("İksir yok", size=11, color=TEXT_MUTED))

        self._init_col.controls.clear()
        for entry in combat.get("initiative_order", []):
            is_player = entry.get("type") == "player"
            self._init_col.controls.append(ft.Row([
                ft.Text("👤" if is_player else "👹", size=11),
                ft.Text(entry.get("name", "?"), size=11, color=GOLD_LIGHT if is_player else TEXT_MUTED, expand=True),
                ft.Text(str(entry.get("initiative", 0)), size=11, color=TEXT_MUTED, font_family="Consolas"),
            ], spacing=6, tight=True))
        try:
            self.update()
        except Exception:
            pass
