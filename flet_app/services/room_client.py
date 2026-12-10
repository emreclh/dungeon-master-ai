"""Oda istemcisi: oda sahibi de misafir de aynı yolla bağlanır.

RoomClient oyun çağrılarını odanın kapısına (jetonla), kişisel olanları (ayarlar, anlatıcı, kampanya listesi) bu
bilgisayarın kendi arka ucuna yollar. RoomLink canlı yayını dinler, koparsa yeniden bağlanır; hangi ekran açıksa
mesajlar onun `on_message` işlevine gider.
"""
import asyncio
import json
from typing import Callable, Optional

import websockets

from engine.llm_router import _cfg_dir, _read_json, _write_json
from flet_app.services.api_client import APIClient, APIError, get_client

PROTOCOL = 2
DEFAULT_PORT = 8765
LOCAL = ("/settings", "/llm/", "/campaigns", "/classes", "/character/roll_stats", "/characters", "/stories", "/multiplayer/")


def memory() -> dict:
    """Bu bilgisayarın hatırladıkları: oyuncu adı, odalardaki yerler {adres: jeton}."""
    return _read_json(_cfg_dir() / "multiplayer.json")


def remember(**fields) -> None:
    _write_json(_cfg_dir() / "multiplayer.json", {**memory(), **fields})


def remember_seat(address: str, token: str) -> None:
    seats = [s for s in memory().get("seats") or [] if s.get("address") != address]
    remember(seats=([{"address": address, "token": token}] + seats)[:10])


def parse_invite(text: str) -> tuple[str, str]:
    """"192.168.1.5:8765#AB12CD" → ("192.168.1.5:8765", "AB12CD"). Hatalıysa ValueError."""
    text = "".join(text.split()).removeprefix("http://").rstrip("/")
    address, _, code = text.partition("#")
    host, _, port = address.partition(":")
    if not host or not code:
        raise ValueError("Davet şöyle görünmeli: 192.168.1.5:8765#AB12CD")
    if port and not (port.isdigit() and 0 < int(port) < 65536):
        raise ValueError("Davetteki kapı numarası okunamadı.")
    return f"{host}:{port or DEFAULT_PORT}", code.upper()


class RoomClient(APIClient):
    def __init__(self, address: str, token: str = ""):
        super().__init__(f"http://{address}")
        self.address, self.local = address, get_client().base
        self.token = token

    @property
    def token(self) -> str:
        return self._token

    @token.setter
    def token(self, value: str) -> None:
        self._token = value
        self.headers = {"Authorization": f"Bearer {value}"} if value else {}

    def _url(self, path: str) -> str:
        return (self.local if path.startswith(LOCAL) else self.base) + path

    def _headers_for(self, path: str) -> dict:
        return {} if path.startswith(LOCAL) else self.headers

    async def get_state(self) -> dict:
        return await self._get("/room/game")

    async def peek(self, code: str) -> dict:
        return await self._post("/room/peek", {"code": code, "protocol": PROTOCOL}, timeout=8.0)

    async def join(self, code: str, name: str, character: Optional[dict] = None, seat: Optional[int] = None,
                   role: str = "player") -> dict:
        res = await self._post("/room/join", {"code": code, "protocol": PROTOCOL, "name": name, "character": character,
                                              "seat": seat, "role": role})
        self.token = res["token"]
        return res

    async def act(self, payload: dict, step: bool = False) -> dict:
        body = {k: v for k, v in payload.items() if v not in (None, "")}
        return await self._post("/room/act" + ("?step=true" if step else ""), body)

    async def call(self, command: str, **body) -> dict:
        """/room/<komut>: ready, start, vote, loot, give, chat, skip, timer, kick, revive, …"""
        return await self._post(f"/room/{command}", body)


def drop_shown(early: list, history: list) -> list:
    """Ekran yüklenirken biriken yayından, geçmişte zaten duran son anlatımı çıkarır (iki kez yazılmasın)."""
    text = "".join(m.get("text", "") for m in early if m["type"] == "token").strip()
    last = ((history or [{}])[-1].get("dm_response") or "").strip()
    return [m for m in early if m["type"] != "token"] if text and text == last else list(early)


class RoomLink:
    """Canlı yayın. on_message(msg) açık ekranındır; on_status(bağlı mı) bağlantı değişince çağrılır."""

    def __init__(self, client: RoomClient, host: bool = False, invite: Optional[dict] = None):
        self.client, self.host, self.invite = client, host, invite
        self.room: Optional[dict] = None
        self.connected = False
        self.closed = False
        self.on_message: Optional[Callable] = None
        self.on_status: Optional[Callable] = None
        self._ws = None

    def _status(self, on: bool) -> None:
        if on != self.connected:
            self.connected = on
            if self.on_status:
                self.on_status(on)

    async def run(self) -> None:
        wait = 1.0
        while not self.closed:
            try:
                async with websockets.connect(f"ws://{self.client.address}/room/ws", max_size=None, open_timeout=8,
                                              ping_interval=10, ping_timeout=15, proxy=None) as ws:
                    self._ws = ws
                    await ws.send(json.dumps({"token": self.client.token}))
                    async for raw in ws:
                        wait = 1.0
                        self._deliver(json.loads(raw))
            except (OSError, asyncio.TimeoutError, websockets.WebSocketException):
                pass
            self._ws = None
            if self.closed:
                break
            self._status(False)
            await asyncio.sleep(wait)
            wait = min(8.0, wait * 1.6)
        self.connected = False

    def _deliver(self, msg: dict) -> None:
        if msg["type"] == "room_state":
            self.room = msg
            self._status(True)
        if msg["type"] in ("room_closed", "room_denied"):
            self.closed = True
        if self.on_message:
            try:
                self.on_message(msg)
            except Exception as exc:                     # tek bozuk olay yayını durdurmasın
                print(f"[Oda] Arayüz hatası ({msg['type']}): {type(exc).__name__}: {exc}")

    async def close(self, leave: bool = False) -> None:
        self.closed = True
        self.on_message = self.on_status = None
        if leave:
            try:
                await self.client.call("leave")
            except Exception:
                pass
        if self._ws is not None:
            await self._ws.close()


__all__ = ["APIError", "drop_shown", "RoomClient", "RoomLink", "memory", "remember", "remember_seat", "parse_invite"]
