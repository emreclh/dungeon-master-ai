"""
Bulut LLM sağlayıcısı — Claude (Anthropic Messages API, resmî `anthropic` SDK'sı).

OllamaClient ile aynı arayüz: `name`, `health()`, `chat_stream(messages)`, `chat(messages)`,
`summarize(messages)`. Mesajlar ortak biçimdedir ([{"role": "system"|"user", "content": str}]);
system mesajı Messages API'nin ayrı `system` parametresine taşınır.

Anahtar ve ayarlar dışarıdan verilir (bkz. engine/llm_router.py). Anahtar asla loglanmaz.
"""
from __future__ import annotations

import time
from typing import AsyncGenerator, Callable, Optional

from engine.llm import DM_RESPONSE_SCHEMA

try:
    import anthropic
except ImportError:          # SDK kurulu değilse bulut modu "yapılandırılmamış" görünür
    anthropic = None


class CloudLLMError(Exception):
    """Bulut çağrısı başarısız (oyuncuya kısa, anahtarsız bir mesaj taşır)."""


def mask_key(key: Optional[str]) -> str:
    """sk-ant-…abcd biçiminde maskeler."""
    if not key:
        return ""
    return f"{key[:7]}…{key[-4:]}" if len(key) > 12 else "…"


def split_system(messages: list[dict]) -> tuple[str, list[dict]]:
    """Ortak mesaj listesini (system metni, user/assistant mesajları) ikilisine ayırır."""
    system_parts, rest = [], []
    for m in messages:
        if m.get("role") == "system":
            system_parts.append(m.get("content", ""))
        else:
            rest.append({"role": m.get("role", "user"), "content": m.get("content", "")})
    if not rest:
        rest = [{"role": "user", "content": "Devam et."}]
    return "\n\n".join(p for p in system_parts if p), rest


def _short_error(exc: Exception) -> str:
    if anthropic is not None:
        if isinstance(exc, anthropic.AuthenticationError):
            return "API anahtarı geçersiz"
        if isinstance(exc, anthropic.PermissionDeniedError):
            return "API anahtarının bu modele izni yok"
        if isinstance(exc, anthropic.NotFoundError):
            return "Model bulunamadı (config → llm.cloud_model)"
        if isinstance(exc, anthropic.RateLimitError):
            return "Hız sınırı aşıldı (429)"
        if isinstance(exc, anthropic.APITimeoutError):
            return "Zaman aşımı"
        if isinstance(exc, anthropic.APIConnectionError):
            return "Bağlantı yok (internet?)"
        if isinstance(exc, anthropic.APIStatusError):
            return f"Sunucu hatası ({exc.status_code})"
    return type(exc).__name__


