"""
LLM yönlendirici — hibrit mod: bulut (Claude) + yerel (Ollama) + şablon DM.

Modlar:
  auto     — anahtar varsa ve erişilebiliyorsa Claude → değilse Ollama → değilse şablon
  cloud    — sadece Claude; hata olursa o tur şablon DM + uyarı
  local    — sadece Ollama (eski davranış)
  template — LLM yok

Hikâye mantığı buradan habersizdir: yönlendirici sadece TurnPlan.messages'ı anlatıma çevirir.

Dosyalar (`DND_USER_CONFIG_DIR` ya da config/; hepsi .gitignore'da):
  llm_settings.json — kullanıcının seçtiği mod (sonraki açılışta hatırlanır)
  secrets.json      — {"anthropic_api_key": "..."}  (ANTHROPIC_API_KEY ortam değişkeni önceliklidir)
  llm_usage.json    — aylık token/maliyet toplamları
Varsayılanlar config/config.json → "llm" içindedir.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import AsyncGenerator, Callable, Optional

from engine import llm as llm_engine
from engine.llm_cloud import ClaudeProvider, CloudLLMError, mask_key

ROOT = Path(__file__).resolve().parent.parent
MODES = ("auto", "cloud", "local", "template")
MODE_LABELS = {"auto": "Otomatik", "cloud": "Bulut (Claude)", "local": "Yerel (Gemma)", "template": "Şablon DM"}

DEFAULTS = {
    "mode": "auto",
    "cloud_provider": "anthropic",
    "cloud_model": "claude-haiku-5-5",
    "cloud_max_tokens": 1024,
    "cloud_thinking": "disabled",
    "cloud_effort": None,
    "narration_length": "long",          # bulut anlatım uzunluğu: short | long (yerel hep short)
    "cloud_price_in": 0.10,               # $ / 1M giriş token (Haiku 5.5, ≤100K prompt)
    "cloud_price_out": 0.50,              # $ / 1M çıkış token
    "monthly_budget_usd": 0,              # 0 = sınırsız
}
# Ayarlar ekranındaki yerel model seçenekleri. Özet her zaman config'deki summary_model ile yapılır.
LOCAL_MODELS = {
    "gemma3:12b": "Gemma3 12B — kaliteli (~30-40 sn/tur)",
    "gemma3:4b": "Gemma3 4B — hızlı mod (~6 sn/tur, anlatım daha zayıf)",
}
NARRATION_LENGTHS = {"short": "Kısa", "long": "Uzun"}
CLOUD_HEALTH_TTL = 60.0     # sn — bulut sağlık kontrolü önbelleği (her tur ağ kontrolü yapılmasın)
LOCAL_HEALTH_TTL = 5.0      # sn — Ollama yerel ve ucuz; kısa önbellek


def _cfg_dir() -> Path:
    d = os.environ.get("DND_USER_CONFIG_DIR")
    return Path(d) if d else ROOT / "config"


def _read_json(path: Path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def llm_disabled() -> bool:
    """Testler: DND_LLM_DISABLED=1 → hiçbir LLM'e (bulut dahil) gidilmez."""
    return os.environ.get("DND_LLM_DISABLED") == "1"


