"""
FastAPI Routes — Kalıcı oyun durumu + Hikâye motoru + Sonlu kampanyalar

Mimari:
- Her karakterin oyun durumu (dünya, geçmiş, savaş, aşama) DB'deki game_saves tablosunda
- Tur mantığı engine/turn.py'de (process_party_turn → TurnPlan; tek karakter = 1 kişilik grup)
- Konum, aşama ve boss akışı engine/story.py'de
- LLM yanıtı JSON'dur; NarrationExtractor ile oyuncuya sadece anlatım akar
- SSE olay biçimi eski arayüzlerle uyumludur; yeni olaylar eklenmiştir
"""
import sys
import json
import asyncio
import contextvars
from urllib.parse import parse_qs
from pathlib import Path
from datetime import datetime
from typing import Annotated, Optional

sys.path.insert(0, str(Path(__file__).parent.parent))

from fastapi import FastAPI, HTTPException, Depends
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session
from sqlalchemy import desc
from contextlib import asynccontextmanager

# DB
from database.session import get_db, init_db, SessionLocal
from database.models import Character, Campaign, Monster, GameSave, PartyMember

# Engine
from engine.game_service import (
    create_character, get_active_character, character_to_dict,
    get_campaigns, get_campaign, get_campaign_context,
    set_character_flag, RACE_BONUSES,
)
from engine.memory_service import MemoryService
from engine.version import VERSION
from engine.state_manager import ORIGINS, CLASS_SKILLS
from engine.dice import DiceRoller
from engine import mock_dm
from engine import llm as llm_engine
from engine.llm_cloud import CloudLLMError
from engine.llm_router import get_router, MODES as LLM_MODES
from engine import game_state as gsm
from engine import story as story_mod
from engine import battle_maps, grid_combat, story_library, story_loader
from engine import shop as shop_mod
from engine import items as items_mod
from engine import checks
from engine import options as options_mod
from engine import party as party_mod
from engine.narrator import LLMNarrator, NarrationRequest, Narrator
from engine.turn import TurnRequest, TurnError, TurnPlan, combat_step, process_party_turn
from engine import initiative
from engine import classes as classes_mod
from engine import progression as prog
from engine import spells as spells_mod
from engine.game_service import ensure_migrated, update_character_from_dict

dice = DiceRoller()

from api import multiplayer                 # oda (ayrı kapı, /room/*) ve /multiplayer/*

SUMMARY_EVERY_N_TURNS = 5


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db(seed=True)
    yield
    await multiplayer.close_current()


# ──────────────────────────────────────────────────────────────────────────
#  Uygulama Kurulumu
# ──────────────────────────────────────────────────────────────────────────
app = FastAPI(
    title="Dungeon Master AI — RPG Engine",
    description="LLM destekli D&D tarzı RPG oyun motoru",
    version=VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",   # başka siteler yerel API'yi kullanamaz
    allow_methods=["*"],
    allow_headers=["*"],
)

# grup (party) ve karakter seçimi. İstemci isteğe bağlı olarak ?party_id=&character_id= sorgu
# parametreleri ya da X-Party-Id / X-Character-Id başlıkları gönderir; gelmezse aktif karakter ve onun grubu
# kullanılır (tek oyunculu istemci bugünkü gibi çalışır). Sunucu yetkilidir: istemci yalnızca niyet bildirir.
_REQ_IDS: contextvars.ContextVar = contextvars.ContextVar("dnd_req_ids", default={})


class _PartyIdsMiddleware:
    def __init__(self, asgi_app):
        self.app = asgi_app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        ids: dict = {"gate": bool(scope.get("dnd_gate"))}        # yalnızca oda kapısı koyar (istemci koyamaz)
        query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers") or []}
        for key, hdr in (("character_id", "x-character-id"), ("party_id", "x-party-id")):
            val = (query.get(key) or [headers.get(hdr, "")])[0]
            if val and val.isdigit():
                ids[key] = int(val)
        token = _REQ_IDS.set(ids)
        try:
            await self.app(scope, receive, send)
        finally:
            _REQ_IDS.reset(token)


app.add_middleware(_PartyIdsMiddleware)
app.include_router(multiplayer.router)

FRONTEND_DIR = Path(__file__).parent.parent / "frontend" / "static"
if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False, default=str)}\n\n"


def _load_active(db: Session, character_id: Optional[int] = None,
                 party_id: Optional[int] = None) -> tuple[Character, GameSave]:
    """İsteğin karakteri ve grubu: verilen kimlikler (gövde, sorgu ya da başlık), yoksa aktif karakter."""
    ids = _REQ_IDS.get()
    cid = character_id or ids.get("character_id")
    pid = party_id or ids.get("party_id")
    character = db.get(Character, cid) if cid else get_active_character(db)
    if not character:
        raise HTTPException(status_code=404, detail="Önce karakter oluştur")
    ensure_migrated(db, character)          # eski kayıtlar: sınıf verisi seviyesine göre kurulur
    save = gsm.get_or_create_save(db, character)
    if pid is not None and save.id != pid:
        raise HTTPException(status_code=409, detail="Bu karakter bu grupta değil")
    if save.id == multiplayer.room_save_id() and not ids.get("gate"):
        raise HTTPException(status_code=409, detail="Bu oyun şu an açık odada oynanıyor")
    return character, save


def _state(db: Session, character: Character, save: GameSave, char_dict: Optional[dict] = None) -> dict:
    return gsm.build_state_payload(db, character, save, char_dict or character_to_dict(character))


# ──────────────────────────────────────────────────────────────────────────
#  Request Modelleri
# ──────────────────────────────────────────────────────────────────────────
class CharacterCreateRequest(BaseModel):
    name:            str = Field(..., min_length=1, max_length=40)
    race:            str
    character_class: str = Field(..., alias="class")
    stats:           dict[str, int]
    origin:          Optional[str] = "wanderer"
    campaign_id:     Optional[int] = None
    spells:          Optional[dict] = None   # Büyücü/Rahip: {"cantrips": [...], "spellbook": [...]} (yoksa öneri)
    model_config = {"populate_by_name": True}


class LevelChoiceRequest(BaseModel):
    choice_id: str
    selection: object                       # [seçenek kimlikleri] ya da ASI için {"STR": 2}


class PrepareRequest(BaseModel):
    spells: list[str]


class NewCampaignRequest(BaseModel):
    campaign_id: int


class RollStatsRequest(BaseModel):
    character_class: str = Field(..., alias="class")
    race:            str
    model_config = {"populate_by_name": True}


class ActionRequest(BaseModel):
    action:        str = Field(default="", max_length=300)
    combat_action: Optional[str] = None   # attack | skill | item | scroll | flee; haritada: move | dash | disengage | dodge | end_turn
    target_id:     Optional[str] = None
    item_index:    Optional[int] = None
    skill_id:      Optional[str] = None
    travel_to:     Optional[str] = None   # konum anahtarı
    talk_to:       Optional[str] = None   # NPC anahtarı
    rest:          bool = False
    ending_choice: Optional[str] = None
    session_id:    Optional[str] = None
    cast_level:    int = Field(default=0, ge=0, le=9)     # büyüyü daha yüksek seviyeden yap
    smite_level:   int = Field(default=0, ge=0, le=5)     # Paladin İlahi Çarpı (isabet ederse)
    scroll_index:  Optional[int] = None                   # envanterdeki parşömeni oku
    roll_check:    bool = False                           # DM'in istediği bekleyen zarı at
    move_to:       Optional[list[int]] = Field(default=None, min_length=2, max_length=2)   # harita karesi [x, y]
    aim:           Optional[list[int]] = Field(default=None, min_length=2, max_length=2)   # nişan karesi [x, y]
    party_id:      Optional[int] = None                   # grup (oturum); boşsa aktif karakterin grubu
    character_id:  Optional[int] = None                   # hamleyi yapan karakter; boşsa aktif karakter


class CombatStartRequest(BaseModel):
    enemy_type: Optional[str] = None
    count:      int = Field(default=2, ge=1, le=4)


class LocationUpdateRequest(BaseModel):
    location:    str
    time_of_day: Optional[str] = None
    weather:     Optional[str] = None


class FlagRequest(BaseModel):
    flag_key:   str
    flag_value: str = "true"


class ShopRequest(BaseModel):
    item:  str = "potion"          # "potion" ya da katalog kimliği (GET /shop → items[].id)
    count: int = Field(default=1, ge=1, le=5)


class InventoryIndexRequest(BaseModel):
    item_index: int = Field(ge=0)


class UnequipRequest(BaseModel):
    slot:  str                                 # weapon | armor | shield | accessory
    index: int = Field(default=0, ge=0)        # takı yuvası sırası


