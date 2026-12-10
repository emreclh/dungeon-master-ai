"""
Çok oyunculu oda — oyunu kuran bilgisayar sunucudur; anlatıcı yapay zekâ ya da insan GM'dir.

Güvenlik: tek kişilik API yalnızca 127.0.0.1'i dinler. Oda açılınca ikinci bir kapı (0.0.0.0:8765) açılır ve oda
kapanınca kapanır. Bu kapıdan yalnızca /room/* ve aşağıdaki kısa izin listesi geçer; her istek oyuncunun jetonunu ister
ve karakter kimliği jetondan gelir (istemcinin yazdığı kimlikler atılır). Ayarlar, API anahtarı, kayıt silme, hikâye
düzenleme bu kapıdan erişilemez.

Akış: komutlar REST ile gelir, sonuçlar /room/ws üzerinden herkese yayınlanır.
  - Keşifte herkes aynı anda yazar; bağlı herkes hazır olunca tur birlikte işlenir.
  - Yolculuk, dinlenme ve hikâyenin sonu öneridir; bağlı herkes kabul etmelidir.
  - Savaşta sıra inisiyatiftedir (engine/initiative.py); mekanik hemen, anlatım arkadan yayınlanır.
  - İnsan GM (mode="gm"): GM'in karakteri yoktur, oda sahibi olması gerekmez. Keşifte hamleler ve onaylanan öneriler GM'in
    kararını bekler, anlatımı GM yazar, savaşta düşmanları GM oynatır (engine/gm.py). Oyunculara giden her mesaj ve cevap
    engine/gm_filter.py'den geçer; GM'e özel uçlar /room/gm/* altındadır.
  - Kopan oyuncu GRACE saniye beklenir; sonra keşifte beklenmez, savaşta savunmaya geçer. Geri dönünce yerini alır.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import json
import secrets
import socket
import time
from collections import deque
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Literal, Optional

import uvicorn
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from database.models import Campaign, Character, GameSave, PartyMember
from database.session import SessionLocal
from engine import checks
from engine import classes as classes_mod
from engine import gm as gm_mod
from engine import game_state as gsm
from engine import grid_combat, initiative, items as items_mod, loot, transfer
from engine import llm as llm_engine
from engine import party as party_mod
from engine import story as story_mod
from engine.authority import GM_MODES, GMAuthority
from engine.game_service import character_to_dict, get_campaign, update_character_from_dict
from engine.gm_filter import PlayerFilter
from engine.narrator import HumanGMNarrator, NarrationRequest
from engine.turn import TurnError, TurnRequest, combat_step, group_decision, process_party_turn

PROTOCOL = 2
PORT = 8765
PORT_TRIES = 10
GRACE = 20.0                                # kopan oyuncu bu kadar saniye beklenir
TIMERS = (0, 60, 120, 300)
CODE_CHARS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
MAX_BODY = 256 * 1024
MAX_FAILS = 10                              # dakikada, adres başına yanlış kod/jeton
QUEUE_MAX = 4000

# Oda kapısından ana uygulamaya geçebilen yollar; karakter kimliği jetondan gelir
ALLOWED = {
    ("GET", "/health"), ("GET", "/game/state"), ("GET", "/shop"), ("GET", "/character/level-choices"),
    ("POST", "/shop/buy"), ("POST", "/shop/sell"), ("POST", "/character/level-choice"),
    ("POST", "/character/prepare"), ("POST", "/character/copy-scroll"), ("POST", "/character/equip"),
    ("POST", "/character/unequip"), ("POST", "/character/item-power"),
}


def _routes():
    from api import routes                  # döngüsel içe aktarma: routes bu modülü kurar
    return routes


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _now() -> float:
    return time.monotonic()


@dataclass
class Player:
    name: str
    key: str                                # jetonun özeti; "" → koltuk boş (başkası alabilir)
    id: str = field(default_factory=lambda: secrets.token_hex(4))
    character_id: Optional[int] = None
    spec: Optional[dict] = None             # oyun başlamadan: kurulacak karakter
    ready: bool = False
    leader: bool = False
    gm: bool = False                        # insan GM: karakteri yoktur
    queue: Optional[asyncio.Queue] = None   # açık bağlantının gönderme kuyruğu
    lost_at: float = -1e9
    chat: deque = field(default_factory=lambda: deque(maxlen=6))

    @property
    def connected(self) -> bool:
        return self.queue is not None

    @property
    def present(self) -> bool:
        return self.connected or (bool(self.key) and _now() - self.lost_at < GRACE)


class Room:
    def __init__(self, campaign_id: int, timer: int = 0, save_id: Optional[int] = None, mode: str = "ai",
                 base_level: int = 1):
        self.code = "".join(secrets.choice(CODE_CHARS) for _ in range(6))
        self.campaign_id, self.timer, self.save_id = campaign_id, timer, save_id
        self.phase = "lobby"                # lobby | game
        self.resumed = save_id is not None
        self.players: list[Player] = []
        self.inputs: dict[int, TurnRequest] = {}
        self.proposal: Optional[dict] = None
        self.deadline: Optional[float] = None
        self.turn_key = None
        self.narrating = False
        self.jobs: asyncio.Queue = asyncio.Queue()
        self.tasks: list[asyncio.Task] = []
        self.port = 0
        self.server: Optional[uvicorn.Server] = None
        self.closed = False
        # İnsan GM
        self.mode, self.base_level = mode, base_level
        self.ask: Optional[dict] = None     # GM'den beklenen anlatım {"id", "draft", "messages", "future"}
        self.rolls: list[dict] = []         # GM'in oyunculardan istediği zarlar
        self.drafting = False
        self.flt = PlayerFilter()

    # ── Oyuncular ────────────────────────────────────────────────────────
    def by_token(self, token: str) -> Optional[Player]:
        h = _hash(token)
        return next((p for p in self.players if p.key and hmac.compare_digest(p.key, h)), None)

    def by_char(self, cid) -> Optional[Player]:
        return next((p for p in self.players if p.character_id == cid), None) if cid is not None else None

    def present_chars(self) -> set[int]:
        return {p.character_id for p in self.players if p.present and p.character_id is not None}

    @property
    def gm(self) -> Optional[Player]:
        return next((p for p in self.players if p.gm), None)

    @property
    def leader(self) -> Player:
        return next(p for p in self.players if p.leader)

    # ── Yayın ────────────────────────────────────────────────────────────
    def send(self, player: Player, msg: dict) -> None:
        q = player.queue
        if q is None:
            return
        if q.qsize() > QUEUE_MAX:           # okumayan istemci: bağlantı bırakılır, dönünce durumu baştan alır
            self.drop(player, q)
            return
        q.put_nowait(json.dumps(msg, ensure_ascii=False, default=str))

    def broadcast(self, msg: dict) -> None:
        if self.mode == "gm":
            public = self.flt.event(msg)
            for p in self.players:
                if p.gm or public is not None:
                    self.send(p, msg if p.gm else public)
            return
        for p in self.players:
            self.send(p, msg)

    def watch(self, combat: Optional[dict], before: Optional[dict] = None) -> None:
        """Oyuncu süzgecini savaşın son durumuna göre yeniler."""
        if self.mode == "gm":
            self.flt = PlayerFilter(combat, before)

    def notice(self, text: str) -> None:
        self.broadcast({"type": "notice", "text": text})

    def drop(self, player: Player, q: asyncio.Queue) -> None:
        if player.queue is q:
            player.queue = None
            player.lost_at = _now()
            q.put_nowait(None)

    def snapshot(self, me: Player, db=None, save: Optional[GameSave] = None) -> dict:
        own = db is None
        db = db or SessionLocal()
        try:
            save = save or (db.get(GameSave, self.save_id) if self.save_id else None)
            camp = db.get(Campaign, self.campaign_id)
            players = []
            for p in self.players:
                ch = db.get(Character, p.character_id) if p.character_id else None
                c = ({"id": ch.id, "name": ch.name, "class": ch.char_class, "level": ch.level,
                      "hp": {"current": ch.hp_current, "max": ch.hp_max}} if ch else
                     {"id": None, "name": p.spec["name"], "class": p.spec["class"], "level": self.level()}
                     if p.spec else None)
                if c:
                    c["class_tr"] = classes_mod.class_name_tr(c["class"])
                players.append({"id": p.id, "name": p.name, "character": c, "ready": p.ready, "leader": p.leader,
                                "connected": p.connected, "free": not p.key, "gm": p.gm,
                                "submitted": p.character_id in self.inputs})
            prop = self.proposal and {
                "id": self.proposal["id"], "kind": self.proposal["kind"], "label": self.proposal["label"],
                "by": self.proposal["by_name"], "accepted": sorted(self.proposal["votes"]),
                "mine": me.character_id in self.proposal["votes"]}
            pool = []
            for e in loot.pool(save.world if save else {}):
                it = e["item"]
                pool.append({"id": e["id"], "name": it.get("name", "Eşya"), "rarity": it.get("rarity", "common"),
                             "text": items_mod.describe(it) or it.get("description", ""),
                             "eligible": me.character_id in e["eligible"],
                             "answer": e["answers"].get(str(me.character_id)),
                             "waiting": [p.name for p in self.players if p.character_id in e["eligible"]
                                         and str(p.character_id) not in e["answers"] and p.present]})
            extra = {"rolls": [{"id": r["id"], "label": r["label"] + (f" (ZK {r['dc']})" if r["show"] else "")}
                               for r in self.rolls if r["character_id"] == me.character_id]} if self.mode == "gm" else {}
            if me.gm and self.phase == "game":
                extra["desk"] = self.desk(db, save)
            return {"type": "room_state", "mode": self.mode, **extra,
                    "protocol": PROTOCOL, "code": self.code, "port": self.port, "phase": self.phase,
                    "resumed": self.resumed, "timer": self.timer, "you": me.id, "leader": me.leader,
                    "campaign": {"id": self.campaign_id, "title": camp.title if camp else ""}, "level": self.level(),
                    "players": players, "proposal": prop, "loot": pool, "narrating": self.narrating,
                    "waiting": self.waiting(save),
                    "seconds": max(0, round(self.deadline - _now())) if self.deadline is not None else None}
        finally:
            if own:
                db.close()

    def waiting(self, save: Optional[GameSave]) -> list[str]:
        """Şu an kimin hamlesi/kararı bekleniyor (oyuncu kimlikleri)."""
        if self.phase != "game" or save is None:
            return [p.id for p in self.players if not p.ready and p.key]
        cur = initiative.current_character(save.combat)
        if cur is not None:
            return [p.id for p in self.players if p.character_id == cur]
        gm = [self.gm.id] if self.gm else []
        if gm and ((save.combat or {}).get("in_combat") or self.narrating or save.status == "awaiting_choice"):
            return gm
        done = self.proposal["votes"] if self.proposal else self.inputs
        return [p.id for p in self.players if p.present and not p.gm and p.character_id not in done] or gm

    def level(self) -> int:
        lead = next((p for p in self.players if p.leader), None)
        if lead and lead.gm:
            return self.base_level
        return transfer.leader_level(lead.spec) if lead and lead.spec else 1

    def sync(self, state: bool = True) -> None:
        """Oda durumunu (ve oyun sürüyorsa her oyuncunun kendi oyun durumunu) yollar."""
        R = _routes()
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id) if self.save_id else None
            for p in self.players:
                if not p.connected:
                    continue
                self.send(p, self.snapshot(p, db, save))
                if state and self.phase == "game" and p.character_id:
                    self.send(p, {"type": "room_sync", "state": self.player_state(R, db, p, save)})
                elif state and self.phase == "game" and p.gm:
                    self.send(p, {"type": "room_sync", "state": gm_mod.state(db, save)})
            db.commit()
        finally:
            db.close()

    def player_state(self, R, db, p: Player, save: GameSave, history: bool = False) -> dict:
        st = R._full_state(db, db.get(Character, p.character_id), save)
        if not history:
            st.pop("history", None)
        return PlayerFilter(save.combat).state(st) if self.mode == "gm" else st

    # ── Oyunun başlaması ─────────────────────────────────────────────────
    def check_spec(self, spec: dict, level: int) -> dict:
        """Karakteri deneme olarak kurup geri alır; geçersizse ValueError."""
        db = SessionLocal()
        try:
            transfer.build(db, spec, level, self.campaign_id)
        finally:
            db.rollback()
            db.close()
        return {**spec, "name": transfer.clean_name(spec["name"])}

    def start(self) -> None:
        if self.phase != "lobby":
            raise TurnError("Oyun zaten başladı.")
        if not self.resumed:
            waiting = [p.name for p in self.players if not p.leader and not (p.ready and p.connected)]
            if waiting:
                raise TurnError("Hazır olması beklenenler: " + ", ".join(waiting))
            if self.mode == "gm" and not self.gm:
                raise TurnError("Bu odada GM yok; biri GM olarak katılmalı.")
            if all(p.gm for p in self.players):
                raise TurnError("En az bir oyuncu katılmalı.")
            db = SessionLocal()
            try:
                level, save = self.level(), None
                for p in sorted((x for x in self.players if not x.gm), key=lambda x: not x.leader):
                    ch = transfer.build(db, p.spec, level, self.campaign_id)
                    if save is None:
                        save = gsm.get_or_create_save(db, ch)
                        save.mode = "multiplayer"
                        if self.gm:
                            save.gm = gm_mod.new(self.gm.name, self.gm.key, self.gm.leader)
                    else:
                        party_mod.add_member(db, save, ch)
                    p.character_id = ch.id
                    self._store_seat(db, p)
                db.commit()
                self.save_id = save.id
            except Exception:
                db.rollback()
                for p in self.players:
                    p.character_id = None
                raise
            finally:
                db.close()
            for p in self.players:
                p.spec = None
        self.phase = "game"
        db = SessionLocal()
        try:
            intro = not db.get(GameSave, self.save_id).history
        finally:
            db.close()
        if intro:
            self.narrating = True
            self.jobs.put_nowait({"intro": True})
        self.touch()
        self.sync()

    def _store_gm(self) -> None:
        """GM koltuğunun sahibini kayda yazar (oda yeniden açılınca yeri durur)."""
        if self.save_id:
            _gm_field(name=self.gm.name, key=self.gm.key, leader=self.gm.leader)

    @staticmethod
    def _store_seat(db, p: Player) -> None:
        row = db.query(PartyMember).filter(PartyMember.character_id == p.character_id).first()
        row.player_name, row.player_key = p.name, p.key

    def late_join(self, p: Player) -> None:
        """Oyun sürerken katılan: grubun ortalama seviyesinde kurulur."""
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            if (save.combat or {}).get("in_combat"):
                raise TurnError("Grup şu an savaşta; savaş bitince katılabilirsin.")
            mems = party_mod.members(db, save)
            ch = transfer.build(db, p.spec, transfer.group_level(mems), save.campaign_id)
            party_mod.add_member(db, save, ch)
            p.character_id, p.spec = ch.id, None
            self._store_seat(db, p)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # ── Hamleler ─────────────────────────────────────────────────────────
    def act(self, p: Player, req: TurnRequest, step: bool) -> dict:
        if p.gm:
            raise TurnError("GM hamle yazmaz; anlatımı ve kararları GM masasından ver.")
        if self.phase != "game" or p.character_id is None:
            raise TurnError("Oyun henüz başlamadı.")
        cid = p.character_id
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            combat, status = save.combat or {}, save.status
            if status == "dead":
                raise TurnError("Grup düştü. Oda sahibi yeniden başlatabilir.")
            if status == "completed":
                raise TurnError("Kampanya bitti. Oda sahibi yeni macera seçebilir.")
            if self.mode == "gm" and (req.ending_choice or status == "awaiting_choice"):
                raise TurnError("Hikâyenin sonunu GM belirleyecek.")
            _, story = gsm.get_story_for(db, db.get(Character, cid))
            choice = None if combat.get("in_combat") else group_decision(story, save, req)
        finally:
            db.close()
        if combat.get("in_combat"):
            if initiative.active(combat):
                initiative.require_turn(combat, cid)
            if step and grid_combat.active(combat):
                return self._step(p, req)
            self.run({cid: req}, cid)
            return {"ok": True}
        if self.proposal:
            raise TurnError("Önce gruptaki öneriye cevap verin.")
        if status == "awaiting_choice" and not req.ending_choice:
            raise TurnError("Hikâyenin sonu grubun seçimini bekliyor.")
        if req.combat_action == "item":                 # iksir: anında, tur saymaz
            self.run({cid: req}, cid)
            return {"ok": True}
        if choice:
            if self.narrating:
                raise TurnError("Anlatıcı konuşuyor; bitince öner.")
            self.proposal = {"id": secrets.token_hex(4), "kind": choice[0], "label": choice[1], "req": req, "by": cid,
                             "by_name": p.name, "votes": {cid}}
            self.deadline = _now() + self.timer if self.timer and self.mode == "ai" else None
            if not self._settle_proposal():
                self.sync(state=False)
            return {"ok": True, "proposal": True}
        if not self.inputs and self.timer and self.mode == "ai":      # GM'li oyunda keşifte süreyi GM yönetir
            self.deadline = _now() + self.timer
        self.inputs[cid] = req
        if not self.try_resolve():
            self.sync(state=False)
        return {"ok": True}

    def withdraw(self, p: Player) -> None:
        self.inputs.pop(p.character_id, None)
        if not self.inputs and not self.proposal:
            self.deadline = None
        self.sync(state=False)

    def vote(self, p: Player, proposal_id: str, accept: bool) -> None:
        if not self.proposal or self.proposal["id"] != proposal_id:
            raise TurnError("Bu öneri artık geçerli değil.")
        if not accept:
            label, by = self.proposal["label"], self.proposal["by"]
            self.proposal, self.deadline = None, None
            self.notice(f"✋ {label}: {p.name} " + ("önerisini geri çekti." if by == p.character_id else "kabul etmedi."))
            if not self.try_resolve():
                self.sync(state=False)
            return
        self.proposal["votes"].add(p.character_id)
        if not self._settle_proposal():
            self.sync(state=False)

    def _settle_proposal(self) -> bool:
        if self.mode == "gm":                            # oylama tamamlansa da GM onaylar (resolve)
            return False
        pr = self.proposal
        if not pr or not self.present_chars() <= pr["votes"]:
            return False
        self.proposal, self.inputs, self.deadline = None, {}, None
        try:
            self.run({pr["by"]: pr["req"]}, pr["by"])
        except TurnError as e:
            self.notice(f"⚠ {e}")
            self.sync()
        return True

    def try_resolve(self, force: bool = False) -> bool:
        """Keşif turu: bağlı herkes yazdıysa (ya da süre dolduysa) birlikte işlenir."""
        if self.phase != "game" or self.narrating or self.proposal or not self.inputs or self.mode == "gm":
            return False
        if not force and not self.present_chars() <= set(self.inputs):
            return False
        inputs, self.inputs, self.deadline = self.inputs, {}, None
        try:
            self.run(inputs, next(iter(inputs)))
        except TurnError as e:
            self.notice(f"⚠ {e}")
            self.sync()
        return True

    def _step(self, p: Player, req: TurnRequest) -> dict:
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            ch = db.get(Character, p.character_id)
            before = save.combat
            out = combat_step(db, ch, save, req)
            if self.mode == "gm":
                gm_mod.remember(save)
            db.commit()
            out.pop("character")
            self.watch(save.combat, before)
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        self.broadcast({"type": "room_step", "character_id": p.character_id, "character_name": ch_name(p.character_id),
                        "player": p.id, **out})
        if out["end"]:                                   # sonuç belli: turu sunucu bitirir
            self.run({p.character_id: TurnRequest(action="", combat_action="end_turn")}, p.character_id)
        else:
            self.sync()
        return {"ok": True, **(self.flt.step(out) if self.mode == "gm" else out)}

    def run(self, inputs: dict[int, TurnRequest], actor_id: int, authority: Optional[GMAuthority] = None) -> None:
        """Turu işler, mekaniği hemen yayınlar, anlatımı sıraya koyar. TurnError: hiçbir şey değişmedi."""
        R = _routes()
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            actor = db.get(Character, actor_id)
            was_fight = bool((save.combat or {}).get("in_combat"))
            names = {cid: db.get(Character, cid).name for cid in inputs}
            before = save.combat
            plan = process_party_turn(db, save, inputs, actor=actor, authority=authority)
            if self.mode == "gm":
                gm_mod.remember(save)
                if authority:
                    gm_mod.note_rulings(save, authority)
            db.commit()
            self.watch(save.combat, before)
            state = R._full_state(db, actor, save)
            job = {"plan": plan, "state": state, "char_id": actor.id, "campaign_id": actor.campaign_id, "turn": save.turn,
                   "history_turn": plan.history_entry["turn"] if plan.history_entry else None,
                   "block": not (was_fight and (save.combat or {}).get("in_combat"))}
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        for cid, req in inputs.items():
            if (req.action or "").strip():
                self.broadcast({"type": "room_action", "character_id": cid, "character_name": names[cid],
                                "action": req.action.strip()})
        self.publish(plan, job)
        if not was_fight:
            self.inputs = {k: v for k, v in self.inputs.items() if not job["state"]["in_combat"] and k not in inputs}
        self.touch()
        self.sync()

    def publish(self, plan, job: dict) -> None:
        """Mekaniği hemen yayınlar, anlatımı sıraya koyar."""
        for ev in plan.pre_events:
            self.broadcast(ev)
        plan.pre_events = []
        if self.mode == "gm" and not job["block"]:       # savaş sürerken GM'den metin beklenmez; isterse anlatır (say)
            for ev in plan.post_events:
                self.broadcast(ev)
            return
        if job["block"]:
            self.narrating = True                        # keşifte bir sonraki tur anlatımı bekler
        self.jobs.put_nowait(job)

    # ── İnsan GM ────────────────────────────────────────────────
    def desk(self, db, save: GameSave) -> dict:
        """Yalnızca GM'e: bekleyen hamleler ve kodun önerileri, öneri, yazılması beklenen anlatım."""
        hints = gm_mod.suggestions(db, save, self.inputs) if self.inputs and not (save.combat or {}).get("in_combat") else {}
        moves = [{"character_id": cid, "name": ch_name(cid), "action": req.action or "(hamle)", "hint": hints.get(cid)}
                 for cid, req in self.inputs.items()]
        pr, locked = self.proposal, ""
        if pr and pr["kind"] == "travel":
            _, story = gsm.get_story_for(db, db.get(Character, pr["by"]))
            dest = pr["req"].travel_to or story_mod.match_exit(story, save.location_key, pr["req"].action or "")
            ok, why = story_mod.can_enter(story, dest, save.campaign_stage, save.met_npcs or [], save.visited or [],
                                          (save.gm or {}).get("open"))
            locked = "" if ok else why or "Bu yol kapalı."
        return {"moves": moves, "all_in": bool(self.inputs) and self.present_chars() <= set(self.inputs),
                "proposal": pr and {"kind": pr["kind"], "label": pr["label"], "by": pr["by_name"], "locked": locked,
                                    "all_in": self.present_chars() <= pr["votes"]},
                "ask": self.ask and {"id": self.ask["id"], "draft": self.ask["draft"], "ai": bool(self.ask["messages"])},
                "rolls": [{"id": r["id"], "name": ch_name(r["character_id"]), "label": r["label"], "dc": r["dc"]}
                          for r in self.rolls]}

    def resolve(self, orders: dict, encounter: str) -> None:
        """GM bekleyen hamleleri (ya da öneriyi) kararlarıyla işler."""
        if self.narrating:
            raise TurnError("Önce bekleyen anlatımı yayımla.")
        authority = GMAuthority(orders, encounter)
        if self.proposal:
            pr = self.proposal
            self.run({pr["by"]: pr["req"]}, pr["by"], authority)
            self.proposal, self.inputs = None, {}
        elif self.inputs:
            self.run(dict(self.inputs), next(iter(self.inputs)), authority)
        else:
            raise TurnError("Bekleyen hamle yok.")
        self.sync(state=False)

    def refuse(self) -> None:
        if not self.proposal:
            raise TurnError("Bekleyen öneri yok.")
        self.notice(f"✋ {self.proposal['label']}: GM şimdi olmaz dedi.")
        self.proposal = None
        self.sync(state=False)

    def operate(self, op: str, args: dict, force: bool) -> None:
        """GM müdahalesi (engine/gm.operate)."""
        R = _routes()
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            before, was_fight, place = save.combat, bool((save.combat or {}).get("in_combat")), save.location_key
            plan = gm_mod.operate(db, save, op, args, force)
            db.commit()
            self.watch(save.combat, before)
            lead = party_mod.members(db, save)[0]
            fight = bool((save.combat or {}).get("in_combat"))
            job = {"plan": plan, "state": R._full_state(db, lead, save), "char_id": lead.id, "campaign_id": lead.campaign_id,
                   "turn": save.turn, "history_turn": plan.history_entry["turn"] if plan.history_entry else None,
                   "block": bool(plan.fallback_text)}
            if (fight and not was_fight) or save.location_key != place or save.status == "completed":
                self.inputs, self.proposal = {}, None    # yazılan hamleler artık geçersiz
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        self.publish(plan, job)
        self.touch()
        self.sync()

    async def gm_text(self, req: NarrationRequest) -> str:
        """GM'in anlatımını bekler (HumanGMNarrator)."""
        fut = asyncio.get_running_loop().create_future()
        self.ask = {"id": secrets.token_hex(4), "draft": (req.fallback_text or "").replace("*", ""), "messages": req.messages, "future": fut}
        self.narrating = True
        self.sync(state=False)
        try:
            return await fut
        finally:
            self.ask = None

    def answer(self, ask_id: str, text: str) -> None:
        if not self.ask or self.ask["id"] != ask_id or self.ask["future"].done():
            raise TurnError("Bu anlatım artık beklenmiyor.")
        self.ask["future"].set_result(text)

    def say(self, text: str) -> None:
        """GM'in serbest anlatımı: istediği an, tur saymadan."""
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            save.history = (list(save.history or []) + [{
                "turn": save.turn or 0, "player_action": "", "dice_roll": None, "dm_response": text, "kind": "gm",
                "timestamp": datetime.now().isoformat()}])[-60:]
            db.commit()
        finally:
            db.close()
        self.broadcast({"type": "room_text", "text": text})

    def request_rolls(self, targets: list, stat: str, dc: int, label: str, show: bool) -> None:
        chars = {p.character_id for p in self.players if p.character_id}
        targets = [c for c in dict.fromkeys(targets or sorted(chars)) if c in chars]
        if not targets:
            raise TurnError("Zar atacak bir oyuncu seç.")
        label = " ".join(label.split())[:80] or f"{checks.STAT_TR[stat]} zarı"
        self.rolls = [r for r in self.rolls if r["character_id"] not in targets]
        self.rolls += [{"id": secrets.token_hex(4), "character_id": c, "stat": stat, "dc": dc, "label": label, "show": show}
                       for c in targets]
        self.notice("🎲 GM zar istiyor: " + label + " — " + ", ".join(ch_name(c) for c in targets))
        self.sync(state=False)

    def roll(self, p: Player, roll_id: str) -> None:
        r = next((x for x in self.rolls if x["id"] == roll_id and x["character_id"] == p.character_id), None)
        if r is None:
            raise TurnError("Bu zar artık beklenmiyor.")
        self.rolls.remove(r)
        db = SessionLocal()
        try:
            ev = gm_mod.roll_for(db, db.get(GameSave, self.save_id), p.character_id, r["stat"], r["dc"], r["label"])
            db.commit()
        finally:
            db.close()
        public = self.flt.event({**ev, "success": ev["success"] if r["show"] else None})
        for x in self.players:
            self.send(x, ev if x.gm else public)
        self.sync()

    async def draft(self) -> str:
        """Yapay zekâ taslağı: yalnızca GM'e gider; oda sahibinin anlatıcı ayarlarını kullanır."""
        db = SessionLocal()
        try:
            allowed = (db.get(GameSave, self.save_id).gm or {}).get("ai")
        finally:
            db.close()
        if not allowed:
            raise TurnError("Yapay zekâ taslağı kapalı; oda sahibi açabilir.")
        if not self.ask or not self.ask["messages"]:
            raise TurnError("Şu an taslak yazılacak bir anlatım yok.")
        if self.drafting:
            raise TurnError("Taslak zaten yazılıyor.")
        self.drafting, text = True, ""
        try:
            async for ev in _routes()._narrate_events(self.ask["messages"]):
                if ev["type"] == "_result" and ev["provider"] != "template":
                    text = ev["narration"]
        finally:
            self.drafting = False
        if not text:
            raise TurnError("Yapay zekâya ulaşılamadı; kodun taslağını kullanabilirsin.")
        return text

    def touch(self) -> None:
        """Savaşta sıra değiştiyse süre yeniden başlar."""
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            cur = initiative.current_character(save.combat)
            key = (cur, (save.combat or {}).get("round")) if cur is not None else None
        finally:
            db.close()
        if key != self.turn_key:
            self.turn_key = key
            self.deadline = _now() + self.timer if key and self.timer else None

    def auto_turn(self, cid: int, text: str) -> None:
        """Sırası gelen ama oynamayan üye: savunmaya geçer ve turu biter."""
        p = self.by_char(cid)
        self.notice(f"⏭ {ch_name(cid)}: {text}")
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            if grid_combat.active(save.combat):
                combat_step(db, db.get(Character, cid), save, TurnRequest(action="Savunmadayım", combat_action="dodge"))
                db.commit()
        except TurnError:
            db.rollback()                                # eylemini zaten harcamış
        finally:
            db.close()
        self.run({cid: TurnRequest(action="", combat_action="end_turn")}, p.character_id if p else cid)

    def skip(self) -> None:
        """Oda sahibi beklenenleri atlar."""
        cur = self._current()
        if cur is not None:
            self.auto_turn(cur, "sırası atlandı, savunmada")
        elif self.mode == "gm":
            raise TurnError("Keşifte hamleleri, savaşta düşmanları GM yürütür; atlanacak oyuncu yok.")
        elif self.proposal:
            self.expire_proposal()
        elif not self.try_resolve(force=True):
            raise TurnError("Anlatıcı konuşuyor." if self.narrating else "Henüz kimse hamle yazmadı.")

    def expire_proposal(self) -> None:
        self.notice(f"⌛ {self.proposal['label']}: herkes cevap vermedi, öneri düştü.")
        self.proposal, self.deadline = None, None
        if not self.try_resolve():
            self.sync(state=False)

    def _current(self) -> Optional[int]:
        if self.phase != "game":
            return None
        db = SessionLocal()
        try:
            return initiative.current_character(db.get(GameSave, self.save_id).combat)
        finally:
            db.close()

    # ── Ganimet ve alışveriş ─────────────────────────────────────────────
    def _party_op(self, fn) -> list[str]:
        """Grup kaydı ve üyelerin sözlükleri üzerinde işlem; ValueError → hiçbir şey yazılmaz."""
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            mems = party_mod.members(db, save)
            chars = {m.id: character_to_dict(m) for m in mems}
            world = dict(save.world or {})
            lines = fn(save, world, chars)
            save.world = world
            for m in mems:
                update_character_from_dict(db, m, chars[m.id])
            db.commit()
            return lines
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def settle_loot(self, p: Optional[Player] = None, loot_id: str = "", want: bool = False, force: bool = False) -> bool:
        def op(_save, world, chars):
            if p:
                loot.answer(world, loot_id, p.character_id, want)
            return [r["text"] for r in loot.settle(world, chars, self.present_chars(), force)]
        lines = self._party_op(op)
        for t in lines:
            self.notice(f"🎁 {t}")
        return bool(lines)

    def give(self, p: Player, to_id: int, item_index: Optional[int], gold: int) -> None:
        def op(save, _world, chars):
            if (save.combat or {}).get("in_combat"):
                raise ValueError("Savaşın ortasında eşya verilmez; iksiri arkadaşına içirebilirsin.")
            if to_id not in chars or to_id == p.character_id:
                raise ValueError("Böyle bir grup üyesi yok.")
            return [loot.give(chars[p.character_id], chars[to_id], item_index, gold)]
        for t in self._party_op(op):
            self.notice(f"🤝 {t}")
        self.sync()

    # ── Grup işlemleri (oda sahibi) ──────────────────────────────────────
    def revive(self) -> None:
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            if save.status != "dead":
                raise TurnError("Grup zaten hayatta.")
            mems = party_mod.members(db, save)
            info = gsm.revive(db, mems[0], save, mems)
            text = (f"Karanlığın içinden bir ses sizi geri çağırıyor. Gözlerinizi {info['location']} içinde açıyorsunuz; "
                    f"bedenleriniz ağrılı ama hayattasınız. ({info['lost_gold']} altın kayıp)")
            save.history = (list(save.history or []) + [{
                "turn": save.turn, "player_action": "[Yeniden doğuş]", "dice_roll": None, "dm_response": text,
                "kind": "revive", "timestamp": datetime.now().isoformat()}])[-60:]
            db.commit()
        finally:
            db.close()
        self.reset_turn()
        self.broadcast({"type": "room_text", "text": text})
        self.sync()

    def new_campaign(self, campaign_id: int) -> None:
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            if save.status != "completed":
                raise TurnError("Önce bu kampanyayı bitirmelisiniz.")
            camp = get_campaign(db, campaign_id)
            if not camp or not camp.is_template:
                raise TurnError("Böyle bir kampanya yok.")
            for m in party_mod.members(db, save):
                gsm.start_new_campaign(db, m, save, camp)
            if save.gm:
                save.gm = {**save.gm, "open": [], "log": []}
            db.commit()
            self.campaign_id = camp.id
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        self.reset_turn()
        self.narrating = True
        self.jobs.put_nowait({"intro": True})
        self.broadcast({"type": "room_reload"})
        self.sync()

    def reset_turn(self) -> None:
        self.inputs, self.proposal, self.deadline, self.turn_key = {}, None, None, None
        self.rolls = []

    def kick(self, player_id: str, remove: bool) -> None:
        p = next((x for x in self.players if x.id == player_id), None)
        if p is None or p.leader:
            raise TurnError("Bu oyuncu çıkarılamaz.")
        if remove and p.character_id:
            self._remove_character(p)
        self.send(p, {"type": "room_closed", "text": "Oda sahibi seni odadan çıkardı."})
        if p.queue is not None:
            self.drop(p, p.queue)
        p.key, p.ready, p.lost_at = "", False, -1e9
        if p.gm and self.phase == "game":                # GM koltuğu boşalır; davetle gelen biri alabilir
            self._store_gm()
        elif p.character_id is None or remove:
            self.players.remove(p)
        else:
            db = SessionLocal()
            try:
                self._store_seat(db, p)
                db.commit()
            finally:
                db.close()
        self.inputs.pop(p.character_id, None)
        self.notice(f"👋 {p.name} odadan çıkarıldı.")
        self.sync()

    def _remove_character(self, p: Player) -> None:
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            if (save.combat or {}).get("in_combat"):
                raise TurnError("Savaşın ortasında karakter gruptan çıkarılamaz.")
            ch = db.get(Character, p.character_id)
            party_mod.remove_member(db, ch)
            db.delete(ch)
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    # ── Arka plan ────────────────────────────────────────────────────────
    async def narrator(self) -> None:
        """Anlatımları sırayla üretir ve herkese akıtır."""
        while True:
            job = await self.jobs.get()
            try:
                if job.get("intro"):
                    await self._intro()
                else:
                    await self._narrate(job)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                print(f"[Oda] Anlatım hatası: {type(exc).__name__}: {exc}")
                self.broadcast({"type": "done", "kind": "error"})
            if self.jobs.empty():
                self.narrating = False
                if not self.guard(self.try_resolve):
                    self.sync()

    async def _narrate(self, job: dict) -> None:
        R = _routes()
        plan = job["plan"]
        if plan.messages is None and not plan.fallback_text:      # savaşta tur ortası: anlatım yok
            for ev in plan.post_events:
                self.broadcast(ev)
            return
        async for ev in R._plan_events(plan, job["state"], self.save_id, job["char_id"], job["campaign_id"], job["turn"],
                                       job["history_turn"], HumanGMNarrator(self.gm_text) if self.mode == "gm" else None):
            if ev["type"] == "done":
                ev = {k: v for k, v in ev.items() if k not in ("state", "combat", "character_hp", "experience")}
            self.broadcast(ev)

    async def _intro(self) -> None:
        R = _routes()
        db = SessionLocal()
        try:
            save = db.get(GameSave, self.save_id)
            mems = party_mod.members(db, save)
            ctx = R._intro_context(db, mems[0], save)
            if len(mems) > 1:
                ctx["summary"] += "\nBu bir gruptur; hepsini birlikte sahneye koy ve 'siz' diye seslen: " + "; ".join(
                    f"{m.name} ({m.race} {classes_mod.class_name_tr(m.char_class)})" for m in mems)
            db.commit()
        finally:
            db.close()
        text, options, used, provider = "", [], False, "template"
        msgs = llm_engine.build_intro_messages(ctx["char_dict"], ctx["world"], ctx["summary"], ctx["tone"])
        if self.mode == "gm":
            text, provider = await self.gm_text(NarrationRequest(msgs, ctx["fallback"])), "gm"
            if text:
                self.broadcast({"type": "token", "text": text})
        else:
            async for ev in R._narrate_events(msgs, temperature=0.9):
                if ev["type"] == "_result":
                    if ev["provider"] != "template":
                        text, options, used, provider = ev["narration"], ev["options"], True, ev["provider"]
                else:
                    self.broadcast(ev)
        if not used and self.mode == "ai":
            text = ctx["fallback"]
            self.broadcast({"type": "token", "text": text})
        db = SessionLocal()
        try:
            R._append_intro(db.get(GameSave, self.save_id), text, used)
            db.commit()
        finally:
            db.close()
        if options:
            self.broadcast({"type": "options", "options": options[:4]})
        self.broadcast({"type": "done", "kind": "intro", "llm_used": used, "llm_provider": provider})

    def guard(self, fn, *args) -> bool:
        try:
            return bool(fn(*args))
        except (TurnError, ValueError) as e:
            self.notice(f"⚠ {e}")
        except Exception as exc:
            print(f"[Oda] Hata: {type(exc).__name__}: {exc}")
        return False

    async def ticker(self) -> None:
        """Süreler ve kopan oyuncular."""
        before: set = set()
        while True:
            await asyncio.sleep(0.5)
            if self.phase != "game":
                continue
            if not any(p.connected for p in self.players):       # kimse yok: oyun durur
                if self.deadline is not None:
                    self.deadline += 0.5
                continue
            self.guard(self.tick)
            here = self.present_chars()
            if here != before:                                   # biri düştü/döndü: beklenenler değişti
                before = here
                self.guard(self.settle_loot)
                self.guard(self.sync)

    def tick(self) -> None:
        late = self.deadline is not None and _now() >= self.deadline
        cur = self._current()
        if cur is not None:
            p = self.by_char(cur)
            if p is None or not p.present:
                self.auto_turn(cur, "bağlantısı yok, savunmada")
            elif late:
                self.auto_turn(cur, "süresi doldu, savunmada")
        elif self.proposal:
            if not self._settle_proposal() and late:
                self.expire_proposal()
        else:
            self.try_resolve(force=late)

    # ── Kapı ─────────────────────────────────────────────────────────────
    async def open(self, host: str, port: int) -> None:
        sock = None
        for n in range(PORT_TRIES):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                s.bind((host, port + n if port else 0))
                sock = s
                break
            except OSError:
                s.close()
        if sock is None:
            raise ValueError(f"{port} ve sonrasındaki kapılar dolu; oda açılamadı.")
        self.port = sock.getsockname()[1]
        self.server = _Server(uvicorn.Config(gate, lifespan="off", log_level="warning", access_log=False,
                                             ws_max_size=64 * 1024, limit_concurrency=200, timeout_graceful_shutdown=2))
        self.tasks = [asyncio.create_task(self.server.serve(sockets=[sock])), asyncio.create_task(self.narrator()),
                      asyncio.create_task(self.ticker())]
        for _ in range(100):
            if self.server.started:
                return
            await asyncio.sleep(0.02)
        await self.close()
        raise ValueError("Oda kapısı açılamadı.")

    async def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        self.broadcast({"type": "room_closed", "text": "Oda kapandı. Oyun kaydedildi; oda sahibi yeniden açabilir."})
        await asyncio.sleep(0.2)
        for p in self.players:
            if p.queue is not None:
                self.drop(p, p.queue)
        if self.server:
            self.server.should_exit = True
        for t in self.tasks[1:]:
            t.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await asyncio.wait_for(self.tasks[0], 5)


