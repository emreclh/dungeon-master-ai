"""API İstemcisi — REST + SSE streaming.

Her çağrı kendi httpx.AsyncClient'ını açar. Böylece Flet'in event loop'u ile
arka plan thread'lerindeki loop'lar arasında bağlantı paylaşımı hatası oluşmaz.
"""
import os
import sys
import json
from pathlib import Path
from typing import AsyncGenerator, Optional

import httpx

ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(ROOT))

_CFG = ROOT / "config" / "config.json"


def _base() -> str:
    try:
        with open(_CFG, encoding="utf-8") as f:
            cfg = json.load(f)
        s = cfg.get("server", {})
        host = s.get("host", "127.0.0.1")
        if host == "0.0.0.0":
            host = "127.0.0.1"
        return f"http://{host}:{os.environ.get('DND_PORT') or s.get('port', 8000)}"
    except Exception:
        return "http://127.0.0.1:8000"


BASE_URL = _base()


class APIError(Exception):
    """Sunucunun döndürdüğü okunabilir hata mesajı."""


def _detail(r: httpx.Response) -> str:
    try:
        d = r.json().get("detail")
        if isinstance(d, list):
            return "; ".join(str(x.get("msg", x)) for x in d)
        return str(d or r.text)
    except Exception:
        return r.text or f"HTTP {r.status_code}"