# ──────────────────────────────────────────────────────────────
#  Maliyet takibi
# ──────────────────────────────────────────────────────────────
class UsageTracker:
    def __init__(self, settings: Callable[[], dict]):
        self._settings = settings
        self._lock = threading.Lock()
        self.session = {"input_tokens": 0, "output_tokens": 0, "requests": 0}

    @property
    def path(self) -> Path:
        return _cfg_dir() / "llm_usage.json"

    def _cost(self, inp: int, out: int) -> float:
        s = self._settings()
        return inp / 1e6 * float(s.get("cloud_price_in") or 0) + out / 1e6 * float(s.get("cloud_price_out") or 0)

    def add(self, inp: int, out: int) -> None:
        month = datetime.now().strftime("%Y-%m")
        with self._lock:
            self.session["input_tokens"] += inp
            self.session["output_tokens"] += out
            self.session["requests"] += 1
            data = _read_json(self.path)
            m = data.setdefault("months", {}).setdefault(
                month, {"input_tokens": 0, "output_tokens": 0, "requests": 0, "usd": 0.0})
            m["input_tokens"] += inp
            m["output_tokens"] += out
            m["requests"] += 1
            m["usd"] = round(m["usd"] + self._cost(inp, out), 6)
            try:
                _write_json(self.path, data)
            except Exception as exc:
                print(f"[LLM] Kullanım dosyası yazılamadı: {type(exc).__name__}")

    def month(self) -> dict:
        m = _read_json(self.path).get("months", {}).get(datetime.now().strftime("%Y-%m"))
        return m or {"input_tokens": 0, "output_tokens": 0, "requests": 0, "usd": 0.0}

    def over_budget(self) -> bool:
        budget = float(self._settings().get("monthly_budget_usd") or 0)
        return budget > 0 and self.month()["usd"] >= budget

    def summary(self) -> dict:
        s = self.session
        budget = float(self._settings().get("monthly_budget_usd") or 0)
        return {
            "session": {**s, "usd": round(self._cost(s["input_tokens"], s["output_tokens"]), 4)},
            "month": {**self.month(), "usd": round(self.month()["usd"], 4)},
            "monthly_budget_usd": budget,
            "over_budget": self.over_budget(),
        }