class _Server(uvicorn.Server):
    @contextlib.contextmanager
    def capture_signals(self):              # Ctrl+C ana sunucunundur
        yield


def ch_name(cid: int) -> str:
    db = SessionLocal()
    try:
        ch = db.get(Character, cid)
        return ch.name if ch else "Oyuncu"
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────────
#  Kapı: jeton denetimi + izin listesi
# ──────────────────────────────────────────────────────────────────────────
ROOM: Optional[Room] = None
_fails: dict[str, deque] = {}


def room_save_id() -> Optional[int]:
    return ROOM.save_id if ROOM else None


def _blocked(ip: str) -> bool:
    q = _fails.get(ip)
    while q and _now() - q[0] > 60:
        q.popleft()
    if q is not None and not q:
        _fails.pop(ip, None)
    return bool(q) and len(q) >= MAX_FAILS


def _fail(ip: str) -> None:
    _fails.setdefault(ip, deque(maxlen=MAX_FAILS)).append(_now())


def _auth(ip: str, token: str) -> Player:
    """Jetonun oyuncusu; HTTPException 401/404/429."""
    if ROOM is None:
        raise HTTPException(status_code=404, detail="Oda kapalı")
    p = ROOM.by_token(token) if token else None
    if p is None:
        if _blocked(ip):
            raise HTTPException(status_code=429, detail="Çok fazla yanlış deneme; bir dakika bekle")
        _fail(ip)
        raise HTTPException(status_code=401, detail="Bu odada yerin yok; davet koduyla yeniden katıl")
    return p