class APIClient:
    def __init__(self, base_url: str = BASE_URL):
        self.base = base_url.rstrip("/")
        # grup ve karakter kimliği son durumdan otomatik doldurulur (tek oyunculu istemci)
        self.party_id: Optional[int] = None
        self.character_id: Optional[int] = None
        self.headers: dict = {}

    def _url(self, path: str) -> str:
        return self.base + path

    def _headers_for(self, path: str) -> dict:
        """RoomClient oda kapısına jetonunu ekler."""
        return self.headers

    def _remember(self, state: Optional[dict]) -> None:
        if not isinstance(state, dict):
            return
        party = state.get("party") or {}
        ch = state.get("character") or {}
        if party.get("id") and ch.get("id"):
            self.party_id, self.character_id = party["id"], ch["id"]

    def _forget(self) -> None:
        self.party_id = self.character_id = None

    async def _get(self, path: str, timeout: float = 15.0) -> dict:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.get(self._url(path), headers=self._headers_for(path))
        if r.status_code >= 400:
            raise APIError(_detail(r))
        return r.json()

    async def _post(self, path: str, payload: Optional[dict] = None, timeout: float = 30.0) -> dict:
        async with httpx.AsyncClient(timeout=timeout) as c:
            r = await c.post(self._url(path), json=payload or {}, headers=self._headers_for(path))
        if r.status_code >= 400:
            raise APIError(_detail(r))
        return r.json()

    # ── Durum ──────────────────────────────────────────────────────────────
    async def health(self) -> dict:
        try:
            return await self._get("/health", timeout=3.0)
        except Exception as e:
            return {"status": "error", "detail": str(e)}

    async def llm_status(self, refresh: bool = False) -> dict:
        try:
            return await self._get("/llm/status" + ("?refresh=true" if refresh else ""), timeout=15.0)
        except Exception:
            return {"alive": False, "model_ready": False, "mode": None, "active_provider": "template"}

    async def set_llm_mode(self, mode: str) -> dict:
        return await self._post("/llm/mode", {"mode": mode}, timeout=15.0)

    async def set_llm_key(self, api_key: str) -> dict:
        """Anahtarı arka uca gönderir (doğrulanıp config/secrets.json'a yazılır). Boş → siler."""
        return await self._post("/llm/key", {"api_key": api_key}, timeout=30.0)

    # ── Kampanya & Karakter ────────────────────────────────────────────────
    async def get_campaigns(self) -> list[dict]:
        return (await self._get("/campaigns")).get("campaigns", [])

    # ── Hikâye dosyaları ───────────────────────────────────────────
    async def list_stories(self) -> dict:
        return await self._get("/stories")

    async def story_format(self) -> dict:
        return await self._get("/stories/format")

    async def validate_story(self, content: str) -> dict:
        return await self._post("/stories/validate", {"content": content})

    async def add_story(self, content: str) -> dict:
        return await self._post("/stories/add", {"content": content})

    async def delete_story(self, story_id: str) -> dict:
        return await self._post("/stories/delete", {"id": story_id})

    async def reload_stories(self) -> dict:
        return await self._post("/stories/reload")

    # ── Savaş haritaları ───────────────────────────────────────────
    async def list_maps(self, story_id: str) -> dict:
        return await self._get(f"/stories/maps/{story_id}")

    async def save_map(self, story_id: str, location: str, rows: list, note: str = "") -> dict:
        return await self._post("/stories/maps/save", {"story_id": story_id, "location": location, "rows": rows,
                                                       "note": note})

    async def delete_map(self, story_id: str, location: str) -> dict:
        return await self._post("/stories/maps/delete", {"story_id": story_id, "location": location})

    async def generate_map(self, story_id: str, location: str) -> dict:
        return await self._post("/stories/maps/generate", {"story_id": story_id, "location": location}, timeout=600.0)

    async def combat_step(self, payload: dict) -> dict:
        """Harita savaşında turu bitirmeyen adım: {lines, dice, end, state, …}"""
        res = await self._post("/combat/step", self._action_body(payload))
        self._remember(res.get("state"))
        return res

    async def roll_stats(self, char_class: str, race: str) -> dict:
        return await self._post("/character/roll_stats", {"class": char_class, "race": race})

    async def get_classes(self) -> dict:
        return await self._get("/classes")

    async def create_character(self, name: str, race: str, char_class: str, stats: dict,
                               origin: str = "wanderer", campaign_id: Optional[int] = None,
                               spells: Optional[dict] = None) -> dict:
        payload = {"name": name, "race": race, "class": char_class, "stats": stats, "origin": origin}
        if campaign_id:
            payload["campaign_id"] = campaign_id
        if spells:
            payload["spells"] = spells
        self._forget()
        return await self._post("/character/create", payload)

    # ── Sınıf gelişimi ───────────────────────────────────────────
    async def level_choice(self, choice_id: str, selection) -> dict:
        return await self._post("/character/level-choice", {"choice_id": choice_id, "selection": selection})

    async def prepare_spells(self, spells: list) -> dict:
        return await self._post("/character/prepare", {"spells": spells})

    async def copy_scroll(self, item_index: int) -> dict:
        return await self._post("/character/copy-scroll", {"item_index": item_index})

    async def new_campaign(self, campaign_id: int) -> dict:
        self._forget()
        return await self._post("/character/new-campaign", {"campaign_id": campaign_id})

    async def get_current_character(self) -> Optional[dict]:
        try:
            return await self._get("/character/current")
        except APIError:
            return None

    async def get_state(self) -> dict:
        st = await self._get("/game/state")
        self._remember(st)
        return st

    async def get_intro(self) -> dict:
        return await self._get("/action/intro", timeout=180.0)

    async def revive(self) -> dict:
        return await self._post("/character/revive")

    async def buy_potion(self, count: int = 1) -> dict:
        return await self._post("/shop/buy", {"item": "potion", "count": count})

    # ── Ayarlar ────────────────────────────────────────────────────
    async def get_settings(self) -> dict:
        return await self._get("/settings")

    async def set_settings(self, **fields) -> dict:
        return await self._post("/settings", {k: v for k, v in fields.items() if v is not None})

    # ── Kayıt yuvaları ─────────────────────────────────────────────
    async def list_characters(self) -> dict:
        return await self._get("/characters")

    async def select_character(self, character_id: int) -> dict:
        self._forget()
        return await self._post("/characters/select", {"character_id": character_id})

    async def delete_character(self, character_id: int) -> dict:
        self._forget()
        return await self._post("/characters/delete", {"character_id": character_id})

    async def get_shop(self) -> dict:
        return await self._get("/shop")

    async def buy(self, item_id: str, count: int = 1) -> dict:
        return await self._post("/shop/buy", {"item": item_id, "count": count})

    async def sell(self, item_index: int) -> dict:
        return await self._post("/shop/sell", {"item_index": item_index})

    async def equip(self, item_index: int) -> dict:
        return await self._post("/character/equip", {"item_index": item_index})

    async def unequip(self, slot: str, index: int = 0) -> dict:
        return await self._post("/character/unequip", {"slot": slot, "index": index})

    async def item_power(self, index: int) -> dict:
        return await self._post("/character/item-power", {"index": index})

    def _action_body(self, payload: dict) -> dict:
        body = {k: v for k, v in payload.items() if v not in (None, "")}
        body.setdefault("action", "")
        if self.party_id and self.character_id:
            body.setdefault("party_id", self.party_id)
            body.setdefault("character_id", self.character_id)
        return body

    # ── SSE Aksiyon Streaming ──────────────────────────────────────────────
    async def stream_action(self, payload: dict) -> AsyncGenerator[dict, None]:
        """
        /action SSE endpoint'ini okur; her olayı dict olarak verir.
        payload: {action, combat_action, target_id, item_index, skill_id,
                  travel_to, talk_to, rest, ending_choice}
        """
        body = self._action_body(payload)
        async for evt in self._stream_sse("/action", body):
            if evt.get("type") == "done":
                self._remember(evt.get("state"))
            yield evt

    async def stream_intro(self) -> AsyncGenerator[dict, None]:
        """Açılış sahnesini akıtır: token, options, error, done {resumed, llm_used, state}."""
        async for evt in self._stream_sse("/action/intro/stream", {}):
            yield evt

    async def _stream_sse(self, path: str, body: dict) -> AsyncGenerator[dict, None]:
        timeout = httpx.Timeout(10.0, read=300.0)
        async with httpx.AsyncClient(timeout=timeout) as client:
            async with client.stream("POST", f"{self.base}{path}", json=body,
                                     headers={"Accept": "text/event-stream"}) as resp:
                if resp.status_code >= 400:
                    await resp.aread()
                    raise APIError(_detail(resp))
                buf = ""
                async for chunk in resp.aiter_text():
                    buf += chunk
                    while "\n\n" in buf:
                        line, buf = buf.split("\n\n", 1)
                        line = line.strip()
                        if line.startswith("data: "):
                            try:
                                yield json.loads(line[6:])
                            except json.JSONDecodeError:
                                pass


_client: Optional[APIClient] = None


def get_client() -> APIClient:
    global _client
    if _client is None:
        _client = APIClient()
    return _client
