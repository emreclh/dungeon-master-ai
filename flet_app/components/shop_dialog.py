"""Dükkân diyaloğu: konuma/seviyeye göre küçük stok + satılabilir envanter.
Eşyalar nadirlik rengiyle, istatistik satırı ve "ZS 14 → 15" karşılaştırmasıyla gösterilir.

Güvenli konumlarda konum panelindeki "🛒 Dükkân" düğmesiyle açılır. Her alış/satış sonrası
`on_state(state)` ile oyun ekranı yenilenir ve diyalog kendi listesini yeniden yükler.
"""
import flet as ft

from flet_app.components.dialog_utils import open_dialog
from flet_app.services.api_client import get_client, APIError
RARITY_UI = {"uncommon": "#4ade80", "rare": "#60a5fa", "very_rare": "#c084fc"}
from flet_app.theme import (  # noqa: E402
    SURFACE3, BORDER, GOLD, GOLD_LIGHT, TEXT, TEXT_MUTED, GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT,
)

TYPE_ICON = {"consumable": "🧪", "weapon": "⚔", "armor": "🛡", "shield": "🔰", "accessory": "💍"}


def _detail(it: dict) -> str:
    if it.get("summary"):                       # sunucu istatistik satırını hazır verir
        return it["summary"]
    if it["type"] == "weapon":
        return f"Hasar {it.get('damage', '?')}"
    if it["type"] == "armor":
        return f"Temel ZS {it.get('base_ac', '?')} ({it.get('armor_type', '')})"
    if it["type"] == "consumable":
        return f"+{it.get('heal', 0)} can"
    return ""


def open_shop_dialog(page: ft.Page, on_state=None, on_message=None, client=None) -> None:
    client = client or get_client()             # odada oda istemcisi
    S = {"busy": False}
    gold_lbl = ft.Text("", size=13, color=GOLD_LIGHT)
    info_lbl = ft.Text("", size=12, color=TEXT_MUTED)
    buy_col = ft.Column(spacing=6, tight=True)
    sell_col = ft.Column(spacing=6, tight=True)
    msg_lbl = ft.Text("", size=12, color=TEXT_MUTED)

    def _safe_update(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _row(left: str, sub: str, btn_text: str, on_click, disabled: bool, color: str = TEXT,
             compare: str = "", tooltip: str = None) -> ft.Container:
        texts = [ft.Text(left, size=13, color=color or TEXT, tooltip=tooltip), ft.Text(sub, size=11, color=TEXT_MUTED)]
        if compare:
            texts.append(ft.Text(compare, size=11, color=GREEN_LIGHT))
        return ft.Container(
            content=ft.Row([
                ft.Column(texts, spacing=1, tight=True, expand=True),
                ft.TextButton(btn_text, on_click=on_click, disabled=disabled,
                              style=ft.ButtonStyle(color=GREEN_LIGHT if not disabled else TEXT_MUTED)),
            ], spacing=8),
            bgcolor=SURFACE3, border=ft.Border.all(1, BORDER), border_radius=8,
            padding=ft.Padding.symmetric(horizontal=10, vertical=6),
        )

    def _render(shop: dict):
        gold = shop.get("gold", 0)
        gold_lbl.value = f"🪙 {gold} altın"
        if shop.get("discount"):
            info_lbl.value = f"🤝 {shop.get('friend')} senin dostun: tüm alışlarda %{int(shop['discount_rate'] * 100)} indirim."
        else:
            info_lbl.value = "Fiyatlar sabit. Bir NPC ile dost olursan burada indirim alırsın."
        buy_col.controls = []
        for it in shop.get("items", []):
            price = it["price"]
            old = f"  (normalde {it['base_price']})" if price != it["base_price"] else ""
            rar = f"{it['rarity_tr']} · " if it.get("rarity_tr") and it.get("rarity") != "common" else ""
            buy_col.controls.append(_row(
                f"{TYPE_ICON.get(it['type'], '•')} {it['name']}",
                f"{rar}{_detail(it)} · {price} altın{old}",
                "Satın al", lambda e, iid=it["id"]: page.run_task(_buy, iid),
                disabled=not shop.get("open") or gold < price, color=it.get("color"),
                compare=("Kuşanırsan: " + ", ".join(it["compare"])) if it.get("compare") else "",
                tooltip=it.get("description")))
        sell_col.controls = []
        for it in shop.get("sell", []):
            cnt = f" x{it['count']}" if it.get("count", 1) > 1 else ""
            sell_col.controls.append(_row(
                f"{it['name']}{cnt}", f"{it['price']} altına satılır" + (f" · {it['summary']}" if it.get("summary") else ""),
                "Sat", lambda e, i=it["index"]: page.run_task(_sell, i), disabled=not shop.get("open"),
                color=RARITY_UI.get(it.get("rarity"), TEXT)))
        if not sell_col.controls:
            sell_col.controls.append(ft.Text("Satılabilecek eşyan yok (başlangıç ve görev eşyaları satılmaz).",
                                             size=11, color=TEXT_MUTED))
        if not shop.get("open"):
            msg_lbl.value, msg_lbl.color = shop.get("reason", "Dükkân kapalı"), AMBER_LIGHT
        _safe_update(gold_lbl, info_lbl, buy_col, sell_col, msg_lbl)

    async def _load():
        try:
            _render(await client.get_shop())
        except Exception as e:
            msg_lbl.value, msg_lbl.color = f"Dükkân yüklenemedi: {e}", RED_LIGHT
            _safe_update(msg_lbl)

    async def _do(coro_fn, ok_text):
        if S["busy"]:
            return
        S["busy"] = True
        try:
            res = await coro_fn()
            msg_lbl.value, msg_lbl.color = ok_text(res), GREEN_LIGHT
            if on_state and res.get("state"):
                on_state(res["state"])
            if on_message:
                on_message(ok_text(res))
            await _load()
        except APIError as e:
            msg_lbl.value, msg_lbl.color = str(e), AMBER_LIGHT
        except Exception as e:
            msg_lbl.value, msg_lbl.color = f"Bağlantı hatası: {e}", RED_LIGHT
        S["busy"] = False
        _safe_update(msg_lbl)

    async def _buy(item_id: str):
        await _do(lambda: client.buy(item_id),
                  lambda r: f"{r.get('item')} alındı (-{r.get('spent', 0)} altın)" +
                            (". Envanterden 'Kuşan' ile giyebilirsin." if not item_id == "potion" else ""))

    async def _sell(index: int):
        await _do(lambda: client.sell(index), lambda r: f"{r.get('item')} satıldı (+{r.get('earned', 0)} altın)")

    open_dialog(page, "🛒 Dükkân", [
        ft.Row([gold_lbl], spacing=8), info_lbl,
        ft.Text("SATIN AL", size=10, color=GOLD), buy_col,
        ft.Divider(height=1, color=BORDER),
        ft.Text("SAT", size=10, color=GOLD), sell_col,
        msg_lbl,
    ], [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())], modal=False, title_size=20)
    page.run_task(_load)