def _bearer(headers: dict) -> str:
    value = headers.get("authorization", "")
    return value[7:].strip() if value.lower().startswith("bearer ") else ""


async def _reply(send, status: int, detail: str) -> None:
    body = json.dumps({"detail": detail}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


async def gate(scope, receive, send) -> None:
    """Oda kapısının ASGI uygulaması."""
    if scope["type"] == "websocket":
        await room_app(scope, receive, send)
        return
    if scope["type"] != "http":
        return
    body = b""
    while True:                                          # gövde üst sınırı (akış gerekmiyor)
        msg = await receive()
        if msg["type"] == "http.disconnect":
            return
        body += msg.get("body", b"")
        if len(body) > MAX_BODY:
            await _reply(send, 413, "İstek çok büyük")
            return
        if not msg.get("more_body"):
            break
    sent = False

    async def replay():
        nonlocal sent
        if sent:
            return await receive()
        sent = True
        return {"type": "http.request", "body": body, "more_body": False}

    path = scope["path"]
    if path.startswith("/room/") or path == "/room":
        await room_app(scope, replay, send)
        return
    if (scope["method"], path) not in ALLOWED:
        await _reply(send, 404, "Bulunamadı")
        return
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
    ip = (scope.get("client") or ("?",))[0]
    try:
        p = _auth(ip, _bearer(headers))
        if ROOM.phase != "game" or p.character_id is None:
            raise HTTPException(status_code=409, detail="Oyun henüz başlamadı")
    except HTTPException as e:
        await _reply(send, e.status_code, e.detail)
        return
    room, changed = ROOM, False

    async def watch(msg):
        nonlocal changed
        if msg["type"] == "http.response.start" and scope["method"] == "POST" and msg["status"] < 300:
            changed = True
        await (public if room.mode == "gm" else send)(msg)

    held: dict = {"start": None, "body": b""}

    async def public(msg):
        """İnsan GM'li oyunda cevap oyuncuya süzülerek gider."""
        if msg["type"] == "http.response.start":
            held["start"] = msg
            return
        held["body"] += msg.get("body", b"")
        if msg.get("more_body"):
            return
        head, out = held["start"], held["body"]
        if head["status"] < 300:
            db = SessionLocal()
            try:
                flt = PlayerFilter(db.get(GameSave, room.save_id).combat)
            finally:
                db.close()
            out = json.dumps(flt.response(path, json.loads(out or b"null")), ensure_ascii=False).encode()
        await send({**head, "headers": [(k, v) for k, v in head["headers"] if k.lower() != b"content-length"] +
                    [(b"content-length", str(len(out)).encode())]})
        await send({"type": "http.response.body", "body": out})

    # Kimlikleri istemci değil jeton belirler
    clean = [(k, v) for k, v in scope["headers"] if k.lower() not in (b"x-character-id", b"x-party-id")]
    inner = {**scope, "query_string": b"", "dnd_gate": True,
             "headers": clean + [(b"x-character-id", str(p.character_id).encode())]}
    await _routes().app(inner, replay, watch)
    if changed and ROOM is room:
        room.sync()                                      # can/seviye/ekipman değişikliğini herkes görür


# ──────────────────────────────────────────────────────────────────────────
#  /room/* — oyuncuların yüzü
# ──────────────────────────────────────────────────────────────────────────
room_app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)