class ItemPowerRequest(BaseModel):
    index: int = Field(ge=0)                   # equipment.accessories sırası


# ──────────────────────────────────────────────────────────────────────────
#  Sayfalar
# ──────────────────────────────────────────────────────────────────────────
@app.get("/", include_in_schema=False)
async def index():
    page = FRONTEND_DIR / "index.html"
    if not page.exists():
        raise HTTPException(status_code=404, detail="Frontend bulunamadı")
    return FileResponse(str(page))


@app.get("/game", include_in_schema=False)
async def game_page():
    page = FRONTEND_DIR / "game.html"
    if not page.exists():
        return FileResponse(str(FRONTEND_DIR / "index.html"))
    return FileResponse(str(page))


# ──────────────────────────────────────────────────────────────────────────
#  Meta API
# ──────────────────────────────────────────────────────────────────────────
@app.get("/health")
async def health(db: Session = Depends(get_db)):
    char = get_active_character(db)
    save = db.query(GameSave).filter(GameSave.character_id == char.id).first() if char else None
    return {
        "status":         "ok",
        "version":        app.version,
        "db_ready":       True,
        "has_character":  char is not None,
        "character_name": char.name if char else None,
        "save_status":    save.status if save else None,
    }


@app.get("/llm/status")
async def llm_status(refresh: bool = False):
    """Aktif mod/sağlayıcı ve her sağlayıcının durumu. Eski alanlar (alive, model_ready, model)
    yerel Ollama'yı anlatır (HTML arayüzü/CLI uyumu). API anahtarı asla döndürülmez (sadece maskeli)."""
    st = await get_router().status(force=refresh)
    return {
        **st,
        "alive":       st["local"]["alive"],
        "model_ready": st["local"]["model_ready"],
        "model":       st["local"]["model"],
    }


class LLMModeRequest(BaseModel):
    mode: str


class LLMKeyRequest(BaseModel):
    api_key: str = ""


class SettingsRequest(BaseModel):
    difficulty:       Optional[str] = None      # easy | normal | hard
    narration_length: Optional[str] = None      # short | long
    local_model:      Optional[str] = None      # gemma3:12b | gemma3:4b
    sound:            Optional[bool] = None     # ses efektleri
    show_options:     Optional[bool] = None     # hazır seçenekleri göster
    grid_combat:      Optional[bool] = None     # savaşlar kareli haritada


def _settings_view() -> dict:
    from engine import user_settings
    from engine.llm_router import LOCAL_MODELS, NARRATION_LENGTHS
    r = get_router().settings()
    return {
        "difficulty": user_settings.load()["difficulty"],
        "sound": user_settings.load()["sound"],
        "show_options": user_settings.load()["show_options"],
        "grid_combat": user_settings.load()["grid_combat"],
        "difficulties": [{"id": k, "label": v["label"], "desc": v["desc"]}
                         for k, v in user_settings.DIFFICULTIES.items()],
        "narration_length": r.get("narration_length", "long"),
        "narration_lengths": [{"id": k, "label": v} for k, v in NARRATION_LENGTHS.items()],
        "local_model": r["local_model"],
        "local_models": [{"id": k, "label": v} for k, v in LOCAL_MODELS.items()],
    }


@app.get("/settings")
async def get_settings():
    """Ayarlar ekranı: zorluk, anlatım uzunluğu, yerel model. LLM modu/anahtarı /llm/* uçlarında."""
    return _settings_view()


@app.post("/settings")
async def set_settings(req: SettingsRequest):
    """Verilen alanları kaydeder (kullanıcı ayar dosyalarına; config.json değişmez). Zorluk yeni savaşlarda geçerli."""
    from engine import user_settings
    try:
        if any(v is not None for v in (req.difficulty, req.sound, req.show_options, req.grid_combat)):
            user_settings.save(difficulty=req.difficulty, sound=req.sound, show_options=req.show_options,
                               grid_combat=req.grid_combat)
        if req.narration_length is not None or req.local_model is not None:
            get_router().set_options(narration_length=req.narration_length, local_model=req.local_model)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return _settings_view()


@app.post("/llm/mode")
async def llm_set_mode(req: LLMModeRequest):
    """Modu değiştirir (sonraki turdan itibaren geçerli, dosyaya yazılır)."""
    if req.mode not in LLM_MODES:
        raise HTTPException(status_code=422, detail=f"Geçersiz mod. Seçenekler: {', '.join(LLM_MODES)}")
    get_router().set_mode(req.mode)
    return await get_router().status()


@app.post("/llm/key")
async def llm_set_key(req: LLMKeyRequest):
    """Anahtarı doğrular ve config/secrets.json'a yazar. Boş anahtar → kayıtlı anahtarı siler.
    Yanıt anahtarı asla içermez."""
    r = get_router()
    key = (req.api_key or "").strip()
    if not key:
        r.save_key("")
        return {"ok": True, "saved": False, "removed": True, "status": await r.status()}
    test = await r.cloud.test_key(key)
    if not test.get("ok"):
        return {"ok": False, "saved": False, "error": test.get("error", "Doğrulanamadı")}
    r.save_key(key)
    return {"ok": True, "saved": True, "status": await r.status(force=True)}


@app.get("/origins")
async def get_origins():
    return {key: {"quest": val["quest"]} for key, val in ORIGINS.items()}


@app.get("/classes")
async def get_classes():
    """Sınıflar (SRD 5.1): Türkçe ad, can zarı, büyü özelliği, alt sınıf ve oluşturmada seçilebilen büyüler."""
    out = {}
    for key, c in classes_mod.CLASSES.items():
        entry = {"name": c["name"], "srd": c["srd"], "hit_die": c["hit_die"], "spell_stat": c["spell_stat"],
                 "subclass": c["subclass"]["name"], "saves": list(c["saves"]),
                 "features_1": [f["name"] for f in c["features"] if f["level"] == 1]}
        if key in ("Wizard", "Cleric"):
            entry["start_spells"] = {
                "cantrips": [{"id": s["key"], "name": s["name"], "desc": s["desc"]}
                             for s in spells_mod.class_list(key, 0)],
                "cantrip_count": 3,
                "default_cantrips": list((spells_mod.DEFAULT_WIZARD_CANTRIPS if key == "Wizard"
                                          else spells_mod.DEFAULT_CLERIC_CANTRIPS)[:3]),
            }
            if key == "Wizard":
                entry["start_spells"].update({
                    "spellbook": [{"id": s["key"], "name": s["name"], "desc": s["desc"], "cost": spells_mod.cost(s)}
                                  for s in spells_mod.class_list(key, 1, include_cantrips=False)],
                    "spellbook_count": classes_mod.WIZARD_START_SPELLS,
                    "default_spellbook": list(spells_mod.DEFAULT_WIZARD_BOOK)})
        out[key] = entry
    return {"classes": list(CLASS_SKILLS.keys()), "details": out}


def _public_summary(c: Campaign) -> str:
    st = story_mod.STORIES.get(c.theme) or {}
    return st["intro"] if st.get("source") == "user" else c.main_quest_summary


@app.get("/campaigns")
async def list_campaigns(db: Session = Depends(get_db)):
    campaigns = get_campaigns(db)
    active = get_active_character(db)
    done = {c.get("campaign_id") for c in ((active.completed_campaigns or []) if active else [])}
    return {
        "campaigns": [
            {
                "id": c.id, "title": c.title, "theme": c.theme,
                # Kullanıcı hikâyesinin özeti sırrı içerebilir; oyuncuya açılış metni gösterilir
                "summary": _public_summary(c)[:200],
                "source": story_mod.STORIES.get(c.theme, {}).get("source", "builtin"),
                "environment_tags": c.environment_tags,
                "start_location": c.starting_location,
                "completed": c.id in done,          # etkin karakter bu kampanyayı bitirdi mi
            }
            for c in campaigns
        ]
    }


# ──────────────────────────────────────────────────────────────────────────
#  Hikâye dosyaları — doğrulama engine/story_loader.py, saklama engine/story_library.py
# ──────────────────────────────────────────────────────────────────────────
class StoryFileRequest(BaseModel):
    content: str                      # dosyanın metni; boyut sınırını doğrulayıcı Türkçe iletiyle uygular


class StoryIdRequest(BaseModel):
    id: str = Field(..., max_length=40)


@app.get("/stories")
async def list_stories(db: Session = Depends(get_db)):
    return story_library.listing(db)


@app.get("/stories/format")
async def story_format():
    """Yapay zekâya verilecek format belgesi."""
    return {"text": story_loader.FORMAT_DOC.read_text(encoding="utf-8"), "path": str(story_loader.FORMAT_DOC)}


