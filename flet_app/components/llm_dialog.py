"""LLM modu seçici + Claude API anahtarı diyaloğu.

Oyun ekranındaki LLM rozetinden ve açılış ekranındaki LLM rozetinden açılır.
Mod seçimi anında `POST /llm/mode` ile kaydedilir (tur sürerken değişirse sonraki tura uygulanır).
Anahtar şifre kutusuna girilir, arka uç doğrulayıp config/secrets.json'a yazar; arayüz anahtarı
sadece maskeli gösterir ve hiçbir yere yazdırmaz.
"""
import flet as ft

from flet_app.components.dialog_utils import open_dialog

from flet_app.services.api_client import get_client, APIError
from flet_app.theme import (
    SURFACE3, BORDER, GOLD, GOLD_LIGHT, GOLD_DIM, TEXT, TEXT_MUTED,
    GREEN_LIGHT, RED_LIGHT, AMBER_LIGHT, mk_gold_button,
)

PROVIDER_BADGE = {
    "claude":   ("☁ Claude", GREEN_LIGHT),
    "ollama":   ("🖥 Gemma3", GREEN_LIGHT),
    "template": ("📓 Şablon DM", TEXT_MUTED),
}

KEY_HELP = (
    "Claude API anahtarı nasıl alınır:\n"
    "1) platform.claude.com (Claude Console) adresinde hesap aç.\n"
    "2) Billing bölümünden ödeme yöntemi ekle / kredi yükle.\n"
    "3) API Keys → Create Key ile anahtar oluştur ve buraya yapıştır.\n"
    "4) Limits bölümünden aylık harcama limiti koy (önerilir).\n"
    "Not: Claude (claude.ai) aboneliği API'yi kapsamaz; API kullanımı ayrıca ücretlendirilir."
)


def provider_badge_text(provider) -> tuple[str, str]:
    return PROVIDER_BADGE.get(provider or "template", PROVIDER_BADGE["template"])


def option_status(mode: str, st: dict) -> tuple[bool, str]:
    """(hazır mı, kısa durum metni) — her mod seçeneğinin yanında gösterilir."""
    cloud, local = st.get("cloud", {}), st.get("local", {})
    if st.get("disabled"):
        return mode == "template", "✗ LLM devre dışı (DND_LLM_DISABLED)" if mode != "template" else "✓ hazır"
    if mode == "cloud":
        if not cloud.get("configured"):
            return False, "✗ anahtar yok"
        if st.get("usage", {}).get("over_budget"):
            return False, "✗ aylık bütçe doldu"
        if not cloud.get("alive"):
            return False, f"✗ erişilemiyor ({cloud.get('error') or 'bağlantı'})"
        return True, f"✓ hazır — {cloud.get('model', '')}"
    if mode == "local":
        if local.get("model_ready"):
            return True, f"✓ hazır — {local.get('model', '')}"
        return False, ("✗ model yok" if local.get("alive") else "✗ Ollama kapalı")
    if mode == "auto":
        label = provider_badge_text(st.get("active_provider"))[0]
        return True, f"✓ şu an: {label}"
    return True, "✓ her zaman"


def usage_text(st: dict) -> str:
    u = st.get("usage") or {}
    ses, mon = u.get("session", {}), u.get("month", {})
    txt = (f"Bulut maliyeti — bu oturum: ~${ses.get('usd', 0):.4f} ({ses.get('requests', 0)} istek) · "
           f"bu ay: ~${mon.get('usd', 0):.4f} ({mon.get('requests', 0)} istek)")
    if u.get("monthly_budget_usd"):
        txt += f" · aylık bütçe: ${u['monthly_budget_usd']:.2f}"
    return txt