def _ip(request: Request) -> str:
    return request.client.host if request.client else "?"


async def me(request: Request) -> Player:
    return _auth(_ip(request), _bearer({k.lower(): v for k, v in request.headers.items()}))


async def lead(p: Player = Depends(me)) -> Player:
    if not p.leader:
        raise HTTPException(status_code=403, detail="Bunu yalnızca oda sahibi yapabilir")
    return p


async def lead_or_gm(p: Player = Depends(me)) -> Player:
    if not (p.leader or p.gm):
        raise HTTPException(status_code=403, detail="Bunu yalnızca oda sahibi ya da GM yapabilir")
    return p


async def master(p: Player = Depends(me)) -> Player:
    if not p.gm:
        raise HTTPException(status_code=403, detail="Bunu yalnızca GM yapabilir")
    if ROOM.phase != "game":
        raise HTTPException(status_code=409, detail="Oyun henüz başlamadı")
    return p


@contextlib.contextmanager
def _errors():
    """Kural ihlalleri oyuncuya Türkçe mesajla döner."""
    try:
        yield
    except (TurnError, ValueError) as e:
        raise HTTPException(status_code=409, detail=str(e))


class CodeRequest(BaseModel):
    code: str = Field(max_length=20)
    protocol: int = 0


class JoinRequest(CodeRequest):
    name: str = Field(max_length=60)
    character: Optional[dict] = None
    seat: Optional[int] = None                           # boş koltuğu devral (karakter kimliği)
    role: Literal["player", "gm"] = "player"


