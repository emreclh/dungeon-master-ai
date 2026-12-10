"""Savaş haritası: zemin, tokenlar, gidilebilen kareler, hedef/menzil/alan önizlemesi, tur düğmeleri.

Bütün kurallar sunucudadır; bileşen yalnızca `state["battle"]` görünümünü (engine/grid_combat.view) çizer ve niyet
gönderir. Alan önizlemesi sunucuyla aynı geometriyi kullanır (engine/grid: saf, bağımlılıksız).

Fare: kareye tıkla = yürü · düşmana tıkla = hedef seç, yeniden tıkla = saldır · fırsat saldırısı getiren kare iki tık ister.
Klavye (metin kutusunda değilken): oklar = bir kare yürü, A = saldır, H = sonraki hedef, K = Koş, G = Geri Çekil,
S = Savun, T = turu bitir, Esc = nişanı bırak.
"""
from typing import Callable, Optional

import flet as ft
import flet.canvas as cv

from engine import grid
from flet_app.components.grid_canvas import alpha, cell_at, fill, foe_hp, label, stroke, terrain, token
from flet_app.theme import (
    SURFACE, SURFACE2, SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, RED, RED_LIGHT, GREEN_LIGHT, AMBER_LIGHT,
    PURPLE_LIGHT,
)

MIN_CELL, MAX_CELL = 8, 54
CHROME = 190                              # harita dışındaki satırların yaklaşık yüksekliği (yalnız panel boyu önerisi)
MOVE_COLOR, RISK_COLOR, AREA_COLOR = "#304ade80", "#40fbbf24", "#66a78bfa"
CLASS_ICON = {"Warrior": "⚔", "Wizard": "🔮", "Rogue": "🗡", "Cleric": "✚", "Ranger": "🏹", "Paladin": "🛡"}
KEYS = {"Arrow Up": (0, -1), "Arrow Down": (0, 1), "Arrow Left": (-1, 0), "Arrow Right": (1, 0)}


def cover_tr(v: int) -> str:
    return {2: "yarım siper (+2 ZS)", 5: "üç çeyrek siper (+5 ZS)"}.get(v, "")