# ──────────────────────────────────────────────────────────────
#  Yönlendirici
# ──────────────────────────────────────────────────────────────
class LLMRouter:
    def __init__(self, local=None, cloud_client_factory=None):
        self.local = local or llm_engine.ollama
        self.usage = UsageTracker(self.settings)
        self.cloud = ClaudeProvider(self.settings, self.api_key, on_usage=self.usage.add,
                                    client_factory=cloud_client_factory)
        self._health: dict[str, tuple[float, dict]] = {}
        self.last_provider: Optional[str] = None   # son anlatımda gerçekten kullanılan sağlayıcı

    # ── ayarlar ───────────────────────────────────────────────────────────
    def settings(self) -> dict:
        s = dict(DEFAULTS)
        s.update({k: v for k, v in llm_engine._load_llm_config().items() if k in DEFAULTS})
        user = _read_json(_cfg_dir() / "llm_settings.json")
        if user.get("mode") in MODES:
            s["mode"] = user["mode"]
        if user.get("narration_length") in NARRATION_LENGTHS:
            s["narration_length"] = user["narration_length"]
        s["local_model"] = getattr(llm_engine, "MAIN_MODEL", "gemma3:12b")
        if user.get("local_model") in LOCAL_MODELS and not os.environ.get("DND_LLM_MODEL"):
            s["local_model"] = user["local_model"]
        env_mode = os.environ.get("DND_LLM_MODE")
        if env_mode in MODES:
            s["mode"] = env_mode
        return s

    @property
    def mode(self) -> str:
        return self.settings()["mode"]

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            raise ValueError(f"Geçersiz mod: {mode}")
        path = _cfg_dir() / "llm_settings.json"
        data = _read_json(path)
        data["mode"] = mode
        _write_json(path, data)

    def set_options(self, narration_length: Optional[str] = None, local_model: Optional[str] = None) -> None:
        """Ayarlar ekranı: anlatım uzunluğu ve yerel model (llm_settings.json'a yazılır)."""
        if narration_length is not None and narration_length not in NARRATION_LENGTHS:
            raise ValueError("Geçersiz anlatım uzunluğu")
        if local_model is not None and local_model not in LOCAL_MODELS:
            raise ValueError("Geçersiz yerel model")
        path = _cfg_dir() / "llm_settings.json"
        data = _read_json(path)
        if narration_length is not None:
            data["narration_length"] = narration_length
        if local_model is not None:
            data["local_model"] = local_model
            self._health.pop("ollama", None)
        _write_json(path, data)
        self._apply_local_model()

    def _apply_local_model(self) -> None:
        model = self.settings()["local_model"]
        if getattr(self.local, "model", model) != model:
            try:
                self.local.model = model
            except AttributeError:
                pass

    # ── API anahtarı ──────────────────────────────────────────────────────
    def _secrets_path(self) -> Path:
        return _cfg_dir() / "secrets.json"

    def api_key(self) -> Optional[str]:
        return (os.environ.get("ANTHROPIC_API_KEY") or "").strip() or \
            (str(_read_json(self._secrets_path()).get("anthropic_api_key") or "").strip() or None)

    def key_source(self) -> Optional[str]:
        if (os.environ.get("ANTHROPIC_API_KEY") or "").strip():
            return "env"
        return "file" if _read_json(self._secrets_path()).get("anthropic_api_key") else None

    def save_key(self, key: str) -> None:
        data = _read_json(self._secrets_path())
        if key:
            data["anthropic_api_key"] = key
        else:
            data.pop("anthropic_api_key", None)
        _write_json(self._secrets_path(), data)
        self._health.pop("claude", None)

    # ── sağlık (önbellekli) ───────────────────────────────────────────────
    async def health(self, name: str, force: bool = False) -> dict:
        ttl = CLOUD_HEALTH_TTL if name == "claude" else LOCAL_HEALTH_TTL
        cached = self._health.get(name)
        if cached and not force and time.monotonic() - cached[0] < ttl:
            return cached[1]
        if name == "claude":
            h = await self.cloud.health()
            h["ready"] = bool(h.get("configured") and h.get("alive"))
        else:
            self._apply_local_model()
            h = await self.local.health()
            h = {**h, "model": getattr(self.local, "model", llm_engine.MAIN_MODEL)}
            h["ready"] = bool(h.get("alive") and h.get("model_ready"))
        self._health[name] = (time.monotonic(), h)
        return h

    def mark_failed(self, name: str, error: str) -> None:
        """Tur ortasında hata: önbelleği 'hazır değil' yap ki sonraki turlar boşuna denemesin."""
        prev = self._health.get(name, (0, {}))[1]
        self._health[name] = (time.monotonic(), {**prev, "alive": False, "ready": False, "error": error})

    async def candidates(self) -> tuple[list, list[str]]:
        """Bu tur denenecek sağlayıcılar (sırayla) ve oyuncuya gösterilecek uyarılar."""
        notes: list[str] = []
        if llm_disabled():
            return [], notes
        mode = self.mode
        if mode == "template":
            return [], notes
        out = []
        if mode in ("auto", "cloud"):
            if self.usage.over_budget():
                notes.append("Aylık bulut bütçesi doldu — " +
                             ("yerel modele geçildi." if mode == "auto" else "şablon DM kullanılıyor."))
            elif mode == "cloud":
                if self.cloud.configured():
                    out.append(self.cloud)
                else:
                    notes.append("Bulut modu seçili ama API anahtarı yok — şablon DM kullanılıyor.")
            elif self.cloud.configured() and (await self.health("claude"))["ready"]:
                out.append(self.cloud)
        if mode in ("auto", "local") and (await self.health("ollama"))["ready"]:
            out.append(self.local)
        return out, notes

    async def status(self, force: bool = False) -> dict:
        mode = self.mode
        cloud = await self.health("claude", force) if self.cloud.configured() else \
            {**(await self.cloud.health()), "ready": False}
        local = await self.health("ollama", force)
        if llm_disabled() or mode == "template":
            active = "template"
        elif mode == "cloud":
            active = "claude" if cloud.get("configured") and not self.usage.over_budget() else "template"
        elif mode == "local":
            active = "ollama" if local.get("ready") else "template"
        else:
            active = ("claude" if cloud.get("ready") and not self.usage.over_budget()
                      else "ollama" if local.get("ready") else "template")
        key = self.api_key()
        return {
            "mode": mode,
            "modes": [{"id": m, "label": MODE_LABELS[m]} for m in MODES],
            "active_provider": active,
            "last_provider": self.last_provider,
            "disabled": llm_disabled(),
            "cloud": {
                "provider": "anthropic",
                "configured": bool(cloud.get("configured")),
                "alive": bool(cloud.get("alive")),
                "model": self.cloud.model,
                "error": cloud.get("error"),
                "key_masked": mask_key(key),
                "key_source": self.key_source(),
            },
            "local": {
                "alive": bool(local.get("alive")),
                "model_ready": bool(local.get("model_ready")),
                "model": local.get("model", llm_engine.MAIN_MODEL),
            },
            "narration_length": self.settings().get("narration_length", "long"),
            "narration_lengths": [{"id": k, "label": v} for k, v in NARRATION_LENGTHS.items()],
            "local_model": self.settings()["local_model"],
            "local_models": [{"id": k, "label": v} for k, v in LOCAL_MODELS.items()],
            "usage": self.usage.summary(),
        }

    # ── anlatım ───────────────────────────────────────────────────────────
    def _messages_for(self, provider, messages: list[dict]) -> list[dict]:
        if provider.name == "claude":
            return llm_engine.apply_narration_length(messages, self.settings().get("narration_length", "long"))
        return messages

    async def narrate(self, messages: list[dict], temperature: Optional[float] = None,
                      before_local: Optional[Callable[[], None]] = None) -> AsyncGenerator[dict, None]:
        """
        SSE'ye hazır olaylar üretir: token {text}, notice {text}, error {msg};
        en sonda {"type": "_result", narration, options, provider, partial}.
        provider: "claude" | "ollama" | "template" (template → çağıran şablon metni akıtır).
        before_local(): yerel model başlamadan çağrılır (GPU'yu meşgul eden özetleri iptal etmek için).
        """
        providers, notes = await self.candidates()
        for n in notes:
            yield {"type": "notice", "text": n}
        for i, prov in enumerate(providers):
            if prov.name == "ollama" and before_local:
                before_local()
            ex = llm_engine.NarrationExtractor()
            try:
                async for tok in prov.chat_stream(self._messages_for(prov, messages), temperature=temperature):
                    piece = ex.feed(tok)
                    if piece:
                        yield {"type": "token", "text": piece}
                rest, resp = ex.finish()
                if rest:
                    yield {"type": "token", "text": rest}
                narration = (ex.emitted + rest).strip()
                if narration:
                    self.last_provider = prov.name
                    yield {"type": "_result", "narration": narration, "options": resp.options,
                           "provider": prov.name, "partial": False,
                           "dice_check": resp.dice_check.model_dump() if resp.dice_check else None}
                    return
                raise CloudLLMError("boş yanıt")
            except Exception as exc:
                msg = str(exc) if isinstance(exc, CloudLLMError) else type(exc).__name__
                self.mark_failed(prov.name, msg)
                if ex.emitted.strip():
                    # Metnin bir kısmı oyuncuya aktı: başka sağlayıcıyla baştan yazmak tekrar olur
                    self.last_provider = prov.name
                    yield {"type": "notice", "text": f"{prov.label} anlatımı yarıda kesildi ({msg[:80]})."}
                    yield {"type": "_result", "narration": ex.emitted.strip(), "options": [],
                           "provider": prov.name, "partial": True}
                    return
                nxt = providers[i + 1] if i + 1 < len(providers) else None
                if nxt is not None:
                    yield {"type": "notice", "text": f"{prov.label} yanıt vermedi ({msg[:80]}) — {nxt.label} devrede."}
                else:
                    yield {"type": "error", "msg": f"LLM hatası ({prov.label}: {msg[:120]}), şablon DM devrede."}
        self.last_provider = "template"
        yield {"type": "_result", "narration": "", "options": [], "provider": "template", "partial": False}

    def summary_provider(self):
        """Hafıza özeti hangi sağlayıcıyla yapılır? (son anlatımla aynı; şablonda yapılmaz)"""
        if llm_disabled():
            return None
        mode = self.mode
        if mode == "template":
            return None
        if mode == "local" or self.last_provider == "ollama":
            return self.local
        if self.last_provider == "claude" and self.cloud.configured() and not self.usage.over_budget():
            return self.cloud
        return None


router = LLMRouter()


def get_router() -> LLMRouter:
    return router