class ReadyRequest(BaseModel):
    ready: bool


class VoteRequest(BaseModel):
    id: str
    accept: bool


class LootRequest(BaseModel):
    id: str
    want: bool


class GiveRequest(BaseModel):
    to: int
    item_index: Optional[int] = None
    gold: int = Field(default=0, ge=0)


class ChatRequest(BaseModel):
    text: str = Field(min_length=1, max_length=300)


class KickRequest(BaseModel):
    id: str
    remove: bool = False


class TimerRequest(BaseModel):
    timer: int


class CampaignRequest(BaseModel):
    campaign_id: int


def _check_code(request: Request, req: CodeRequest) -> Room:
    ip = _ip(request)
    if _blocked(ip):
        raise HTTPException(status_code=429, detail="Çok fazla yanlış deneme; bir dakika bekle")
    if ROOM is None or not hmac.compare_digest(req.code.strip().upper().encode(), ROOM.code.encode()):
        _fail(ip)
        raise HTTPException(status_code=403, detail="Oda kodu yanlış")
    if req.protocol != PROTOCOL:
        raise HTTPException(status_code=409, detail="Oyun sürümleriniz farklı; iki taraf da oyunu güncellemeli")
    return ROOM


@room_app.post("/room/peek")
async def peek(req: CodeRequest, request: Request):
    """Katılmadan önce: kampanya, grubun seviyesi, boş koltuklar."""
    room = _check_code(request, req)
    db = SessionLocal()
    try:
        camp = db.get(Campaign, room.campaign_id)
        seats = [{"character_id": p.character_id, "name": ch_name(p.character_id), "player": p.name}
                 for p in room.players if not p.key and p.character_id]
        level = room.level()
        if room.save_id:
            level = transfer.group_level(party_mod.members(db, db.get(GameSave, room.save_id)))
        return {"campaign": camp.title if camp else "", "level": level, "host": room.leader.name, "seats": seats,
                "players": [p.name for p in room.players if p.key], "phase": room.phase, "mode": room.mode,
                "gm": room.gm.name if room.gm and room.gm.key else None,
                "gm_free": room.mode == "gm" and not (room.gm and room.gm.key)}
    finally:
        db.close()