class BattleMap(ft.Container):
    """on_step(payload): turu bitirmeyen adım · on_end(payload): turu bitiren hamle · on_attack(): seçili hedefe saldır
    (Çarpı vb. seçimler savaş panelinde) · on_target(enemy_id): hedef değişti · on_ally(karakter_id): arkadaşa tıklandı."""

    def __init__(self, on_step: Callable, on_end: Callable, on_attack: Callable, on_target: Callable,
                 on_ally: Optional[Callable] = None):
        self._on_ally = on_ally
        self._party: dict = {}                    # {karakter_id: {"name", "class", "hp"}}
        self._init: dict = {}                     # sıra kimde, kim düştü/kaçtı (engine/initiative.view)
        self.heal_target: Optional[int] = None
        self._on_step, self._on_end, self._on_attack, self._on_target = on_step, on_end, on_attack, on_target
        self._b: Optional[dict] = None
        self._combat: dict = {}
        self._char: dict = {}
        self._target: Optional[str] = None
        self._busy = False
        self._aim: Optional[dict] = None          # {"payload", "name", "range", "area", "teleport"}
        self._risky: Optional[tuple] = None       # ikinci tık bekleyen kare
        self._hover: Optional[tuple] = None
        self._s = 24.0
        self._room: Optional[tuple] = None        # haritaya kalan ölçülmüş alan
        self._drawn: tuple = ()                   # zemin yalnızca harita/boyut değişince yeniden çizilir
        self._ground = cv.Canvas([])
        self._marks = cv.Canvas([])
        self._tokens = cv.Canvas([])
        self._over = cv.Canvas([])
        self._stack = ft.Stack([self._ground, self._marks, self._tokens, self._over])
        self._gd = ft.GestureDetector(content=self._stack, on_tap_down=self._tap, on_hover=self._move_mouse,
                                      on_exit=self._leave, hover_interval=40)
        # Haritaya kalan yer ölçülür: düğmeler her pencere boyunda görünür kalır, harita kalan alana sığar
        self._space = ft.Container(content=self._gd, expand=True, alignment=ft.Alignment(0, 0),
                                   clip_behavior=ft.ClipBehavior.HARD_EDGE, size_change_interval=0,
                                   on_size_change=lambda e: self.fit(e.width, e.height))
        self._compact = False
        self._strip = ft.Row(spacing=4, run_spacing=4, wrap=True)
        self._res = ft.Text("", size=12, color=GOLD_LIGHT)
        self._info = ft.Text("", size=12, color=TEXT_MUTED, no_wrap=False, max_lines=2)
        self._btns = {k: ft.Button(t, on_click=lambda e, k=k: self.command(k), tooltip=tip, style=self._style(c))
                      for k, t, tip, c in (
                          ("dash", "🏃 Koş", "Eylem: hareketin bir kat artar (K)", GOLD_LIGHT),
                          ("disengage", "↩ Geri Çekil", "Eylem: bu tur fırsat saldırısı almazsın (G)", GOLD_LIGHT),
                          ("dodge", "🛡 Savun", "Eylem: sonraki turuna kadar düşmanlar dezavantajla saldırır (S)", GOLD_LIGHT),
                          ("cancel", "✕ Nişanı bırak", "Esc", PURPLE_LIGHT),
                          ("end_turn", "⏭ Turu bitir", "Düşmanlar oynar, DM anlatır (T)", GREEN_LIGHT))}
        self.auto_end = ft.Checkbox(label="Eylemden sonra turu bitir", value=False,
                                    label_style=ft.TextStyle(size=11, color=TEXT_MUTED),
                                    tooltip="Açıkken saldırı, büyü ya da iksirden sonra tur kendiliğinden biter")
        super().__init__(
            content=ft.Column([
                self._strip, self._space,
                ft.Row([self._res, self.auto_end], spacing=12, run_spacing=0, wrap=True),
                ft.Row(list(self._btns.values()), spacing=6, run_spacing=6, wrap=True),
                self._info,
            ], spacing=6, horizontal_alignment=ft.CrossAxisAlignment.CENTER),
            bgcolor=SURFACE, border=ft.Border.all(1, alpha(RED, "88")), border_radius=10, padding=ft.Padding.all(8),
            visible=False,
        )

    @staticmethod
    def _style(color: str) -> ft.ButtonStyle:
        return ft.ButtonStyle(color=color, bgcolor=SURFACE2, side=ft.BorderSide(1, alpha(color, "88")),
                              shape=ft.RoundedRectangleBorder(radius=8),
                              padding=ft.Padding.symmetric(horizontal=10, vertical=6))

    @property
    def active(self) -> bool:
        return self._b is not None

    # ── Veri ─────────────────────────────────────────────────────────────
    def refresh(self, battle: Optional[dict], combat: dict, character: dict, target: Optional[str],
                party: Optional[list] = None, initiative: Optional[dict] = None):
        self._b = battle
        self._party, self._init = {m["id"]: m for m in party or []}, initiative or {}
        self.visible = battle is not None
        self._combat, self._char, self._target = combat or {}, character or {}, target
        self._risky = None
        if not battle:
            self._aim = None
        elif self._room:                          # yeni savaşın haritası başka boyutta olabilir
            self.fit(*self._room)
        self._draw()

    def set_target(self, enemy_id: Optional[str]):
        self._target = enemy_id
        self._draw()

    def set_compact(self, on: bool):
        """Dar pencere: karakter paneli gizli, can ve mana burada yazar."""
        if on != self._compact:
            self._compact = on
            self._draw()

    def set_busy(self, busy: bool):
        self._busy = busy
        self._draw()

    def fit(self, width: float, height: float):
        """Kare boyunu ayrılan alana göre seçer."""
        self._room = (width, height)
        if not self._b:
            return
        rows = self._b["rows"]
        s = float(int(max(MIN_CELL, min(MAX_CELL, width / len(rows[0]), height / len(rows)))))
        if s != self._s:
            self._s = s
            self._draw()

    def panel_size(self, width: float, height: float) -> tuple:
        """Verilen alanda boş kenar bırakmayan panel boyu (genişlik, yükseklik)."""
        rows = self._b["rows"]
        s = max(MIN_CELL, min(MAX_CELL, (width - 18) / len(rows[0]), (height - CHROME) / len(rows)))
        return min(width, max(340, len(rows[0]) * s + 18)), min(height, len(rows) * s + CHROME)

    def _enemies(self) -> list:
        return [e for e in self._combat.get("enemies", []) if e.get("alive", True)]

    def _enemy_at(self, c) -> Optional[dict]:
        return next((e for e in self._enemies() if tuple(self._b["units"][e["id"]]) == c), None)

    def _ally_at(self, c) -> Optional[dict]:
        return next((pc for pc in self._combat.get("party_combatants") or [] if pc["id"] != self._b["me"]
                     and tuple(self._b["units"].get(pc["id"], ())) == c), None)

    def _reach(self) -> dict:
        return {(x, y): (cost, risk) for x, y, cost, risk in self._b["reachable"]}

    # ── Nişan (alan büyüsü / ışınlanma) ──────────────────────────────────
    def aim(self, payload: dict, skill: dict):
        self._aim = {"payload": payload, "name": skill["name"], "range": skill.get("range") or 0,
                     "area": skill.get("area"), "teleport": skill.get("teleport")}
        self._draw()

    def _area(self, c) -> set:
        me = tuple(self._b["units"][self._b["me"]])
        if self._aim["teleport"]:
            return {c}
        return grid.area_cells(self._b["rows"], self._aim["area"], me, c)

    def _in_range(self, c) -> bool:
        rows, me = self._b["rows"], tuple(self._b["units"][self._b["me"]])
        rng = self._aim["teleport"] or self._aim["range"]
        return not rng or (grid.distance(me, c) <= rng and grid.sees(rows, me, c))

    # ── Girdi ────────────────────────────────────────────────────────────
    def _tap(self, e):
        c = cell_at(e.local_position, self._s, self._b["rows"]) if self._b else None
        if c:
            self.click(c)

    def click(self, c: tuple):
        """Kareye tıklama (test edilebilir)."""
        ally = self._ally_at(c) if self._b and not self._aim else None
        if ally and self._on_ally:                # şifa hedefi; sıra beklenmez
            self._on_ally(ally["character_id"])
            return
        if self._busy or not self._b:
            return
        if self._aim:
            payload = {**self._aim["payload"], "aim": list(c)}
            self._aim = None
            self._on_step(payload)
            return
        foe = self._enemy_at(c)
        if foe:
            if foe["id"] == self._target:
                self._on_attack()
            else:
                self._target = foe["id"]
                self._on_target(foe["id"])
                self._draw()
            return
        spot = self._reach().get(c)
        if not spot:
            self._say("O kareye bu tur gidemezsin." if self._b["turn"]["left"] else "Hareketin bitti.", AMBER_LIGHT)
            return
        if spot[1] and self._risky != c:
            self._risky = c
            self._draw()
            self._say("⚠ Oraya gidersen fırsat saldırısı alırsın. Yine de gitmek için tekrar tıkla "
                      "(Geri Çekil bunu önler).", AMBER_LIGHT)
            return
        self._on_step({"combat_action": "move", "move_to": list(c)})

    def command(self, kind: str):
        if self._busy or not self._b:
            return
        if kind == "cancel":
            self._aim = None
            self._draw()
        elif kind == "end_turn":
            self._aim = None
            self._on_end({"combat_action": "end_turn"})
        elif kind == "attack":
            self._on_attack()
        elif not self._btns[kind].disabled:
            self._on_step({"combat_action": kind})

    def press_key(self, name: str) -> bool:
        """Klavye kısayolu; işlendiyse True."""
        if not self._b or self._busy:
            return False
        if name in KEYS:
            x, y = self._b["units"][self._b["me"]]
            c = (x + KEYS[name][0], y + KEYS[name][1])
            if not self._enemy_at(c) and not self._aim:
                self.click(c)
            return True
        if name.upper() == "H" and self._enemies():
            ids = [e["id"] for e in self._enemies()]
            nxt = ids[(ids.index(self._target) + 1) % len(ids)] if self._target in ids else ids[0]
            self._target = nxt
            self._on_target(nxt)
            self._draw()
            return True
        cmd = {"A": "attack", "K": "dash", "G": "disengage", "S": "dodge", "T": "end_turn", "ESCAPE": "cancel"}.get(name.upper())
        if cmd:
            self.command(cmd)
        return bool(cmd)

    def _move_mouse(self, e):
        c = cell_at(e.local_position, self._s, self._b["rows"]) if self._b else None
        if c != self._hover:
            self._hover = c
            self._draw_over()

    def _leave(self, e):
        self._hover = None
        self._draw_over()

    # ── Çizim ────────────────────────────────────────────────────────────
    def _say(self, text: str, color: str = TEXT_MUTED):
        self._info.value, self._info.color = text, color
        self._upd(self._info)

    @staticmethod
    def _upd(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _draw(self):
        if not self._b:
            self._upd(self)
            return
        b, s = self._b, self._s
        rows = b["rows"]
        w, h = len(rows[0]) * s, len(rows) * s
        if self._drawn != (tuple(rows), s):
            self._drawn = (tuple(rows), s)
            self._ground.shapes = terrain(rows, s)
            for c in (self._ground, self._marks, self._tokens, self._over, self._stack, self._gd):
                c.width, c.height = w, h
        self._marks.shapes = self._mark_shapes()
        self._tokens.shapes = self._token_shapes()
        t = b["turn"]
        hp, mana = self._char.get("hp") or {}, self._char.get("mana") or {}
        own = f"❤ {hp.get('current', 0)}/{hp.get('max', 0)}   " if self._compact else ""
        if own and mana.get("max"):
            own += f"✦ {mana['current']}/{mana['max']}   "
        self._res.value = own + f"👣 {t['left']}/{max(t['speed'], t['left'])} kare   " + \
            ("⚔ eylem kullanıldı" if t["acted"] else "⚔ eylem hazır") + \
            ("   ✦ bonus kullanıldı" if t["bonus"] else "") + \
            ("   ↩ geri çekiliyor" if t["disengaged"] else "") + ("   🛡 savunmada" if t["dodge"] else "")
        quick = b["quick"] and not t["bonus"]                 # Hırsız: Kurnaz Eylem
        for k in ("dash", "disengage", "dodge"):
            self._btns[k].disabled = self._busy or b["stunned"] or (t["acted"] and not (quick and k != "dodge"))
        self._btns["end_turn"].disabled = self._busy
        for btn in self._btns.values():
            btn.opacity = 0.4 if btn.disabled else 1
        self._btns["cancel"].visible = self._aim is not None
        for k in ("dash", "disengage", "dodge"):              # nişan alırken yer aç: düğmeler ikinci satıra taşmasın
            self._btns[k].visible = self._aim is None
        self._strip.controls = self._order()
        self._draw_over(False)
        self._upd(self)

    def _mark_shapes(self) -> list:
        b, s = self._b, self._s
        out = []
        if self._aim:
            for y, r in enumerate(b["rows"]):
                for x, t in enumerate(r):
                    if t != "#" and (self._aim["range"] or self._aim["teleport"]) and self._in_range((x, y)):
                        out.append(cv.Rect(x * s, y * s, s, s, paint=fill("#1ca78bfa")))
        elif not self._busy:
            for (x, y), (_, risk) in self._reach().items():
                out.append(cv.Rect(x * s + 1.5, y * s + 1.5, s - 3, s - 3, border_radius=4,
                                   paint=fill(RISK_COLOR if risk else MOVE_COLOR)))
        for key, color in (("spike_growth", "#3384cc16"),):     # yerde kalan büyü alanı
            zone = (self._combat.get("buffs") or {}).get(key)
            for x, y in (zone.get("cells") or []) if isinstance(zone, dict) else []:
                out.append(cv.Rect(x * s, y * s, s, s, paint=fill(color)))
        if self._risky:
            x, y = self._risky
            out.append(cv.Rect(x * s + 2, y * s + 2, s - 4, s - 4, paint=stroke(AMBER_LIGHT, 2.5)))
        return out

    def _token_shapes(self) -> list:
        b, s = self._b, self._s
        out = []
        for pc in self._combat.get("party_combatants") or [{"id": b["me"]}]:
            if pc["id"] not in b["units"]:
                continue                                      # savaştan kaçtı
            mine = pc["id"] == b["me"]
            who = self._char if mine else self._party.get(pc.get("character_id"), {})
            c = b["units"][pc["id"]]
            if not mine and pc.get("character_id") == self.heal_target:
                out.append(cv.Rect(c[0] * s + 1.5, c[1] * s + 1.5, s - 3, s - 3, border_radius=4, paint=stroke(GREEN_LIGHT, 2.5)))
            if self._init.get("current") == pc["id"]:
                out.append(cv.Circle((c[0] + 0.5) * s, (c[1] + 0.47) * s, s * 0.47, paint=fill("#55c9a84c")))
            out += token(s, c, "💀" if pc.get("down") else CLASS_ICON.get(who.get("class"), "🙂"),
                         GOLD_LIGHT if mine else GREEN_LIGHT, "#2a2108", who.get("hp") or {})
        foes = self._enemies()
        for i, e in enumerate(foes):
            c = b["units"][e["id"]]
            big = bool(e.get("is_boss") or e.get("is_miniboss"))
            num = e["name"].rsplit("#", 1)[1] if "#" in e["name"] else ""
            if e["id"] == self._target:
                out.append(cv.Rect(c[0] * s + 1.5, c[1] * s + 1.5, s - 3, s - 3, border_radius=4, paint=stroke(GOLD, 2.5)))
            out += token(s, c, e.get("icon", "👹"), AMBER_LIGHT if big else RED_LIGHT, "#2a0a0a", foe_hp(e), big, num)
            if e.get("conds"):
                out.append(label((c[0] + 0.16) * s, (c[1] + 0.16) * s, "✱", s * 0.34, PURPLE_LIGHT, True))
        return out

    def _order(self) -> list:
        """İnisiyatif şeridi (tek kişide oyuncu önce oynar; grupta gerçek inisiyatif sırası)."""
        alive = {e["id"]: e for e in self._enemies()}
        order = self._combat.get("initiative_order", [])
        out = [ft.Text(f"Tur {self._combat.get('round', 1)}", size=11, color=TEXT_MUTED)]
        gone = {m["uid"] for m in (self._init.get("members") or {}).values() if m["fled"]}
        players = [x for x in order if x.get("type") == "player" and x["id"] not in gone]
        shown = [x for x in order if x in players or x["id"] in alive] if self._init else \
            players + [x for x in order if x["id"] in alive]
        for o in shown:
            me = o.get("type") == "player"
            turn = o["id"] == self._init.get("current")
            e = alive.get(o["id"])
            out.append(ft.Container(
                content=ft.Text(("▶ " if turn else "") + ("👤 " if me else f"{e.get('icon', '👹')} ") + o["name"], size=11,
                                color=GOLD_LIGHT if me else TEXT, weight=ft.FontWeight.BOLD if me else None),
                bgcolor="#3a2c14" if turn else SURFACE3, border=ft.Border.all(1, GREEN_LIGHT if turn else GOLD if me or o["id"] == self._target else BORDER),
                border_radius=10, padding=ft.Padding.symmetric(horizontal=7, vertical=2),
                tooltip=f"İnisiyatif {o['initiative']}" if "initiative" in o else None))
        return out

    def _draw_over(self, update: bool = True):
        """Farenin altındaki kare: alan önizlemesi, bilgi satırı."""
        if not self._b:
            return
        s, c = self._s, self._hover
        shapes: list = []
        text, color = self._hint()
        if c and self._aim:
            ok = self._in_range(c)
            cells = self._area(c)
            shapes = [cv.Rect(x * s, y * s, s, s, paint=fill(AREA_COLOR if ok else "#44f87171")) for x, y in cells]
            hit = [e["name"] for e in self._enemies() if tuple(self._b["units"][e["id"]]) in cells]
            me_in = tuple(self._b["units"][self._b["me"]]) in cells and not self._aim["teleport"]
            text = f"{self._aim['name']}: " + ("menzil dışı; önce yürüyerek yaklaşmayı dener" if not ok else
                                              "buraya ışınlan" if self._aim["teleport"] else
                                              (", ".join(hit) or "alanda düşman yok") + (" · ⚠ sen de içindesin" if me_in else ""))
            color = PURPLE_LIGHT if ok else AMBER_LIGHT
        elif c:
            shapes = [cv.Rect(c[0] * s + 1, c[1] * s + 1, s - 2, s - 2, paint=stroke("#88ffffff", 1.5))]
            foe, ally = self._enemy_at(c), self._ally_at(c)
            if foe:
                text, color = self._foe_info(foe), TEXT
            elif ally:
                hp = (self._party.get(ally.get("character_id")) or {}).get("hp") or {}
                text, color = f"{ally['name']} · can {hp.get('current', '?')}/{hp.get('max', '?')} · tıkla: şifa hedefi", GREEN_LIGHT
            elif c in self._reach():
                cost, risk = self._reach()[c]
                text = f"Buraya yürü: {cost} kare" + (" · ⚠ fırsat saldırısı alırsın" if risk else "")
                color = AMBER_LIGHT if risk else GREEN_LIGHT
        self._over.shapes = shapes
        if not self._risky:
            self._info.value, self._info.color = text, color
        if update:
            self._upd(self._over, self._info)

    def _hint(self) -> tuple:
        if self._init and self._init.get("current") != self._b["me"]:
            if self._init.get("character_id") is None:
                name = self._init.get("name")
                return f"Sıra {'düşmanda' if name == 'Düşman' else name + ' adlı düşmanda'}; GM oynatıyor.", TEXT_MUTED
            return f"Sıra {self._init.get('name')} adlı oyuncuda. Sıranı beklerken hedefini seçebilirsin.", TEXT_MUTED
        if self._b["stunned"]:
            return "💫 Sersemlemişsin: bu tur bir şey yapamazsın. Turu bitir.", AMBER_LIGHT
        if self._aim:
            return f"{self._aim['name']}: haritada hedef kareyi seç.", PURPLE_LIGHT
        t = self._b["turn"]
        if t["acted"]:
            return "Eylemini kullandın. " + ("Kalan hareketinle yer değiştirebilir ya da turu bitirebilirsin."
                                            if t["left"] else "Turu bitir."), TEXT_MUTED
        return "Yeşil karelere yürü; düşmana tıkla: hedef seç, yeniden tıkla: saldır.", TEXT_MUTED

    def _foe_info(self, e: dict) -> str:
        i = self._b["targets"].get(e["id"], {})
        how = {"now": "menzilde", "move": "yürüyüp saldırırsın",
               "run": "bu tur yetişemezsin (saldırırsan ona doğru koşarsın)"}.get(i.get("attack"), "")
        parts = [f"{e['name']} · " + (e["wound"] if "wound" in e else
                                      f"can {e['hp']['current']}/{e['hp']['max']} · ZS {e.get('ac', '?')}"),
                 f"{i.get('distance', '?')} kare"]
        if not i.get("los", True):
            parts.append("görünmüyor")
        elif i.get("cover") and i.get("distance", 0) > 1:
            parts.append(cover_tr(i["cover"]))
        return " · ".join(parts + [how] + (["okçu"] if (e.get("ranged") or {}).get("style") == "archer" else []))