class ClaudeProvider:
    name = "claude"
    label = "Bulut (Claude)"

    def __init__(self, settings: Callable[[], dict], key_getter: Callable[[], Optional[str]],
                 on_usage: Optional[Callable[[int, int], None]] = None,
                 client_factory: Optional[Callable[[str], object]] = None):
        """
        settings():   güncel llm ayarları (cloud_model, cloud_max_tokens, cloud_thinking, ...)
        key_getter(): API anahtarı ya da None
        on_usage(in, out): her yanıttan sonra token kullanımı
        client_factory(key): testler için sahte istemci üretici
        """
        self._settings = settings
        self._key_getter = key_getter
        self._on_usage = on_usage
        self._factory = client_factory
        self._client = None
        self._client_key: Optional[str] = None
        self._structured_ok = True   # model yapılandırılmış çıktıyı reddederse oturum boyunca kapatılır

    # ── yardımcılar ───────────────────────────────────────────────────────
    @property
    def model(self) -> str:
        return self._settings().get("cloud_model", "claude-haiku-5-5")

    def configured(self) -> bool:
        return bool(self._key_getter()) and (anthropic is not None or self._factory is not None)

    def _get_client(self):
        key = self._key_getter()
        if not key:
            raise CloudLLMError("API anahtarı yok")
        if self._client is None or key != self._client_key:
            if self._factory is not None:
                self._client = self._factory(key)
            else:
                if anthropic is None:
                    raise CloudLLMError("anthropic paketi kurulu değil (pip install anthropic)")
                # read=15 sn: ilk token (ve akış sırasında iki parça arası) için zaman aşımı.
                # max_retries=1: 429/5xx/bağlantı hatasında tek yeniden deneme (SDK yapar).
                self._client = anthropic.AsyncAnthropic(
                    api_key=key, max_retries=1,
                    timeout=anthropic.Timeout(60.0, connect=5.0, read=15.0),
                )
            self._client_key = key
        return self._client

    def _params(self, messages: list[dict], max_tokens: Optional[int], structured: bool) -> dict:
        cfg = self._settings()
        system, msgs = split_system(messages)
        params = {
            "model": self.model,
            "max_tokens": int(max_tokens or cfg.get("cloud_max_tokens", 1024)),
            "messages": msgs,
        }
        if system:
            params["system"] = system
        # Haiku 5.5'te düşünme varsayılan olarak açık; kısa anlatımda gecikmeyi artırır.
        # "disabled" Haiku 5.5'te effort high ve altında geçerli; Opus 5.5 gibi modeller
        # reddeder → config'de "default" yapılırsa parametre hiç gönderilmez.
        thinking = cfg.get("cloud_thinking", "disabled")
        if thinking == "disabled":
            params["thinking"] = {"type": "disabled"}
        effort = cfg.get("cloud_effort")
        output_config = {}
        if effort:
            output_config["effort"] = effort
        if structured and self._structured_ok:
            output_config["format"] = {"type": "json_schema", "schema": DM_RESPONSE_SCHEMA}
        if output_config:
            params["output_config"] = output_config
        # Not: temperature gönderilmez (yeni modeller varsayılan dışı değeri 400 ile reddeder).
        return params

    def _record_usage(self, usage) -> None:
        if usage is None or self._on_usage is None:
            return
        try:
            inp = (getattr(usage, "input_tokens", 0) or 0) \
                + (getattr(usage, "cache_creation_input_tokens", 0) or 0) \
                + (getattr(usage, "cache_read_input_tokens", 0) or 0)
            self._on_usage(int(inp), int(getattr(usage, "output_tokens", 0) or 0))
        except Exception as exc:   # kullanım kaydı oyunu durdurmasın
            print(f"[Claude] Kullanım kaydı hatası: {type(exc).__name__}")

    def _is_format_rejection(self, exc: Exception) -> bool:
        return (anthropic is not None and isinstance(exc, anthropic.BadRequestError)
                and self._structured_ok and ("output_config" in str(exc) or "format" in str(exc)))

    # ── arayüz ────────────────────────────────────────────────────────────
    async def health(self) -> dict:
        """Anahtar var mı ve model erişilebilir mi? (token harcamaz: Models API)"""
        info = {"configured": self.configured(), "alive": False, "model": self.model}
        if not info["configured"]:
            info["error"] = "API anahtarı yok" if anthropic is not None or self._factory else \
                "anthropic paketi kurulu değil"
            return info
        t0 = time.perf_counter()
        try:
            client = self._get_client()
            await client.with_options(timeout=8.0, max_retries=0).models.retrieve(self.model)
            info["alive"] = True
            info["latency_ms"] = int((time.perf_counter() - t0) * 1000)
        except Exception as exc:
            info["error"] = _short_error(exc)
        return info

    async def chat_stream(self, messages: list[dict], temperature: Optional[float] = None,
                          max_tokens: Optional[int] = None) -> AsyncGenerator[str, None]:
        """Anlatım metnini parça parça üretir (JSON; NarrationExtractor ayıklar)."""
        client = self._get_client()
        params = self._params(messages, max_tokens, structured=True)
        emitted = False
        try:
            async with client.messages.stream(**params) as stream:
                async for text in stream.text_stream:
                    if text:
                        emitted = True
                        yield text
                final = await stream.get_final_message()
        except Exception as exc:
            if not emitted and self._is_format_rejection(exc):
                print("[Claude] Model yapılandırılmış çıktıyı reddetti; sıkı prompt ile devam.")
                self._structured_ok = False
                async for t in self.chat_stream(messages, temperature, max_tokens):
                    yield t
                return
            if isinstance(exc, CloudLLMError):
                raise
            raise CloudLLMError(_short_error(exc)) from exc
        self._record_usage(getattr(final, "usage", None))
        if getattr(final, "stop_reason", None) == "refusal" and not emitted:
            raise CloudLLMError("Model bu isteği yanıtlamadı (refusal)")

    async def chat(self, messages: list[dict], temperature: Optional[float] = None,
                   json_mode: bool = True, max_tokens: Optional[int] = None, **_ignored) -> str:
        """Akışsız yanıt (hafıza özeti). JSON, prompt'taki talimatla istenir."""
        client = self._get_client()
        params = self._params(messages, max_tokens or 600, structured=False)
        try:
            resp = await client.messages.create(**params)
        except Exception as exc:
            raise CloudLLMError(_short_error(exc)) from exc
        self._record_usage(getattr(resp, "usage", None))
        return "".join(getattr(b, "text", "") for b in resp.content
                       if getattr(b, "type", "") == "text").strip()

    async def generate_json(self, messages: list[dict], schema: dict, max_tokens: int = 12000) -> str:
        """Şemaya uyan tek JSON yanıtı (savaş haritası). Çizim doğruluğu için düşünme modelin varsayılanında."""
        client = self._get_client()
        system, msgs = split_system(messages)
        try:
            resp = await client.with_options(timeout=180.0).messages.create(
                model=self.model, max_tokens=max_tokens, system=system, messages=msgs,
                output_config={"format": {"type": "json_schema", "schema": schema}})
        except Exception as exc:
            raise CloudLLMError(_short_error(exc)) from exc
        self._record_usage(getattr(resp, "usage", None))
        if getattr(resp, "stop_reason", None) == "refusal":
            raise CloudLLMError("Model bu isteği yanıtlamadı (refusal)")
        return "".join(getattr(b, "text", "") for b in resp.content if getattr(b, "type", "") == "text").strip()

    async def summarize(self, messages: list[dict]) -> str:
        return await self.chat(messages, max_tokens=600)

    async def test_key(self, key: str) -> dict:
        """Verilen anahtarı (kaydetmeden önce) Models API ile dener. Anahtarı döndürmez."""
        if anthropic is None and self._factory is None:
            return {"ok": False, "error": "anthropic paketi kurulu değil"}
        try:
            client = self._factory(key) if self._factory else anthropic.AsyncAnthropic(
                api_key=key, max_retries=0, timeout=anthropic.Timeout(10.0, connect=5.0))
            await client.models.retrieve(self.model)
            return {"ok": True}
        except Exception as exc:
            return {"ok": False, "error": _short_error(exc)}