@room_app.post("/room/join")
async def join(req: JoinRequest, request: Request):
    room = _check_code(request, req)
    with _errors():
        name = transfer.clean_name(req.name, 24)
        if any(p.key and p.name.casefold() == name.casefold() for p in room.players):
            raise ValueError("Bu isim odada kullanılıyor; başka bir isim seç.")
        token = secrets.token_urlsafe(32)
        if req.role == "gm":
            p = room.gm
            if room.mode != "gm" or (p and p.key):
                raise ValueError("Bu odanın anlatıcısı yapay zekâ." if room.mode != "gm" else "Bu odanın GM'i var.")
            if p is None:
                p = Player(name=name, key="", gm=True)
                room.players.append(p)
            p.name, p.key, p.ready = name, _hash(token), True
            room._store_gm()
        elif req.seat is not None:
            p = room.by_char(req.seat)
            if p is None or p.key:
                raise ValueError("Bu koltuk boş değil.")
            p.name, p.key = name, _hash(token)
            db = SessionLocal()
            try:
                room._store_seat(db, p)
                db.commit()
            finally:
                db.close()
        else:
            if len([x for x in room.players if not x.gm]) >= party_mod.MAX_PARTY:
                raise ValueError(f"Oda dolu (en fazla {party_mod.MAX_PARTY} kişi).")
            if not isinstance(req.character, dict):
                raise ValueError("Bir karakter seç.")
            p = Player(name=name, key=_hash(token), spec=room.check_spec(req.character, room.level()))
            if room.save_id:
                room.late_join(p)
            room.players.append(p)
        p.lost_at = _now()
    room.notice(f"👋 {name} odaya katıldı.")
    room.sync()
    return {"token": token, "room": room.snapshot(p)}


@room_app.get("/room")
async def room_info(p: Player = Depends(me)):
    return ROOM.snapshot(p)


@room_app.get("/room/game")
async def room_game(p: Player = Depends(me)):
    """Oyun ekranı açılırken: geçmişle birlikte tam durum."""
    if ROOM.phase != "game" or not (p.character_id or p.gm):
        raise HTTPException(status_code=409, detail="Oyun henüz başlamadı")
    db = SessionLocal()
    try:
        if p.gm:
            save = db.get(GameSave, ROOM.save_id)
            return {**gm_mod.state(db, save), "history": (save.history or [])[-30:]}
        out = ROOM.player_state(_routes(), db, p, db.get(GameSave, ROOM.save_id), history=True)
        db.commit()
        return out
    finally:
        db.close()


@room_app.post("/room/ready")
async def ready(req: ReadyRequest, p: Player = Depends(me)):
    p.ready = req.ready
    ROOM.sync(state=False)
    return {"ok": True}


def _act_model():
    from api.routes import ActionRequest
    return ActionRequest


@room_app.post("/room/act")
async def act(request: Request, step: bool = False, p: Player = Depends(me)):
    R = _routes()
    try:
        req = _act_model().model_validate(await request.json())
    except ValueError:
        raise HTTPException(status_code=422, detail="Hamle okunamadı")
    treq = replace(R._turn_request(req), action=" ".join(req.action.split()))
    if R.is_empty_turn(treq):
        raise HTTPException(status_code=422, detail="Boş hamle")
    with _errors():
        return ROOM.act(p, treq, step)


@room_app.post("/room/withdraw")
async def withdraw(p: Player = Depends(me)):
    ROOM.withdraw(p)
    return {"ok": True}


@room_app.post("/room/vote")
async def vote(req: VoteRequest, p: Player = Depends(me)):
    with _errors():
        ROOM.vote(p, req.id, req.accept)
    return {"ok": True}


@room_app.post("/room/loot")
async def loot_answer(req: LootRequest, p: Player = Depends(me)):
    if not ROOM.save_id:
        raise HTTPException(status_code=409, detail="Oyun henüz başlamadı")
    with _errors():
        ROOM.settle_loot(p, req.id, req.want)
    ROOM.sync()
    return {"ok": True}