@app.post("/stories/validate")
async def validate_story(req: StoryFileRequest, db: Session = Depends(get_db)):
    return story_library.check(db, req.content)


@app.post("/stories/add")
async def add_story(req: StoryFileRequest, db: Session = Depends(get_db)):
    try:
        out = story_library.add(db, req.content)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Hikâye kaydedilemedi: {e.strerror or type(e).__name__}")
    db.commit()
    return out


@app.post("/stories/delete")
async def delete_story(req: StoryIdRequest, db: Session = Depends(get_db)):
    try:
        out = story_library.remove(db, req.id)
    except story_library.StoryError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Dosya silinemedi: {e.strerror or type(e).__name__}")
    db.commit()
    return out


@app.post("/stories/reload")
async def reload_stories(db: Session = Depends(get_db)):
    """Kullanıcı klasöründeki dosyaları yeniden okur (elle düzenlendiyse)."""
    story_library.sync(db)
    db.commit()
    return story_library.listing(db)


# ── Savaş haritaları: listele, denetle, kaydet, kaldır, Claude ile üret
class MapRequest(BaseModel):
    story_id: str = Field(..., max_length=40)
    location: str = Field(..., max_length=60)
    rows:     Optional[list[Annotated[str, Field(max_length=200)]]] = Field(default=None, max_length=40)
    note:     str = Field(default="", max_length=600)


def _maps_view(story_id: str) -> dict:
    story = battle_maps.get_story(story_id)
    return {"story_id": story_id, "title": story["title"], "builtin": story.get("source") == "builtin",
            "locations": battle_maps.listing(story), "generate": battle_maps.generation_status(get_router())}


@app.get("/stories/maps/{story_id}")
async def list_maps(story_id: str):
    try:
        return _maps_view(story_id)
    except battle_maps.MapError as e:
        raise HTTPException(status_code=404, detail=str(e))


@app.post("/stories/maps/save")
async def save_map(req: MapRequest, db: Session = Depends(get_db)):
    try:
        battle_maps.save(db, battle_maps.get_story(req.story_id), req.location, req.rows, req.note)
    except battle_maps.MapError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    except OSError as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Harita kaydedilemedi: {e.strerror or type(e).__name__}")
    db.commit()
    return _maps_view(req.story_id)


@app.post("/stories/maps/delete")
async def delete_map(req: MapRequest, db: Session = Depends(get_db)):
    try:
        battle_maps.remove(db, battle_maps.get_story(req.story_id), req.location)
    except battle_maps.MapError as e:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(e))
    db.commit()
    return _maps_view(req.story_id)


@app.post("/stories/maps/generate")
async def generate_map(req: MapRequest):
    """Tek konum için Claude'dan harita ister, doğrular ve kaydeder (arayüz konumları sırayla gönderir)."""
    try:
        story = battle_maps.get_story(req.story_id)
        out = await battle_maps.generate(get_router(), story, req.location)
        if out["ok"]:
            with SessionLocal() as db:            # üretim sürerken veritabanı oturumu açık tutulmaz
                battle_maps.save(db, battle_maps.get_story(req.story_id), req.location, out["rows"], out["note"])
                db.commit()
        return {**out, **_maps_view(req.story_id)}
    except (battle_maps.MapError, CloudLLMError) as e:
        raise HTTPException(status_code=409, detail=str(e))
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Harita kaydedilemedi: {e.strerror or type(e).__name__}")


@app.get("/monsters")
async def list_monsters(db: Session = Depends(get_db)):
    monsters = db.query(Monster).order_by(Monster.rarity_weight.desc()).all()
    return {"monsters": [
        {"key": m.monster_key, "name": m.name_tr, "cr": m.challenge_rating,
         "rarity_weight": m.rarity_weight, "environment_tags": m.environment_tags,
         "is_rare": m.is_rare, "base_stats": m.base_stats}
        for m in monsters
    ]}


