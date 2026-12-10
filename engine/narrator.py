"""
Anlatıcı rolü — anlatımı kim yazarsa yazsın aynı arayüz.

Narrator.narrate(NarrationRequest) → olaylar (token, error, …) ve en sonda {"type": "_narration", "result"}.
İstek, sahne bağlamını ve turun KODDA çözülmüş sonuçlarını taşır (plan.messages + şablon metni + seçenek
adayları); anlatıcı yalnızca anlatır: anlatım + seçenekler + (isteğe bağlı) istenen zar döndürür.

- LLMNarrator: bulut/yerel LLM (engine/llm_router); LLM yoksa ya da şablona düşerse TemplateNarrator'a devreder.
- TemplateNarrator: kodun hazırladığı şablon metni akıtır (LLM yok).
- HumanGMNarrator: anlatımı bir insan yazar; şablon metni ona taslak olarak gider.

Seçenek doğrulaması burada: LLM yalnızca kodun adaylarından cümleleştirir, tutmayan elenir.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Optional

from engine import options as options_mod

TOKEN_DELAY = 0.012


@dataclass
class NarrationRequest:
    messages: Optional[list]                 # LLM mesajları (None → yalnızca şablon)
    fallback_text: str = ""
    fallback_options: list = field(default_factory=list)
    option_candidates: Optional[list] = None
    recent_options: list = field(default_factory=list)
    last_action: str = ""
    temperature: Optional[float] = None


@dataclass
class NarrationResult:
    narration: str
    options: list
    dice_check: Optional[dict] = None
    provider: str = "template"
    llm_used: bool = False


class Narrator:
    name = "base"

    async def narrate(self, req: NarrationRequest) -> AsyncIterator[dict]:   # pragma: no cover - arayüz
        raise NotImplementedError
        yield {}


class TemplateNarrator(Narrator):
    name = "template"

    async def narrate(self, req: NarrationRequest) -> AsyncIterator[dict]:
        text = req.fallback_text or ""
        words = text.split(" ")
        for i, w in enumerate(words):
            yield {"type": "token", "text": w + (" " if i < len(words) - 1 else "")}
            await asyncio.sleep(TOKEN_DELAY)
        yield {"type": "_narration", "result": NarrationResult(text, list(req.fallback_options))}


class LLMNarrator(Narrator):
    """source(messages, temperature) → yönlendiricinin olayları (routes._narrate_events)."""
    name = "llm"

    def __init__(self, source: Callable, fallback: Optional[Narrator] = None):
        self.source = source
        self.fallback = fallback or TemplateNarrator()

    async def narrate(self, req: NarrationRequest) -> AsyncIterator[dict]:
        result: Optional[NarrationResult] = None
        if req.messages:
            async for ev in self.source(req.messages, req.temperature):
                if ev.get("type") != "_result":
                    yield ev
                    continue
                if ev.get("provider", "template") == "template":
                    break
                options = ev.get("options") or []
                if ev.get("partial"):
                    options = req.fallback_options
                elif req.option_candidates is not None:
                    options = options_mod.validate_llm(options, req.option_candidates, req.recent_options,
                                                       req.last_action) or req.fallback_options
                result = NarrationResult(ev.get("narration", ""), list(options), ev.get("dice_check"),
                                         ev["provider"], True)
        if result is None:
            async for ev in self.fallback.narrate(req):
                yield ev
            return
        yield {"type": "_narration", "result": result}


class HumanGMNarrator(Narrator):
    """ask(istek) → GM'in yayımladığı metni bekler (api/multiplayer.Room). Boş metin: anlatımsız devam."""
    name = "gm"

    def __init__(self, ask: Callable):
        self.ask = ask

    async def narrate(self, req: NarrationRequest) -> AsyncIterator[dict]:
        text = await self.ask(req)
        if text:
            yield {"type": "token", "text": text}
        yield {"type": "_narration", "result": NarrationResult(text, [], None, self.name, False)}