@room_app.post("/room/give")
async def give(req: GiveRequest, p: Player = Depends(me)):
    if ROOM.phase != "game":
        raise HTTPException(status_code=409, detail="Oyun henüz başlamadı")
    with _errors():
        ROOM.give(p, req.to, req.item_index, req.gold)
    return {"ok": True}


@room_app.post("/room/chat")
async def chat(req: ChatRequest, p: Player = Depends(me)):
    if len(p.chat) == p.chat.maxlen and _now() - p.chat[0] < 5:
        raise HTTPException(status_code=429, detail="Biraz yavaş :)")
    p.chat.append(_now())
    ROOM.broadcast({"type": "room_chat", "player": p.name, "player_id": p.id, "text": " ".join(req.text.split())})
    return {"ok": True}


@room_app.post("/room/leave")
async def leave(p: Player = Depends(me)):
    """Odadan ayrılma: oyun başladıysa yeri saklanır (aynı bilgisayardan geri dönebilir)."""
    room = ROOM
    if p.leader:
        raise HTTPException(status_code=409, detail="Oda sahibi ayrılamaz; odayı kapat")
    if p.queue is not None:
        room.drop(p, p.queue)
    p.lost_at = -1e9
    if p.character_id is None and not (p.gm and room.phase == "game"):
        room.players.remove(p)
    room.notice(f"👋 {p.name} ayrıldı.")
    room.sync()
    return {"ok": True}


@room_app.post("/room/start")
async def start(p: Player = Depends(lead)):
    with _errors():
        ROOM.start()
    return {"ok": True}


@room_app.post("/room/skip")
async def skip(p: Player = Depends(lead_or_gm)):
    with _errors():
        ROOM.skip()
    return {"ok": True}


@room_app.post("/room/timer")
async def set_timer(req: TimerRequest, p: Player = Depends(lead)):
    if req.timer not in TIMERS:
        raise HTTPException(status_code=422, detail="Geçersiz süre")
    ROOM.timer = req.timer
    ROOM.turn_key = None
    ROOM.deadline = _now() + req.timer if req.timer and ROOM.mode == "ai" and (ROOM.inputs or ROOM.proposal) else None
    if ROOM.phase == "game":
        ROOM.touch() if ROOM._current() is not None else None
    ROOM.sync(state=False)
    return {"ok": True}


@room_app.post("/room/kick")
async def kick(req: KickRequest, p: Player = Depends(lead)):
    with _errors():
        ROOM.kick(req.id, req.remove)
    return {"ok": True}


@room_app.post("/room/loot-close")
async def loot_close(p: Player = Depends(lead_or_gm)):
    """Cevap vermeyenleri geçmiş sayar."""
    if ROOM.save_id:
        ROOM.settle_loot(force=True)
        ROOM.sync()
    return {"ok": True}


@room_app.post("/room/revive")
async def revive(p: Player = Depends(lead_or_gm)):
    with _errors():
        ROOM.revive()
    return {"ok": True}


@room_app.post("/room/new-campaign")
async def new_campaign(req: CampaignRequest, p: Player = Depends(lead_or_gm)):
    with _errors():
        ROOM.new_campaign(req.campaign_id)
    return {"ok": True}


# ── /room/gm/* — yalnızca GM ─────────────────────────────────────────────
class OpRequest(BaseModel):
    op: str = Field(max_length=40)
    args: dict = Field(default_factory=dict)
    force: bool = False


class Order(BaseModel):
    character_id: int
    mode: str = "code"
    stat: Literal["STR", "DEX", "CON", "INT", "WIS", "CHA"] = "WIS"
    dc: int = Field(default=12, ge=1, le=40)


class ResolveRequest(BaseModel):
    orders: list[Order] = Field(default_factory=list, max_length=10)
    encounter: Literal["code", "none", "force"] = "code"


class TextRequest(BaseModel):
    text: str = Field(default="", max_length=6000)
    id: str = ""


class RollRequest(BaseModel):
    targets: list[int] = Field(default_factory=list, max_length=10)
    stat: Literal["STR", "DEX", "CON", "INT", "WIS", "CHA"] = "WIS"
    dc: int = Field(default=12, ge=1, le=40)
    label: str = Field(default="", max_length=120)
    show: bool = True


class DiceRequest(BaseModel):
    dice: str = Field(default="1d20", max_length=12)


class NotesRequest(BaseModel):
    notes: str = Field(default="", max_length=gm_mod.NOTES_MAX)


class FlagRequest(BaseModel):
    on: bool


class IdRequest(BaseModel):
    id: str = Field(max_length=20)


def _gm_field(**fields) -> None:
    db = SessionLocal()
    try:
        save = db.get(GameSave, ROOM.save_id)
        save.gm = {**(save.gm or gm_mod.new()), **fields}
        db.commit()
    finally:
        db.close()


@room_app.get("/room/gm/story")
async def gm_story(p: Player = Depends(master)):
    """Hikâye dosyasının tamamı (sırlar dahil), canavar ve eşya kataloğu."""
    db = SessionLocal()
    try:
        return {"story": gm_mod.digest(db, db.get(GameSave, ROOM.save_id)), "catalog": gm_mod.catalog(db)}
    finally:
        db.close()


@room_app.post("/room/gm/op")
async def gm_op(req: OpRequest, p: Player = Depends(master)):
    """Müdahale. Kod itiraz ederse {"warn"} döner; GM ısrar ederse aynı istek force=true ile gelir."""
    with _errors():
        try:
            ROOM.operate(req.op, req.args, req.force)
        except gm_mod.GMWarning as w:
            return {"ok": False, "warn": str(w)}
    return {"ok": True}


@room_app.post("/room/gm/resolve")
async def gm_resolve(req: ResolveRequest, p: Player = Depends(master)):
    if any(o.mode not in GM_MODES for o in req.orders):
        raise HTTPException(status_code=422, detail="Geçersiz karar")
    with _errors():
        ROOM.resolve({o.character_id: {"mode": o.mode, "stat": o.stat, "dc": o.dc} for o in req.orders}, req.encounter)
    return {"ok": True}


@room_app.post("/room/gm/refuse")
async def gm_refuse(p: Player = Depends(master)):
    with _errors():
        ROOM.refuse()
    return {"ok": True}


@room_app.post("/room/gm/narrate")
async def gm_narrate(req: TextRequest, p: Player = Depends(master)):
    """Beklenen anlatımı yayımlar (boş metin: anlatımsız devam)."""
    with _errors():
        ROOM.answer(req.id, req.text.strip())
    return {"ok": True}


@room_app.post("/room/gm/say")
async def gm_say(req: TextRequest, p: Player = Depends(master)):
    if not req.text.strip():
        raise HTTPException(status_code=422, detail="Boş metin")
    ROOM.say(req.text.strip())
    return {"ok": True}


@room_app.post("/room/gm/draft")
async def gm_draft(p: Player = Depends(master)):
    with _errors():
        return {"text": await ROOM.draft()}


@room_app.post("/room/gm/ask-roll")
async def gm_ask_roll(req: RollRequest, p: Player = Depends(master)):
    with _errors():
        ROOM.request_rolls(req.targets, req.stat, req.dc, req.label, req.show)
    return {"ok": True}


@room_app.post("/room/gm/cancel-rolls")
async def gm_cancel_rolls(p: Player = Depends(master)):
    ROOM.rolls = []
    ROOM.sync(state=False)
    return {"ok": True}


@room_app.post("/room/gm/secret-roll")
async def gm_secret_roll(req: DiceRequest, p: Player = Depends(master)):
    """Gizli zar: sonuç yalnızca GM'e döner."""
    from engine.abilities import roll
    with _errors():
        expr = gm_mod.check_dice(req.dice)
    return {"dice": expr, "total": roll(expr)}


@room_app.post("/room/gm/notes")
async def gm_notes(req: NotesRequest, p: Player = Depends(master)):
    _gm_field(notes=req.notes)
    return {"ok": True}


@room_app.post("/room/gm-ai")
async def gm_ai(req: FlagRequest, p: Player = Depends(lead)):
    """Yapay zekâ taslağını açar/kapatır: anahtar ve maliyet oda sahibinindir, karar da onun."""
    if ROOM.mode != "gm" or ROOM.phase != "game":
        raise HTTPException(status_code=409, detail="Bu oyunda insan GM yok ya da oyun başlamadı")
    _gm_field(ai=req.on)
    ROOM.notice("Yapay zekâ taslağı GM için " + ("açıldı." if req.on else "kapatıldı."))
    ROOM.sync()
    return {"ok": True}


@room_app.post("/room/roll")
async def player_roll(req: IdRequest, p: Player = Depends(me)):
    """GM'in istediği zarı atar."""
    with _errors():
        ROOM.roll(p, req.id)
    return {"ok": True}