def open_llm_dialog(page: ft.Page, on_change=None) -> None:
    """Diyaloğu açar. on_change(status) mod/anahtar değişince çağrılır."""
    client = get_client()
    S = {"status": None, "busy": False}

    modes_col = ft.Column(spacing=6, tight=True)
    info_txt = ft.Text("Durum alınıyor…", size=12, color=TEXT_MUTED)
    usage_lbl = ft.Text("", size=11, color=TEXT_MUTED)
    key_lbl = ft.Text("", size=12, color=TEXT_MUTED)
    key_tf = ft.TextField(
        label="Claude API anahtarı", password=True, can_reveal_password=True,
        border_color=GOLD_DIM, focused_border_color=GOLD, color=TEXT, bgcolor=SURFACE3,
        border_radius=8, dense=True, width=420,
    )
    msg_lbl = ft.Text("", size=12, color=TEXT_MUTED)
    help_lbl = ft.Text(KEY_HELP, size=11, color=TEXT_MUTED, visible=False, selectable=True)

    def _safe_update(*ctrls):
        for c in ctrls:
            try:
                c.update()
            except Exception:
                pass

    def _render():
        st = S["status"] or {}
        current = st.get("mode")
        rows = []
        for m in st.get("modes", []):
            ok, status = option_status(m["id"], st)
            selected = m["id"] == current
            rows.append(ft.Container(
                content=ft.Row([
                    ft.Text("◉" if selected else "○", size=16, color=GOLD if selected else TEXT_MUTED),
                    ft.Text(m["label"], size=14, color=GOLD_LIGHT if selected else TEXT, width=130),
                    ft.Text(status, size=12, color=GREEN_LIGHT if ok else AMBER_LIGHT, expand=True),
                ], spacing=10),
                bgcolor=SURFACE3 if selected else None,
                border=ft.Border.all(1, GOLD if selected else BORDER), border_radius=8,
                padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                on_click=lambda e, mid=m["id"]: page.run_task(_set_mode, mid),
                ink=True,
            ))
        modes_col.controls = rows
        cloud = st.get("cloud", {})
        if cloud.get("configured"):
            src = " (ortam değişkeni)" if cloud.get("key_source") == "env" else ""
            key_lbl.value = f"Kayıtlı anahtar: {cloud.get('key_masked', '')}{src}"
            key_lbl.color = GREEN_LIGHT
        else:
            key_lbl.value = "Kayıtlı API anahtarı yok — bulut modu kullanılamaz."
            key_lbl.color = AMBER_LIGHT
        help_lbl.visible = not cloud.get("configured")
        info_txt.value = ("Mod değişikliği bir sonraki turdan itibaren geçerli olur ve hatırlanır. "
                          "Otomatik: Claude → yerel Gemma → şablon DM.")
        usage_lbl.value = usage_text(st)
        _safe_update(modes_col, key_lbl, help_lbl, info_txt, usage_lbl)

    async def _refresh(force: bool = False):
        S["status"] = await client.llm_status(refresh=force)
        _render()

    async def _set_mode(mode: str):
        if S["busy"]:
            return
        S["busy"] = True
        try:
            S["status"] = await client.set_llm_mode(mode)
            msg_lbl.value, msg_lbl.color = f"Mod: {next((m['label'] for m in S['status']['modes'] if m['id'] == mode), mode)}", GREEN_LIGHT
            _render()
            if on_change:
                on_change(S["status"])
        except APIError as e:
            msg_lbl.value, msg_lbl.color = str(e), RED_LIGHT
        except Exception as e:
            msg_lbl.value, msg_lbl.color = f"Bağlantı hatası: {e}", RED_LIGHT
        S["busy"] = False
        _safe_update(msg_lbl)

    async def _save_key(remove: bool = False):
        if S["busy"]:
            return
        key = "" if remove else (key_tf.value or "").strip()
        if not remove and not key:
            msg_lbl.value, msg_lbl.color = "Önce anahtarı yapıştır.", AMBER_LIGHT
            _safe_update(msg_lbl)
            return
        S["busy"] = True
        msg_lbl.value, msg_lbl.color = ("Anahtar siliniyor…" if remove else "Bağlantı test ediliyor…"), TEXT_MUTED
        _safe_update(msg_lbl)
        try:
            res = await client.set_llm_key(key)
            if res.get("ok"):
                key_tf.value = ""
                msg_lbl.value, msg_lbl.color = (("Anahtar silindi." if remove else
                                                 "✓ Bağlantı başarılı, anahtar kaydedildi."), GREEN_LIGHT)
                if res.get("status"):
                    S["status"] = res["status"]
                    _render()
                    if on_change:
                        on_change(S["status"])
            else:
                msg_lbl.value, msg_lbl.color = f"✗ {res.get('error', 'Doğrulanamadı')} — anahtar kaydedilmedi.", RED_LIGHT
        except Exception as e:
            msg_lbl.value, msg_lbl.color = f"Bağlantı hatası: {e}", RED_LIGHT
        S["busy"] = False
        _safe_update(msg_lbl, key_tf)

    # Enter'a basmak da "Bağlantıyı test et ve kaydet" ile aynı işi yapar.
    key_tf.on_submit = lambda e: page.run_task(_save_key)

    open_dialog(page, "Anlatıcı (LLM) Ayarları", [
        info_txt, modes_col, ft.Divider(height=1, color=BORDER),
        key_lbl,
        ft.Row([key_tf], wrap=True),
        ft.Row([
            mk_gold_button("Bağlantıyı test et ve kaydet",
                           on_click=lambda e: page.run_task(_save_key), font_size=13),
            ft.TextButton("Anahtarı sil", on_click=lambda e: page.run_task(_save_key, True)),
            ft.TextButton("Durumu yenile", on_click=lambda e: page.run_task(_refresh, True)),
        ], spacing=8, wrap=True),
        msg_lbl, help_lbl, ft.Divider(height=1, color=BORDER), usage_lbl,
    ], [ft.TextButton("Kapat", on_click=lambda e: page.pop_dialog())], width=560, modal=False, spacing=10,
        title_size=20)
    page.run_task(_refresh)