# ──────────────────────────────────────────────────────────────────────────
#  Karakter API
# ──────────────────────────────────────────────────────────────────────────
@app.post("/character/roll_stats")
async def roll_stats(req: RollStatsRequest):
    base_stats = dice.roll_stat_block()
    bonuses    = RACE_BONUSES.get(req.race, {})
    final_stats = {stat: min(20, base_stats[stat] + bonuses.get(stat, 0)) for stat in base_stats}
    modifiers = {k: (v - 10) // 2 for k, v in final_stats.items()}
    return {"stats": final_stats, "modifiers": modifiers, "base_stats": base_stats, "race_bonuses": bonuses}


# ── Kayıt yuvaları ──────────────────────────────────────────────
class CharacterIdRequest(BaseModel):
    character_id: int


def _deactivate_others(db: Session, keep_id: Optional[int]) -> None:
    """Diğer karakterleri pasif yapar. last_played_at açıkça korunur: sütunun onupdate'i yoksa her pasifleştirmede
    "son oynama" zamanını şimdiye çekiyor, kayıt yuvalarının sırası bozuluyordu."""
    q = db.query(Character).filter(Character.is_active == True)  # noqa: E712
    if keep_id is not None:
        q = q.filter(Character.id != keep_id)
    q.update({Character.is_active: False, Character.last_played_at: Character.last_played_at},
             synchronize_session=False)


@app.get("/characters")
async def list_characters(db: Session = Depends(get_db)):
    """Ana menüdeki kayıt yuvaları: tüm karakterler (en son oynanan önce) ve kısa durum özeti."""
    active = get_active_character(db)
    in_rooms = {cid for (cid,) in db.query(PartyMember.character_id).join(
        GameSave, GameSave.id == PartyMember.save_id).filter(GameSave.mode == "multiplayer")}   # ayrı listede
    saves = {s.character_id: s for s in db.query(GameSave).all()}
    titles = {c.id: c.title for c in db.query(Campaign).all()}
    out = []
    for ch in db.query(Character).order_by(desc(Character.last_played_at)).all():
        if ch.id in in_rooms:
            continue
        sv = saves.get(ch.id)
        out.append({
            "id": ch.id, "name": ch.name, "race": ch.race, "class": ch.char_class,
            "class_tr": classes_mod.class_name_tr(ch.char_class), "level": ch.level,
            "campaign": titles.get(ch.campaign_id, ""), "status": sv.status if sv else "active",
            "stage": sv.campaign_stage if sv else 1, "location": (sv.world or {}).get("current_location", "")
            if sv else "", "turn": sv.turn if sv else 0,
            "completed": len(ch.completed_campaigns or []), "gold": ch.gold,
            "last_played": ch.last_played_at.isoformat() if ch.last_played_at else None,
            "active": bool(active and active.id == ch.id),
        })
    return {"characters": out}


@app.post("/characters/select")
async def select_character(req: CharacterIdRequest, db: Session = Depends(get_db)):
    """Seçilen karakteri aktif yapar ("Devam Et" artık onu açar)."""
    ch = db.get(Character, req.character_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Böyle bir karakter yok")
    _deactivate_others(db, ch.id)
    ch.is_active = True
    ch.last_played_at = datetime.utcnow()
    db.commit()
    return {"success": True, "character": ch.name}


@app.post("/characters/delete")
async def delete_character(req: CharacterIdRequest, db: Session = Depends(get_db)):
    """Karakteri ve tüm kaydını kalıcı olarak siler (arayüz önce onay ister)."""
    ch = db.get(Character, req.character_id)
    if not ch:
        raise HTTPException(status_code=404, detail="Böyle bir karakter yok")
    name = ch.name
    party_mod.remove_member(db, ch)
    for (sid,) in db.query(GameSave.id).filter(GameSave.character_id == ch.id).all():
        db.query(PartyMember).filter(PartyMember.save_id == sid).delete()     # kurduğu grup da kapanır
    db.query(GameSave).filter(GameSave.character_id == ch.id).delete()
    db.delete(ch)                     # anılar, bayraklar, ilişkiler, savaş kayıtları ORM ile birlikte silinir
    db.commit()
    return {"success": True, "deleted": name}


@app.post("/character/create")
async def create_character_endpoint(req: CharacterCreateRequest, db: Session = Depends(get_db)):
    """Yeni karakter oluşturur. stats: roll_stats'ın döndürdüğü (ırk bonusu dahil) değerler."""
    try:
        _deactivate_others(db, None)
        db.flush()

        campaign_id = req.campaign_id
        if not campaign_id:
            first = db.query(Campaign).filter(Campaign.is_template == True).first()  # noqa: E712
            campaign_id = first.id if first else None
        else:
            chosen = get_campaign(db, campaign_id)
            if not chosen or not chosen.is_template:      # silinen kullanıcı hikâyesi
                raise HTTPException(status_code=404, detail="Böyle bir kampanya yok")

        character, world_state = create_character(
            db=db, name=req.name.strip(), race=req.race, char_class=req.character_class,
            stats=req.stats, origin=req.origin or "wanderer", campaign_id=campaign_id,
            spell_picks=req.spells,
        )
        save = gsm.get_or_create_save(db, character, world_state)
        db.commit()

        char_dict = character_to_dict(character)
        state = _state(db, character, save, char_dict)
        return {
            "success": True, "character": char_dict, "world": save.world,
            "session_id": character.session_id, "campaign_id": campaign_id,
            "state": state, "redirect": "/game",
        }
    except HTTPException:
        db.rollback()
        raise
    except Exception as exc:
        db.rollback()
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/character/current")
async def get_current_character(db: Session = Depends(get_db)):
    character, save = _load_active(db)
    db.commit()
    state = _state(db, character, save)
    campaign = state["campaign"]
    return {
        "character": state["character"],
        "world":     state["world"],
        "campaign":  {"id": campaign["id"], "title": campaign["title"], "stage": campaign["stage"]},
        "flags":     {},
        "meta":      {"session_id": character.session_id, "created_at": str(character.created_at)},
        "state":     state,
    }


@app.post("/character/revive")
async def revive_character(db: Session = Depends(get_db)):
    """Düşen karakteri kampanya başlangıcında yarı canla diriltir (altının 1/4'ü kaybolur)."""
    character, save = _load_active(db)
    if save.status != "dead":
        raise HTTPException(status_code=400, detail="Karakter zaten hayatta")
    info = gsm.revive(db, character, save, party_mod.members(db, save))
    hist = list(save.history or [])
    hist.append({"turn": save.turn, "player_action": "[Yeniden doğuş]", "dice_roll": None,
                 "dm_response": (f"Karanlığın içinden bir ses seni geri çağırıyor. Gözlerini {info['location']} "
                                 f"içinde açıyorsun; bedenin ağrılı ama hayattasın. ({info['lost_gold']} altın kayıp)"),
                 "kind": "revive", "timestamp": datetime.now().isoformat()})
    save.history = hist[-60:]
    db.commit()
    return {"success": True, **info, "state": _state(db, character, save)}


# ──────────────────────────────────────────────────────────────────────────
#  Sınıf gelişimi: seviye seçimleri, büyü hazırlama, parşömen, yeni kampanya
# ──────────────────────────────────────────────────────────────────────────
def _char_op(db: Session, character: Character, fn) -> dict:
    """Karakter sözlüğü üzerinde bir işlem yapar, doğrular ve yazar. ValueError → 400."""
    ch = character_to_dict(character)
    try:
        msg = fn(ch)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    update_character_from_dict(db, character, ch)
    db.commit()
    return {"success": True, "message": msg}


@app.get("/character/level-choices")
async def level_choices(db: Session = Depends(get_db)):
    character, _ = _load_active(db)
    db.commit()
    return {"choices": prog.pending_choices(character_to_dict(character))}


@app.post("/character/level-choice")
async def level_choice(req: LevelChoiceRequest, db: Session = Depends(get_db)):
    """Bekleyen bir seviye seçimini yapar (savaş tarzı, uzmanlık, büyüler, özellik puanı…). Sunucu doğrular."""
    character, save = _load_active(db)
    out = _char_op(db, character, lambda ch: prog.apply_choice(ch, req.choice_id, req.selection))
    return {**out, "choices": prog.pending_choices(character_to_dict(character)),
            "state": _full_state(db, character, save)}


@app.post("/character/prepare")
async def prepare_spells(req: PrepareRequest, db: Session = Depends(get_db)):
    """Rahip/Paladin: hazırlanan büyüleri değiştirir (dinlendikten ya da seviye atladıktan sonra, savaş dışında)."""
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Savaşın ortasında büyü hazırlanmaz")

    def op(ch):
        prog.set_prepared(ch, req.spells)
        return "Hazırlanan büyüler: " + ", ".join(spells_mod.SPELLS[k]["name"] for k in req.spells)
    out = _char_op(db, character, op)
    return {**out, "state": _full_state(db, character, save)}


@app.post("/character/copy-scroll")
async def copy_scroll(req: InventoryIndexRequest, db: Session = Depends(get_db)):
    """Büyücü: envanterdeki parşömeni altın karşılığı büyü kitabına kopyalar (parşömen harcanır)."""
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Savaşın ortasında kopyalama yapılmaz")

    def op(ch):
        if ch["class"] != "Wizard":
            raise ValueError("Yalnız büyücüler parşömeni kitaplarına kopyalayabilir.")
        inv = [dict(i) for i in ch.get("inventory") or []]
        if not (0 <= req.item_index < len(inv)) or inv[req.item_index].get("type") != "scroll":
            raise ValueError("Böyle bir parşömen yok.")
        key = inv[req.item_index].get("spell", "")
        s = spells_mod.get(key)
        cd = prog.cdata(ch)
        if not s or "Wizard" not in s["classes"] or s["level"] == 0:
            raise ValueError("Bu büyü bir büyücü kitabına yazılamaz.")
        if key in cd["spellbook"]:
            raise ValueError(f"{s['name']} zaten kitabında.")
        if s["level"] > prog.max_spell_level(ch):
            raise ValueError(f"{s['name']} ({s['level']}. sv) henüz kavrayamayacağın kadar güçlü.")
        price = prog.wizard_copy_cost(ch, key)
        if ch.get("gold", 0) < price:
            raise ValueError(f"Kopyalamak için {price} altın (mürekkep ve malzeme) gerekli.")
        ch["gold"] -= price
        if inv[req.item_index].get("count", 1) > 1:
            inv[req.item_index]["count"] -= 1
        else:
            inv.pop(req.item_index)
        ch["inventory"] = inv
        cd["spellbook"] = cd["spellbook"] + [key]
        return f"{s['name']} kitabına kopyalandı (-{price} altın)"
    out = _char_op(db, character, op)
    return {**out, "state": _full_state(db, character, save)}


@app.post("/character/new-campaign")
async def new_campaign(req: NewCampaignRequest, db: Session = Depends(get_db)):
    """Biten kampanyadan sonra aynı karakterle yeni maceraya başlar. Seviye, XP, büyüler, eşyalar ve altın korunur;
    hikâye, konum, NPC ilişkileri, yan görevler ve ara boss'lar yeni kampanya için sıfırlanır."""
    character, save = _load_active(db)
    if save.status != "completed":
        raise HTTPException(status_code=400, detail="Önce bu kampanyayı bitirmelisin")
    campaign = get_campaign(db, req.campaign_id)
    if not campaign or not campaign.is_template:
        raise HTTPException(status_code=404, detail="Böyle bir kampanya yok")
    gsm.start_new_campaign(db, character, save, campaign)
    db.commit()
    return {"success": True, "campaign": campaign.title, "state": _full_state(db, character, save)}


# ──────────────────────────────────────────────────────────────────────────
#  Oyun Durumu
# ──────────────────────────────────────────────────────────────────────────
@app.get("/game/state")
async def game_state(db: Session = Depends(get_db)):
    character, save = _load_active(db)
    db.commit()
    return _full_state(db, character, save)


@app.get("/game/history")
async def get_history(db: Session = Depends(get_db)):
    character, save = _load_active(db)
    db.commit()
    return {
        "history":   (save.history or [])[-20:],
        "character": character_to_dict(character),
        "world":     save.world or {},
        "combat":    save.combat or gsm.empty_combat(),
        "state":     _state(db, character, save),
    }


def _shop_context(db: Session, character: Character, save: GameSave) -> tuple[bool, str, Optional[str]]:
    """(açık mı, kapalıysa nedeni, indirim veren dost NPC'nin adı)"""
    _, story = gsm.get_story_for(db, character)
    if save.status != "active":
        return False, "Şu an alışveriş yapılamaz", None
    if not story_mod.get_location(story, save.location_key).get("safe"):
        return False, "Burada alışveriş yapabileceğin kimse yok", None
    if (save.combat or {}).get("in_combat"):
        return False, "Savaşın ortasında alışveriş yapılmaz", None
    friend = gsm.friend_here(save, story)
    name = gsm.npc_lookup(db, character.campaign_id).get(friend, {}).get("name", friend) if friend else None
    return True, "", name


@app.get("/shop")
async def shop_view(db: Session = Depends(get_db)):
    """Bu konumdaki dükkân: sınıfa uygun katalog (indirimli fiyatla) ve satılabilir envanter."""
    character, save = _load_active(db)
    ok, reason, friend = _shop_context(db, character, save)
    char = character_to_dict(character)
    items = [{**{k: v for k, v in it.items() if k != "price"}, "base_price": it["price"],
              "price": shop_mod.buy_price(it, bool(friend)), "summary": items_mod.describe(it, char),
              "compare": shop_mod.compare(char, it), "score": round(items_mod.upgrade_score(char, it), 2),
              "rarity_tr": items_mod.RARITY_TR.get(it.get("rarity"), ""),
              "color": items_mod.RARITY_COLOR.get(it.get("rarity"), "#d4d4d8")}
             for it in shop_mod.catalog(char, character.campaign_id, save.location_key)]
    sell = [{"index": i, "name": it.get("name", "?"), "price": shop_mod.sell_price(it), "count": it.get("count", 1),
             "rarity": it.get("rarity", ""), "summary": items_mod.describe(it, char)}
            for i, it in enumerate(character.inventory or []) if shop_mod.sell_price(it) > 0]
    return {"open": ok, "reason": reason, "discount": bool(friend), "friend": friend,
            "discount_rate": shop_mod.FRIEND_DISCOUNT, "gold": character.gold, "items": items, "sell": sell}


@app.post("/shop/buy")
async def shop_buy(req: ShopRequest, db: Session = Depends(get_db)):
    character, save = _load_active(db)
    ok, reason, friend = _shop_context(db, character, save)
    if not ok:
        raise HTTPException(status_code=400, detail=reason)
    item = shop_mod.find(character_to_dict(character), req.item, character.campaign_id, save.location_key)
    if not item:
        raise HTTPException(status_code=404, detail="Dükkânda böyle bir eşya yok")
    count = req.count if item["type"] == "consumable" else 1
    price = shop_mod.buy_price(item, bool(friend)) * count
    if character.gold < price:
        raise HTTPException(status_code=400, detail=f"Yeterli altının yok ({price} gerekli)")
    character.gold -= price
    character.inventory = gsm.add_item(character.inventory, {**shop_mod.inventory_item(item), "count": count}
                                       if item["type"] == "consumable" else shop_mod.inventory_item(item))
    db.commit()
    return {"success": True, "spent": price, "item": item["name"], "discount": bool(friend),
            "state": _full_state(db, character, save)}


@app.post("/shop/sell")
async def shop_sell(req: InventoryIndexRequest, db: Session = Depends(get_db)):
    character, save = _load_active(db)
    ok, reason, _ = _shop_context(db, character, save)
    if not ok:
        raise HTTPException(status_code=400, detail=reason)
    inv = [dict(i) for i in (character.inventory or [])]
    if req.item_index >= len(inv):
        raise HTTPException(status_code=404, detail="Böyle bir eşya yok")
    item = inv[req.item_index]
    price = shop_mod.sell_price(item)
    if price <= 0:
        raise HTTPException(status_code=400, detail="Bu eşya satılamaz")
    if item.get("type") == "consumable" and item.get("count", 1) > 1:
        item["count"] -= 1
    else:
        inv.pop(req.item_index)
    character.inventory = inv
    character.gold += price
    db.commit()
    return {"success": True, "earned": price, "item": item.get("name", "?"), "state": _full_state(db, character, save)}


@app.post("/character/equip")
async def character_equip(req: InventoryIndexRequest, db: Session = Depends(get_db)):
    """Envanterdeki silah/zırhı kuşanır (savaş dışında). Eski ekipman envantere döner, ZS güncellenir."""
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Savaşın ortasında ekipman değiştirilemez")
    char = character_to_dict(character)
    try:
        new, old = shop_mod.equip(char, req.item_index)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    update_character_from_dict(db, character, char)
    db.commit()
    return {"success": True, "equipped": new.get("name"), "unequipped": (old or {}).get("name"),
            "state": _full_state(db, character, save)}


@app.post("/character/unequip")
async def character_unequip(req: UnequipRequest, db: Session = Depends(get_db)):
    """Kuşanılan eşyayı çıkarıp envantere koyar (savaş dışında)."""
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Savaşın ortasında ekipman değiştirilemez")
    char = character_to_dict(character)
    try:
        item = shop_mod.unequip(char, req.slot, req.index)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    update_character_from_dict(db, character, char)
    db.commit()
    return {"success": True, "unequipped": item.get("name"), "state": _full_state(db, character, save)}


@app.post("/character/item-power")
async def character_item_power(req: ItemPowerRequest, db: Session = Depends(get_db)):
    """Takılı eşyanın dinlenme başına gücünü kullanır (Güç İncisi: +5 mana; savaş dışında)."""
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Bunu savaşın ortasında yapamazsın")
    char = character_to_dict(character)
    try:
        msg = items_mod.use_power(char, req.index)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    update_character_from_dict(db, character, char)
    db.commit()
    return {"success": True, "message": msg, "state": _full_state(db, character, save)}


@app.post("/world/location")
async def update_location(req: LocationUpdateRequest, db: Session = Depends(get_db)):
    """Geriye dönük uyumluluk: konumu bir çıkışın adına/anahtarına göre değiştirir (anlatımsız)."""
    character, save = _load_active(db)
    _, story = gsm.get_story_for(db, character)
    loc = story_mod.get_location(story, save.location_key)
    target = None
    for ek in loc.get("exits", []):
        if ek == req.location or story_mod.normalize(story["locations"][ek]["name"]) == story_mod.normalize(req.location):
            target = ek
    if not target:
        raise HTTPException(status_code=400, detail="Buradan oraya doğrudan yol yok")
    ok, hint = story_mod.can_enter(story, target, save.campaign_stage, save.met_npcs or [], save.visited or [])
    if not ok:
        raise HTTPException(status_code=400, detail=hint)
    save.location_key = target
    w = dict(save.world or {})
    w["current_location"] = story["locations"][target]["name"]
    if req.time_of_day:
        w["time_of_day"] = req.time_of_day
    if req.weather:
        w["weather"] = req.weather
    save.world = w
    db.commit()
    return {"world": w, "stage_advanced": False, "new_stage": None}


@app.post("/world/flag")
async def set_flag(req: FlagRequest, db: Session = Depends(get_db)):
    character, save = _load_active(db)
    set_character_flag(db, character.id, req.flag_key, req.flag_value, save.turn)
    db.commit()
    return {"flag_key": req.flag_key, "flag_value": req.flag_value}


# ──────────────────────────────────────────────────────────────────────────
#  Giriş Sahnesi
# ──────────────────────────────────────────────────────────────────────────
def _intro_context(db: Session, character: Character, save: GameSave) -> dict:
    """Açılış sahnesi için LLM bağlamı ve şablon DM metni."""
    char_dict = character_to_dict(character)
    campaign, story = gsm.get_story_for(db, character)
    plot = campaign.major_plot_points if campaign else []
    info = story_mod.stage_info(story, save.campaign_stage, plot)
    summary = get_campaign_context(campaign, save.campaign_stage) if campaign else ""
    user_story = story.get("source") == "user"
    opening = story["intro"] if user_story else info["description"]
    summary += (f"\nAçılış olayı: {story_mod.data(opening)}"
                f"\nOyuncunun ilk hedefi: {story_mod.data(info['objective'])}")
    past = [c for c in (character.completed_campaigns or []) if c.get("title")]
    if past:
        summary += ("\nKahramanın geçmiş maceraları (girişte tek cümleyle an): " +
                    "; ".join(f"{c['title']} ({c.get('ending', '')})" for c in past[-3:]) +
                    f". Artık {character.level}. seviye, deneyimli bir maceracı.")
    world = dict(save.world or {})
    origin_quest = ORIGINS.get(character.origin, ORIGINS["wanderer"]).get("quest", "")
    intro_world = {**world, "active_quest": f"{info['objective']} (Kişisel amacı: {origin_quest})"}

    loc = story_mod.get_location(story, save.location_key)
    if user_story:
        fallback = f"{loc['name']}. {loc['desc']}\n\n{opening}\n\n🎯 {info['objective']}"
    else:
        fallback = (mock_dm.get_intro_scene(world.get("current_location", ""), char_dict) +
                    f"\n\n{info['description']}\n\n🎯 {info['objective']}")
    if not fallback.strip():
        fallback = f"{loc['name']}. {loc['desc']}\n\n{info['description']}"
    return {"char_dict": char_dict, "world": intro_world, "summary": summary, "fallback": fallback,
            "tone": story["tone"]}


def _append_intro(save: GameSave, text: str, llm_used: bool) -> bool:
    """Açılışı geçmişe yazar; geçmiş bu arada dolduysa (çift istek) yazmaz."""
    history = list(save.history or [])
    if history:
        return False
    history.append({"turn": 0, "player_action": "[Macera Başlıyor]", "dice_roll": None,
                    "dm_response": text, "kind": "intro", "llm_used": llm_used,
                    "timestamp": datetime.now().isoformat()})
    save.history = history
    return True


def _full_state(db: Session, character: Character, save: GameSave) -> dict:
    """/game/state ile aynı biçim: durum + son 30 geçmiş + kullanılabilir yetenekler."""
    state = _state(db, character, save)
    state["history"] = (save.history or [])[-30:]
    _add_ability_state(state)
    return state


def _add_ability_state(state: dict) -> None:
    """Sınıf/büyü bilgisi: savaş ve keşif yetenekleri, bekleyen seviye seçimleri, büyü kitabı."""
    ch = state["character"]
    in_combat = bool((state.get("combat") or {}).get("in_combat"))
    state["skills"] = gsm.usable_skills(ch, True)
    state["abilities_ooc"] = gsm.usable_skills(ch, False)
    state["level_choices"] = prog.pending_choices(ch)
    state["class_sheet"] = _class_sheet(ch)
    state["in_combat"] = in_combat
    state["gear"] = _gear_view(ch)
    if in_combat and grid_combat.active(state["combat"]):
        state["battle"] = grid_combat.view(ch, state["combat"])
    if initiative.active(state.get("combat")):              # grupta sıra kimde, kim düştü/kaçtı
        state["initiative"] = initiative.view(state["combat"])


def _gear_view(ch: dict) -> dict:
    """kuşanılan eşyalar, bağlanma sayısı, eşya güçleri ve envanter ipuçları (karşılaştırmalı)."""
    def view(it):
        r = it.get("rarity", "common")
        return {"name": it.get("name", "?"), "type": it.get("type"), "rarity": r,
                "rarity_tr": items_mod.RARITY_TR.get(r, ""), "color": items_mod.RARITY_COLOR.get(r, "#d4d4d8"),
                "summary": items_mod.describe(it, ch), "attune": bool(it.get("attune")),
                "description": it.get("description", ""), "srd": it.get("srd", "")}
    eq = ch.get("equipment") or {}
    slots = []
    for s in ("weapon", "armor", "shield"):
        if eq.get(s):
            slots.append({**view(eq[s]), "slot": s, "index": 0})
    for i, a in enumerate(eq.get("accessories") or []):
        slots.append({**view(a), "slot": "accessory", "index": i})
    inv = []
    for i, it in enumerate(ch.get("inventory") or []):
        v = {**view(it), "index": i}
        if it.get("type") in items_mod.SLOT_TYPES:
            v["can_equip"] = items_mod.can_use(ch, it)
            v["compare"] = shop_mod.compare(ch, it) if v["can_equip"] else []
            v["score"] = round(items_mod.upgrade_score(ch, it), 2) if v["can_equip"] else -1
        inv.append(v)
    return {"attuned": items_mod.attuned_count(ch), "attune_limit": items_mod.ATTUNE_LIMIT,
            "slots": slots, "inventory": inv, "powers": items_mod.power_items(ch)}


def _class_sheet(ch: dict) -> dict:
    cd = prog.cdata(ch)
    info = classes_mod.info(ch["class"])
    res_max = classes_mod.resources_max(ch)

    def sp_view(k):
        s = spells_mod.SPELLS[k]
        return {"id": k, "name": s["name"], "srd": s["srd"], "level": s["level"], "cost": spells_mod.cost(s),
                "desc": s["desc"], "concentration": bool(s.get("conc")), "combat": s.get("combat", True),
                "ooc": bool(s.get("ooc"))}
    sub = info["subclass"]
    return {
        "class_tr": info["name"], "srd": info["srd"], "hit_die": info["hit_die"],
        "saves": list(info["saves"]), "armor": info["armor"], "weapons": info["weapons"],
        "spell_stat": info["spell_stat"], "spell_dc": prog.spell_dc(ch) if info["spell_stat"] else None,
        "spell_attack": prog.spell_attack_bonus(ch) if info["spell_stat"] else None,
        "max_spell_level": prog.max_spell_level(ch),
        "subclass": ({"name": sub["name"], "srd": sub["srd"], "intro": sub["intro"]}
                     if ch.get("level", 1) >= sub["level"] else None),
        "features": prog.feature_list(ch),
        "resources": [{"id": k, "name": classes_mod.RESOURCE_TR.get(k, k), "left": cd["resources"].get(k, 0),
                       "max": v} for k, v in res_max.items()],
        "cantrips": [sp_view(k) for k in cd["cantrips"] if k in spells_mod.SPELLS],
        "spellbook": [sp_view(k) for k in cd["spellbook"] if k in spells_mod.SPELLS],
        "prepared": [sp_view(k) for k in cd["prepared"] if k in spells_mod.SPELLS],
        "always_prepared": [sp_view(k) for k in spells_mod.domain_spells(ch["class"], ch.get("level", 1))
                            if spells_mod.SPELLS[k]["level"] <= prog.max_spell_level(ch)],
        "known": [sp_view(k) for k in cd["known"] if k in spells_mod.SPELLS],
        "castable": [sp_view(k) for k in prog.castable_spells(ch)],
        "prepare": ({"count": classes_mod.prepared_count(ch["class"], ch.get("level", 1), ch.get("stats") or {}),
                     "open": bool(cd.get("prep_open")),
                     "options": [sp_view(k) for k in prog.prepare_options(ch)]}
                    if ch["class"] in ("Cleric", "Paladin") and prog.max_spell_level(ch) >= 1 else None),
        "choices": {"fighting_style": [classes_mod.FIGHTING_STYLES[s]["name"] for s in cd["choices"]["fighting_style"]],
                    "expertise": [classes_mod.SKILL_TR.get(s, s) for s in cd["choices"]["expertise"]],
                    "favored_enemy": [classes_mod.CREATURE_TYPE_TR[t] for t in cd["choices"]["favored_enemy"]],
                    "favored_terrain": [classes_mod.TERRAINS[t][0] for t in cd["choices"]["favored_terrain"]]},
        "buffs": {k: v for k, v in cd["buffs"].items() if k in ("mage_armor", "aid", "death_ward",
                                                                 "pass_without_trace")},
        "completed_campaigns": ch.get("completed_campaigns") or [],
    }


@app.get("/action/intro")
async def get_intro(db: Session = Depends(get_db)):
    """İlk girişte açılış sahnesini üretir; kayıt varsa geçmişi döndürür (yeniden üretmez).
    Akışsız sürüm (HTML arayüzü/CLI); Flet `/action/intro/stream` kullanır."""
    character, save = _load_active(db)
    char_dict = character_to_dict(character)
    history = list(save.history or [])

    if history:
        last_dm = next((h["dm_response"] for h in reversed(history) if h.get("dm_response")), "")
        db.commit()
        state = _state(db, character, save, char_dict)
        return {"dm_response": last_dm, "character": char_dict, "world": save.world,
                "story": {"history": history[-30:]}, "combat": save.combat,
                "campaign": {"id": state["campaign"]["id"], "title": state["campaign"]["title"],
                             "stage": state["campaign"]["stage"]},
                "state": state, "resumed": True}

    ctx = _intro_context(db, character, save)
    options: list = []
    llm_used = False
    intro_text = ""
    msgs = llm_engine.build_intro_messages(char_dict, ctx["world"], ctx["summary"], ctx["tone"])
    async for ev in get_router().narrate(msgs, temperature=0.9, before_local=_cancel_summaries):
        if ev["type"] == "_result" and ev["provider"] != "template":
            intro_text, options, llm_used = ev["narration"], ev["options"], True
    if not llm_used:
        intro_text = ctx["fallback"]

    _append_intro(save, intro_text, llm_used)
    history = list(save.history or [])
    db.commit()
    state = _state(db, character, save, char_dict)
    return {
        "dm_response": intro_text, "options": options, "character": char_dict, "world": save.world,
        "story": {"history": history[-10:]}, "combat": save.combat,
        "campaign": {"id": state["campaign"]["id"], "title": state["campaign"]["title"],
                     "stage": state["campaign"]["stage"]},
        "state": state, "resumed": False,
    }


@app.post("/action/intro/stream")
async def stream_intro():
    """
    Açılış sahnesini SSE ile akıtır (Flet). Kayıt varsa üretmez, sadece `done` (resumed=true) gönderir.
    Olaylar: token {text}, options {options}, error {msg}, done {resumed, llm_used, state}
    """
    db = SessionLocal()
    try:
        character, save = _load_active(db)
        resumed = bool(save.history)
        ctx = None if resumed else _intro_context(db, character, save)
        state = _full_state(db, character, save) if resumed else None
        db.commit()
    except HTTPException:
        db.close()
        raise
    except Exception as exc:
        db.rollback()
        db.close()
        raise HTTPException(status_code=500, detail=str(exc))
    db.close()

    async def gen():
        if resumed:
            yield _sse({"type": "done", "resumed": True, "llm_used": False,
                        "llm_provider": None, "state": state})
            return
        narration, options, llm_used, provider = "", [], False, "template"
        msgs = llm_engine.build_intro_messages(ctx["char_dict"], ctx["world"], ctx["summary"], ctx["tone"])
        async for ev in _narrate_events(msgs, temperature=0.9):
            if ev["type"] == "_result":
                provider = ev["provider"]
                if provider != "template":
                    narration, options, llm_used = ev["narration"], ev["options"], True
            else:
                yield _sse(ev)
        if not llm_used:
            narration = ctx["fallback"]
            words = narration.split(" ")
            for i, w in enumerate(words):
                yield _sse({"type": "token", "text": w + (" " if i < len(words) - 1 else "")})
                await asyncio.sleep(0.012)
            options = []

        db2 = SessionLocal()
        try:
            ch, sv = _load_active(db2)
            _append_intro(sv, narration, llm_used)
            db2.commit()
            final = _full_state(db2, ch, sv)
            db2.commit()
        finally:
            db2.close()
        if options:
            yield _sse({"type": "options", "options": options[:4]})
        yield _sse({"type": "done", "resumed": False, "llm_used": llm_used,
                    "llm_provider": provider, "state": final})

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


# ──────────────────────────────────────────────────────────────────────────
#  Ana Oyun Döngüsü — SSE Streaming
# ──────────────────────────────────────────────────────────────────────────
def _turn_request(req: ActionRequest) -> TurnRequest:
    return TurnRequest(
        action=req.action, combat_action=req.combat_action, target_id=req.target_id,
        item_index=req.item_index, skill_id=req.skill_id, travel_to=req.travel_to,
        talk_to=req.talk_to, rest=req.rest, ending_choice=req.ending_choice,
        cast_level=req.cast_level, smite_level=req.smite_level, scroll_index=req.scroll_index,
        roll_check=req.roll_check, move_to=req.move_to, aim=req.aim,
    )


def is_empty_turn(t: TurnRequest) -> bool:
    return not (t.action.strip() or t.combat_action or t.travel_to or t.talk_to or t.roll_check
                or t.rest or t.ending_choice or t.skill_id or t.scroll_index is not None)


@app.post("/combat/step")
async def combat_step_endpoint(req: ActionRequest, db: Session = Depends(get_db)):
    """harita savaşında turu bitirmeyen adım (yürü, saldır, büyü…). Anlatım yok; "end" True ise istemci turu
    /action + combat_action=end_turn ile bitirir."""
    character, save = _load_active(db, req.character_id, req.party_id)
    try:
        out = combat_step(db, character, save, _turn_request(req))
    except TurnError as te:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(te))
    db.commit()
    state = _state(db, character, save, out.pop("character"))
    _add_ability_state(state)
    return {**out, "state": state}


@app.post("/action")
async def take_action(req: ActionRequest):
    """
    Tek SSE streaming endpoint.

    SSE olayları:
      meta             {dice, stat, dc, success, turn, damage, combat, enemy_actions?}
      token            {text}                       — anlatım parçası (sadece düz metin)
      options          {options: [...]}             — DM'in önerdiği hamleler
      location_change  {location, world}            — yeni konum (çıkışlar, NPC'ler)
      campaign_advance {stage, title, description, objective}
      combat_start     {combat, monster_flavor, is_boss}
      loot             {items, gold}
      rest             {hp_gain, mana_gain}
      notice           {text}
      level_up         {new_level, gained_skills}
      ending_choice    {boss, endings: [{id, title, description}]}
      game_over        {message, revive_cost}
      campaign_complete{ending, campaign, stats, character}
      done             {character_hp, experience, llm_used, llm_provider, turn, combat, rewards, state, ...}
      error            {msg}
    """
    db = SessionLocal()
    try:
        character, save = _load_active(db, req.character_id, req.party_id)
        treq = _turn_request(req)
        if is_empty_turn(treq):
            raise HTTPException(status_code=422, detail="Boş hamle")
        try:
            plan = process_party_turn(db, save, {character.id: treq}, actor=character)
        except TurnError as te:
            db.rollback()
            raise HTTPException(status_code=409, detail=str(te))
        db.commit()
        state = _state(db, character, save, plan.char_dict)
        _add_ability_state(state)
        save_id, char_id, campaign_id = save.id, character.id, character.campaign_id
        turn = save.turn
        history_turn = plan.history_entry["turn"] if plan.history_entry else None
    except HTTPException:
        db.close()
        raise
    except Exception as exc:
        db.rollback()
        db.close()
        raise HTTPException(status_code=500, detail=str(exc))
    db.close()

    return StreamingResponse(
        _stream_plan(plan, state, save_id, char_id, campaign_id, turn, history_turn),
        media_type="text/event-stream", headers=SSE_HEADERS,
    )


# Arka plan hafıza özetleri: oyuncunun hamlesi GPU'yu beklemesin diye yeni anlatım başlarken
# süren özet iptal edilir ve bir sonraki turun sonunda yeniden denenir.
# Aynı kaydın özeti MAX_SUMMARY_CANCELS kez iptal edildiyse sonraki deneme korunur (hızlı oynayan
# oyuncuda hafıza hiç yazılmamasın diye; o turda oyuncu bir kez özeti bekler).
MAX_SUMMARY_CANCELS = 2
_summary_tasks: dict[int, asyncio.Task] = {}
_summary_pending: set[int] = set()
_summary_cancels: dict[int, int] = {}
_summary_providers: dict[int, str] = {}   # save_id → "ollama" | "claude"


def _cancel_summaries() -> None:
    """GPU tek: yerel anlatım başlarken (hangi kayıt olursa olsun) süren YEREL özetleri iptal et.
    Buluttaki özetler GPU kullanmaz, iptal edilmez."""
    for sid, task in list(_summary_tasks.items()):
        if task.done():
            _summary_tasks.pop(sid, None)
        elif _summary_providers.get(sid, "ollama") != "ollama":
            continue
        elif _summary_cancels.get(sid, 0) < MAX_SUMMARY_CANCELS:
            task.cancel()
            _summary_tasks.pop(sid, None)
            _summary_pending.add(sid)
            _summary_cancels[sid] = _summary_cancels.get(sid, 0) + 1


def _schedule_summary(save_id: int, char_id: int, campaign_id: int, turn: int,
                      provider=None) -> None:
    """provider: özeti yapacak sağlayıcı (None → yönlendiricinin seçtiği; o da yoksa özet yapılmaz)."""
    old = _summary_tasks.get(save_id)
    if old and not old.done():
        return   # korunan özet hâlâ sürüyor
    _summary_pending.discard(save_id)
    _summary_providers[save_id] = getattr(provider, "name", "ollama")
    task = asyncio.create_task(_summarize_recent(save_id, char_id, campaign_id, turn, provider))

    def _finished(t: asyncio.Task, sid=save_id):
        if not t.cancelled():
            _summary_cancels.pop(sid, None)
    task.add_done_callback(_finished)
    _summary_tasks[save_id] = task


async def _stream_plan(*args):
    async for ev in _plan_events(*args):
        yield _sse(ev)


async def _plan_events(plan: TurnPlan, state: dict, save_id: int, char_id: int,
                       campaign_id: Optional[int], turn: int, history_turn: Optional[int],
                       narrator: Optional[Narrator] = None):
    """Turun olayları (sözlük): tek kişide SSE, odada herkese yayın. narrator: insan GM."""
    for ev in plan.pre_events:
        yield ev

    # Anlatıcı rolü (engine/narrator.py): LLM (yoksa şablon) ya da insan GM
    result = None
    async for ev in (narrator or get_narrator()).narrate(NarrationRequest(
            messages=plan.messages, fallback_text=plan.fallback_text, fallback_options=plan.fallback_options,
            option_candidates=plan.done_extra.get("option_candidates"),
            recent_options=plan.done_extra.get("_recent", []), last_action=plan.done_extra.get("last_action", ""))):
        if ev["type"] == "_narration":
            result = ev["result"]
        else:
            yield ev
    narration, options, llm_used = result.narration, result.options, result.llm_used
    provider, dice_check = result.provider, result.dice_check

    active = state.get("status") == "active" and not state.get("combat", {}).get("in_combat")
    if not active:
        options = []
    if options:
        yield ({"type": "options", "options": options[:3]})
    # DM'in istediği zar: doğrulanırsa bekleyen zar olarak sunulur; oyuncu düğmeye basarsa atılır
    pending = checks.validate_llm_check(dice_check) if active and plan.kind not in ("combat", "ending") else None
    if pending:
        if plan.done_extra.get("check_npc") and pending["stat"] == "WIS":
            pending["npc"] = plan.done_extra["check_npc"]
        yield ({"type": "dice_offer", **pending, "label": checks.offer_label(pending)})

    for ev in plan.post_events:
        yield ev

    combat = state.get("combat", {})
    ch = state["character"]
    level_ups = [e for e in plan.post_events if e.get("type") == "level_up"]
    yield ({
        "type": "done", "character_hp": ch["hp"], "experience": ch["experience"],
        "llm_used": llm_used, "llm_provider": provider, "turn": turn, "combat": combat,
        "rewards": plan.done_extra.get("rewards", {}),
        "combat_end": plan.done_extra.get("combat_end"),
        "rewards_msg": plan.done_extra.get("rewards_msg", ""),
        "level_up": level_ups[0]["gained_skills"] if level_ups else None,
        "kind": plan.kind, "state": state,
    })

    # Anlatımı geçmişe yaz + periyodik hafıza özeti
    if history_turn is not None and narration:
        _store_narration(save_id, history_turn, narration, llm_used, pending, options)
        if llm_used and campaign_id and (turn % SUMMARY_EVERY_N_TURNS == 0 or save_id in _summary_pending):
            summarizer = get_router().summary_provider()
            if summarizer is not None:
                _schedule_summary(save_id, char_id, campaign_id, turn, summarizer)


def get_narrator() -> Narrator:
    """Etkin anlatıcı. Kaynak çağrı anında çözülür (testler _narrate_events'i değiştirebilir)."""
    return LLMNarrator(lambda msgs, temp: _narrate_events(msgs, temperature=temp))


async def _narrate_events(messages: list, temperature=None):
    """Yönlendiricinin olayları; beklenmeyen bir hata oyunu durdurmasın (şablona düşer)."""
    try:
        async for ev in get_router().narrate(messages, temperature=temperature,
                                             before_local=_cancel_summaries):
            yield ev
    except Exception as exc:
        yield {"type": "error", "msg": f"LLM hatası, şablon DM devrede: {type(exc).__name__}"}
        yield {"type": "_result", "narration": "", "options": [], "provider": "template", "partial": False}


def _store_narration(save_id: int, turn: int, narration: str, llm_used: bool,
                     pending_check: Optional[dict] = None, options: Optional[list] = None) -> None:
    db = SessionLocal()
    try:
        save = db.query(GameSave).filter(GameSave.id == save_id).first()
        if not save:
            return
        hist = [dict(h) for h in (save.history or [])]
        for h in reversed(hist):
            if h.get("turn") == turn and not h.get("dm_response"):
                h["dm_response"] = narration
                h["llm_used"] = llm_used
                if pending_check:
                    h["dice_check"] = pending_check
                break
        save.history = hist
        # Bekleyen DM zarı (yalnızca hemen sonraki hamlede atılabilir) ve son gösterilen seçenekler
        world = options_mod.remember(dict(save.world or {}), options or [])
        if pending_check:
            world["pending_check"] = pending_check
        else:
            world.pop("pending_check", None)
        save.world = world
        db.commit()
    except Exception as exc:
        db.rollback()
        print(f"[History] Kayıt hatası: {exc}")
    finally:
        db.close()


async def _summarize_recent(save_id: int, char_id: int, campaign_id: int, turn: int,
                            provider=None) -> None:
    """Son turları LLM'e özetletir; NPC hafızası, dünya olayları ve bayraklar DB'ye yazılır."""
    db = SessionLocal()
    try:
        save = db.query(GameSave).filter(GameSave.id == save_id).first()
        if not save:
            return
        npcs = gsm.npc_lookup(db, campaign_id)
        lines = ["Bilinen NPC anahtarları: " + ", ".join(f"{k} ({v['name']})" for k, v in npcs.items())]
        for h in (save.history or [])[-SUMMARY_EVERY_N_TURNS:]:
            dm = (h.get("dm_response") or "").replace("\n", " ")[:600]
            lines.append(f"Oyuncu: {h.get('player_action', '')}\nDM: {dm}")
        await MemoryService(db).record_scene_outcome(
            "\n\n".join(lines), char_id, campaign_id, turn, provider or llm_engine.ollama)
    except Exception as exc:
        print(f"[Memory] Özet hatası: {exc}")
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────────────────
#  Savaş API (geriye dönük uyumluluk — HTML arayüzü)
# ──────────────────────────────────────────────────────────────────────────
@app.get("/combat/enemies")
async def list_enemies(db: Session = Depends(get_db)):
    return {
        m.monster_key: {"name": m.name_tr, "icon": "⚔", "hp": (m.base_stats or {}).get("hp", 10),
                        "ac": (m.base_stats or {}).get("ac", 12), "xp": (m.base_stats or {}).get("xp", 50),
                        "cr": m.challenge_rating}
        for m in db.query(Monster).all()
    }


@app.post("/combat/start")
async def start_combat_endpoint(req: CombatStartRequest, db: Session = Depends(get_db)):
    character, save = _load_active(db)
    if (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Zaten savaş devam ediyor")
    if save.status != "active":
        raise HTTPException(status_code=409, detail="Şu an savaş başlatılamaz")
    _, story = gsm.get_story_for(db, character)
    loc = story_mod.get_location(story, save.location_key)
    if loc.get("safe"):
        raise HTTPException(status_code=400, detail="Burası güvenli bir yer; savaşacak düşman yok")
    char_dict = character_to_dict(character)
    mems = party_mod.members(db, save)
    if len(mems) > 1:
        raise HTTPException(status_code=409, detail="Çok oyunculu oyunda savaş bu yolla başlatılamaz")
    party = [char_dict if m.id == character.id else character_to_dict(m) for m in mems] or [char_dict]
    enemies, monster = gsm.build_encounter(db, loc.get("env", ["forest"]), character.level, len(party))
    combat = gsm.make_combat_state(enemies, party)
    gsm.attach_battle_map(combat, story, save.location_key, party)
    from engine.game_service import create_combat_encounter
    enc = create_combat_encounter(db, character.id, monster, len(enemies), save.turn)
    save.combat, save.encounter_id = combat, enc.id
    db.commit()
    names = ", ".join(f"{e.get('icon', '⚔')} {e['name']}" for e in enemies)
    order = " → ".join(f"{o['name'].split()[0]} ({o['initiative']})" for o in combat["initiative_order"])
    return {"combat": combat, "message": f"⚔ Savaş başladı! {names}", "initiative_order": order,
            "encounter_id": enc.id, "state": _state(db, character, save, char_dict)}


@app.get("/combat/status")
async def combat_status(db: Session = Depends(get_db)):
    character, save = _load_active(db)
    db.commit()
    return {"combat": save.combat or gsm.empty_combat()}


@app.post("/combat/flee")
async def flee_combat(db: Session = Depends(get_db)):
    """Anlatımsız kaçma denemesi (eski arayüz). Yeni arayüz /action + combat_action=flee kullanır."""
    character, save = _load_active(db)
    if not (save.combat or {}).get("in_combat"):
        raise HTTPException(status_code=400, detail="Savaş mevcut değil")
    try:
        plan = process_party_turn(db, save, {character.id: TurnRequest(action="Kaç", combat_action="flee")}, actor=character)
    except TurnError as te:
        db.rollback()
        raise HTTPException(status_code=409, detail=str(te))
    db.commit()
    meta = next(e for e in plan.pre_events if e["type"] == "meta")
    success = plan.done_extra.get("combat_end") == "fled"
    if plan.history_entry:
        _store_narration(save.id, plan.history_entry["turn"], plan.fallback_text, False)
    return {
        "flee_result": {"success": success, "roll_raw": meta["dice"]["raw"], "modifier": meta["dice"]["modifier"],
                        "total": meta["dice"]["total"], "dc": meta["dc"]},
        "success": success, "damage_taken": meta["damage"], "character_hp": plan.char_dict["hp"],
        "combat": save.combat, "message": "Kaçmayı başardın! 🏃" if success else f"Kaçamadın! {meta['damage']} hasar aldın.",
        "game_over": save.status == "dead", "state": _state(db, character, save, plan.char_dict),
    }