@room_app.websocket("/room/ws")
async def room_ws(ws: WebSocket):
    """İlk mesaj {"token": "..."}; sonra sunucu yayınlar. İstemcinin öteki mesajları yok sayılır."""
    await ws.accept()
    ip = ws.client.host if ws.client else "?"
    try:
        first = json.loads(await asyncio.wait_for(ws.receive_text(), 10))
        p = _auth(ip, str(first.get("token", "")) if isinstance(first, dict) else "")
    except HTTPException as e:
        with contextlib.suppress(Exception):
            await ws.send_text(json.dumps({"type": "room_denied", "text": e.detail}, ensure_ascii=False))
            await ws.close(4401)
        return
    except Exception:
        with contextlib.suppress(Exception):
            await ws.close(4400)
        return
    room = ROOM
    if p.queue is not None:                              # aynı oyuncunun eski bağlantısı
        room.drop(p, p.queue)
    q: asyncio.Queue = asyncio.Queue()
    back = p.lost_at > -1e9 and room.phase == "game"
    p.queue = q
    room.sync()
    if back:
        room.notice(f"🔌 {p.name} bağlandı.")

    async def pump():
        while (msg := await q.get()) is not None:
            await ws.send_text(msg)
        await ws.close()

    async def listen():
        while True:
            await ws.receive_text()
    tasks = [asyncio.create_task(pump()), asyncio.create_task(listen())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for t in tasks:
            t.cancel()
        for t in tasks:
            with contextlib.suppress(Exception, asyncio.CancelledError, WebSocketDisconnect):
                await t
        if p.queue is q:
            p.queue, p.lost_at = None, _now()
            if not room.closed:
                room.notice(f"🔌 {p.name} koptu; yeri saklanıyor.")
                room.sync(state=False)


# ──────────────────────────────────────────────────────────────────────────
#  /multiplayer/* — yalnızca bu bilgisayar (ana uygulama, 127.0.0.1)
# ──────────────────────────────────────────────────────────────────────────
router = APIRouter(prefix="/multiplayer")


class OpenRequest(BaseModel):
    name: str = Field(max_length=60)
    campaign_id: Optional[int] = None
    character: Optional[dict] = None
    save_id: Optional[int] = None
    timer: int = 0
    port: int = Field(default=PORT, ge=0, le=65000)
    host: str = "0.0.0.0"
    mode: Literal["ai", "gm"] = "ai"                     # anlatıcı: yapay zekâ | insan GM
    role: Literal["player", "gm"] = "player"             # oda sahibinin rolü
    level: int = Field(default=1, ge=1, le=10)           # oda sahibi GM ise grubun başlangıç seviyesi


class SaveRequest(BaseModel):
    save_id: int


class ExportRequest(BaseModel):
    character_id: int


def addresses() -> list[dict]:
    """Bu bilgisayarın arkadaşlara verilebilecek IPv4 adresleri."""
    found: list[str] = []
    with contextlib.suppress(OSError):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.0.2.1", 9))                      # paket gönderilmez; çıkış arayüzünü öğrenir
        found.append(s.getsockname()[0])
        s.close()
    with contextlib.suppress(OSError):
        found += [a[4][0] for a in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)]
    out = []
    for ip in dict.fromkeys(found):
        a, b = (int(x) for x in ip.split(".")[:2])
        if a == 127 or (a, b) == (169, 254):
            continue
        kind = "tailscale" if a == 100 and 64 <= b < 128 else "hamachi" if a == 25 else "lan"
        out.append({"ip": ip, "kind": kind, "label": {"tailscale": "Tailscale (uzaktan)", "hamachi": "Hamachi (uzaktan)"}.get(
            kind, "Aynı ağ / Wi-Fi")})
    return out


@router.get("/status")
async def status():
    if ROOM is None:
        return {"open": False, "protocol": PROTOCOL}
    return {"open": True, "protocol": PROTOCOL, "code": ROOM.code, "port": ROOM.port, "phase": ROOM.phase,
            "save_id": ROOM.save_id, "addresses": addresses()}


@router.post("/open")
async def open_room(req: OpenRequest):
    """Oda kurar. save_id → kayıtlı çok oyunculu oyun; yoksa campaign_id + character ile yeni oyun."""
    global ROOM
    if ROOM is not None:
        raise HTTPException(status_code=409, detail="Zaten açık bir odan var")
    if req.timer not in TIMERS:
        raise HTTPException(status_code=422, detail="Geçersiz süre")
    token = secrets.token_urlsafe(32)
    with _errors():
        name = transfer.clean_name(req.name, 24)
        db = SessionLocal()
        try:
            if req.save_id is not None:
                save = db.get(GameSave, req.save_id)
                if save is None or save.mode != "multiplayer":
                    raise ValueError("Böyle bir çok oyunculu kayıt yok.")
                room = Room(save.campaign_id, req.timer, save.id, mode="gm" if save.gm else "ai")
                gm_hosts = bool(save.gm and save.gm.get("leader"))
                if save.gm:
                    room.players.append(Player(name=name if gm_hosts else save.gm.get("name") or "GM", gm=True, ready=True,
                                               leader=gm_hosts, key=_hash(token) if gm_hosts else save.gm.get("key") or ""))
                    if gm_hosts:
                        save.gm = {**save.gm, "name": name, "key": _hash(token)}
                    room.watch(save.combat)
                for m in db.query(PartyMember).filter(PartyMember.save_id == save.id).order_by(PartyMember.seat):
                    boss = m.character_id == save.character_id and not gm_hosts
                    p = Player(name=name if boss else m.player_name or "Oyuncu", leader=boss,
                               key=_hash(token) if boss else m.player_key or "", character_id=m.character_id)
                    room.players.append(p)
                    if boss:
                        Room._store_seat(db, p)
                db.commit()
            else:
                camp = get_campaign(db, req.campaign_id) if req.campaign_id else None
                if not camp or not camp.is_template:
                    raise ValueError("Bir kampanya seç.")
                as_gm = req.mode == "gm" and req.role == "gm"
                if not as_gm and not isinstance(req.character, dict):
                    raise ValueError("Bir karakter seç.")
                room = Room(camp.id, req.timer, mode=req.mode, base_level=req.level)
                level = req.level if as_gm else transfer.leader_level(req.character)
        finally:
            db.close()
        if req.save_id is None:
            room.players.append(Player(name=name, key=_hash(token), leader=True, ready=True,
                                       gm=as_gm, spec=None if as_gm else room.check_spec(req.character, level)))
        ROOM = room
        try:
            await room.open(req.host, req.port)
        except BaseException:
            ROOM = None
            raise
    return {"token": token, "code": room.code, "port": room.port, "addresses": addresses()}


async def close_current() -> None:
    global ROOM
    room, ROOM = ROOM, None
    if room is not None:
        await room.close()


@router.post("/close")
async def close_room():
    await close_current()
    return {"ok": True}


@router.get("/saves")
async def saves():
    """Devam edilebilecek çok oyunculu oyunlar."""
    db = SessionLocal()
    try:
        out = []
        for s in db.query(GameSave).filter(GameSave.mode == "multiplayer").order_by(GameSave.updated_at.desc()):
            camp = db.get(Campaign, s.campaign_id)
            out.append({"id": s.id, "campaign": camp.title if camp else "", "stage": s.campaign_stage, "status": s.status,
                        "location": (s.world or {}).get("current_location", ""), "turn": s.turn,
                        "gm": (s.gm.get("name") or "GM") if s.gm else None, "gm_hosts": bool(s.gm and s.gm.get("leader")),
                        "updated": s.updated_at.isoformat() if s.updated_at else None,
                        "members": [f"{c.name} ({classes_mod.class_name_tr(c.char_class)} {c.level})"
                                    for c in party_mod.members(db, s)]})
        return {"saves": out}
    finally:
        db.close()


@router.post("/delete-save")
async def delete_save(req: SaveRequest):
    """Çok oyunculu oyunu ve içindeki karakter kopyalarını kalıcı siler (arayüz önce onay ister)."""
    if req.save_id == room_save_id():
        raise HTTPException(status_code=409, detail="Bu oyunun odası açık; önce odayı kapat")
    db = SessionLocal()
    try:
        save = db.get(GameSave, req.save_id)
        if save is None or save.mode != "multiplayer":
            raise HTTPException(status_code=404, detail="Böyle bir çok oyunculu kayıt yok")
        chars = party_mod.members(db, save)
        db.query(PartyMember).filter(PartyMember.save_id == save.id).delete()
        db.delete(save)
        db.flush()
        for c in chars:
            db.delete(c)
        db.commit()
        return {"ok": True}
    finally:
        db.close()


@router.post("/export-character")
async def export_character(req: ExportRequest):
    """Bu bilgisayardaki bir karakterin odaya götürülecek kopyası (özgün karakter değişmez)."""
    db = SessionLocal()
    try:
        ch = db.get(Character, req.character_id)
        if ch is None:
            raise HTTPException(status_code=404, detail="Böyle bir karakter yok")
        from engine.game_service import ensure_migrated
        ensure_migrated(db, ch)
        db.commit()
        return {"character": transfer.export(ch)}
    finally:
        db.close()
