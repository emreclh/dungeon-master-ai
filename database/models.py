"""
SQLAlchemy ORM Modelleri — D&D Oyun Motoru Veritabanı Şeması

Tasarım prensipleri:
- JSON sütunlar: dinamik/esnek veriler için (stat'lar, envanter, hafıza)
- İlişkisel sütunlar: sorgulama/filtreleme gerektiren veriler için
- Tüm tablolar UTC timestamp ile izlenir
- SQLite (dev) ve PostgreSQL (prod) ile uyumlu
"""
import json
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Column, Integer, String, Float, Text, DateTime,
    ForeignKey, Boolean, Enum as SAEnum,
    UniqueConstraint, Index,
)
from sqlalchemy.orm import DeclarativeBase, relationship
from sqlalchemy.types import TypeDecorator, TEXT
import enum


# ──────────────────────────────────────────────────────────────
#  JSON Tip Sarmalayıcısı (SQLite uyumlu)
# ──────────────────────────────────────────────────────────────
class JSONType(TypeDecorator):
    """
    JSON veriyi TEXT olarak saklar.
    SQLite native JSON desteklemez; PostgreSQL'de JSON sütununa dönüşür.
    """
    impl = TEXT
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Any) -> str | None:
        if value is not None:
            return json.dumps(value, ensure_ascii=False)
        return None

    def process_result_value(self, value: str | None, dialect: Any) -> Any:
        if value is not None:
            return json.loads(value)
        return None


# ──────────────────────────────────────────────────────────────
#  Enum Tanımları
# ──────────────────────────────────────────────────────────────
class SentimentEnum(str, enum.Enum):
    positive = "positive"
    negative = "negative"
    neutral  = "neutral"


class CombatStatus(str, enum.Enum):
    active  = "active"
    won     = "won"
    lost    = "lost"
    fled    = "fled"


class RelationshipType(str, enum.Enum):
    ally     = "ally"
    enemy    = "enemy"
    neutral  = "neutral"
    romantic = "romantic"
    mentor   = "mentor"
    rival    = "rival"


class WorldEventType(str, enum.Enum):
    quest_completed  = "quest_completed"
    npc_killed       = "npc_killed"
    faction_changed  = "faction_changed"
    location_visited = "location_visited"
    item_acquired    = "item_acquired"
    combat_won       = "combat_won"
    combat_lost      = "combat_lost"
    milestone        = "milestone"


# ──────────────────────────────────────────────────────────────
#  Base
# ──────────────────────────────────────────────────────────────
class Base(DeclarativeBase):
    pass


# ──────────────────────────────────────────────────────────────
#  characters — oyuncu karakterleri
# ──────────────────────────────────────────────────────────────
class Character(Base):
    """
    Oyuncu karakteri.
    stats: {"STR": 16, "DEX": 12, "CON": 14, "INT": 8, "WIS": 10, "CHA": 10}
    inventory: [{"name": "Kılıç", "type": "weapon", ...}, ...]
    """
    __tablename__ = "characters"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    session_id      = Column(String(36), unique=True, nullable=False, index=True)
    name            = Column(String(60), nullable=False)
    race            = Column(String(30), nullable=False)
    char_class      = Column(String(30), nullable=False)
    level           = Column(Integer, default=1, nullable=False)
    xp              = Column(Integer, default=0, nullable=False)
    proficiency     = Column(Integer, default=2, nullable=False)

    # İstatistikler — JSON (STR/DEX/CON/INT/WIS/CHA)
    stats           = Column(JSONType, nullable=False)
    modifiers       = Column(JSONType, nullable=False)

    # Savaş değerleri
    hp_current      = Column(Integer, nullable=False)
    hp_max          = Column(Integer, nullable=False)
    mana_current    = Column(Integer, default=0)
    mana_max        = Column(Integer, default=0)
    ac              = Column(Integer, default=10, nullable=False)

    # Ekipman & Envanter — JSON
    equipment       = Column(JSONType, default=dict)
    inventory       = Column(JSONType, default=list)
    skills_learned  = Column(JSONType, default=list)   # kazanılmış sınıf özellikleri (görüntü; engine/progression)
    status_effects  = Column(JSONType, default=list)
    # seçimler, büyü kitabı/hazırlanan büyüler, kaynak kullanımları, bekleyen seviye seçimleri
    class_data      = Column(JSONType, default=dict)
    completed_campaigns = Column(JSONType, default=list)   # [{"campaign_id", "title", "ending", "level"}]

    gold            = Column(Integer, default=50)
    origin          = Column(String(30), default="wanderer")

    # Meta
    created_at      = Column(DateTime, default=datetime.utcnow, nullable=False)
    last_played_at  = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)
    is_active       = Column(Boolean, default=True)

    # İlişkiler
    campaign_id     = Column(Integer, ForeignKey("campaigns.id"), nullable=True)
    campaign        = relationship("Campaign", back_populates="characters")
    flags           = relationship("CharacterFlag", back_populates="character", cascade="all, delete-orphan")
    memories        = relationship("NpcMemory", back_populates="character", cascade="all, delete-orphan")
    relationships_  = relationship("CharacterRelationship", back_populates="character", cascade="all, delete-orphan")
    encounters      = relationship("CombatEncounter", back_populates="character", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Character {self.name} ({self.char_class} Lv{self.level})>"


# ──────────────────────────────────────────────────────────────
#  campaigns — kampanya iskelet verileri
# ──────────────────────────────────────────────────────────────
class Campaign(Base):
    """
    Kampanya iskeleti — ana quest hattı burada saklanır, LLM'e güvenilmez.

    major_plot_points: [
        {
          "stage": 1,
          "title": "Tavernada Karşılaşma",
          "description": "...",
          "trigger_condition": "npc_met:tavern_keeper",
          "unlocks_location": "dark_forest"
        },
        ...
    ]
    key_npcs: [{"id": "old_merchant", "name": "Yaşlı Tüccar", "role": "..."}]
    """
    __tablename__ = "campaigns"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    title               = Column(String(120), nullable=False)
    theme               = Column(String(60), nullable=False)  # "dark_fantasy", "dungeon_crawl", vb.
    main_quest_summary  = Column(Text, nullable=False)
    key_npcs            = Column(JSONType, default=list)
    major_plot_points   = Column(JSONType, default=list)   # 3-5 dönüm noktası
    current_stage       = Column(Integer, default=1)
    starting_location   = Column(String(80), default="Shadowveil Tavernası")
    environment_tags    = Column(JSONType, default=list)   # ["forest", "cave", "tavern"]

    created_at          = Column(DateTime, default=datetime.utcnow)
    is_template         = Column(Boolean, default=True)    # True = hazır şablon
    story_data          = Column(JSONType, nullable=True)  # kullanıcı hikâyesinin ham JSON'u (yerleşikte boş)

    # İlişkiler
    characters          = relationship("Character", back_populates="campaign")
    npcs                = relationship("Npc", back_populates="campaign", cascade="all, delete-orphan")
    world_events        = relationship("WorldEvent", back_populates="campaign", cascade="all, delete-orphan")

    def __repr__(self) -> str:
        return f"<Campaign '{self.title}' Stage {self.current_stage}>"


# ──────────────────────────────────────────────────────────────
#  npcs — oyun içi NPC'ler
# ──────────────────────────────────────────────────────────────
class Npc(Base):
    """
    NPC kaydı. disposition_score: -100 (düşman) → +100 (dost).

    personality_traits: {
        "openness": 0.7, "conscientiousness": 0.8,
        "extraversion": 0.5, "agreeableness": 0.6, "neuroticism": 0.3
    }
    """
    __tablename__ = "npcs"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    npc_key             = Column(String(60), nullable=False)  # "tavern_keeper", "old_merchant" vb.
    name                = Column(String(80), nullable=False)
    role                = Column(String(80), default="")      # "Taverna Sahibi", "Büyücü" vb.
    personality_traits  = Column(JSONType, default=dict)
    current_location    = Column(String(80), default="")
    disposition_score   = Column(Integer, default=0)          # -100 → +100
    last_seen_turn      = Column(Integer, default=0)
    is_alive            = Column(Boolean, default=True)
    secrets             = Column(JSONType, default=list)      # NPC'nin bildiği sırlar

    campaign_id         = Column(Integer, ForeignKey("campaigns.id"), nullable=False)
    campaign            = relationship("Campaign", back_populates="npcs")
    memories            = relationship("NpcMemory", back_populates="npc", cascade="all, delete-orphan")
    relationships_      = relationship("CharacterRelationship", back_populates="npc", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("npc_key", "campaign_id", name="uq_npc_campaign"),
        Index("ix_npc_location", "current_location"),
    )

    def __repr__(self) -> str:
        return f"<Npc {self.name} @ {self.current_location} (disposition: {self.disposition_score})>"


# ──────────────────────────────────────────────────────────────
#  npc_memories — NPC'lerin oyuncuya dair kısa anıları
# ──────────────────────────────────────────────────────────────
class NpcMemory(Base):
    """
    NPC hafıza kaydı.
    importance_score 1-10: yüksek → LLM context'e önce eklenir.
    Sahne özeti LLM tarafından üretilir, MemoryService tarafından saklanır.
    """
    __tablename__ = "npc_memories"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    npc_id          = Column(Integer, ForeignKey("npcs.id"), nullable=False)
    character_id    = Column(Integer, ForeignKey("characters.id"), nullable=False)

    event_summary   = Column(Text, nullable=False)   # "Oyuncu 3 tur önce kardeşimi kurtardı"
    sentiment       = Column(SAEnum(SentimentEnum), default=SentimentEnum.neutral)
    importance_score= Column(Integer, default=5)     # 1-10
    turn_number     = Column(Integer, default=0)
    timestamp       = Column(DateTime, default=datetime.utcnow)

    npc             = relationship("Npc", back_populates="memories")
    character       = relationship("Character", back_populates="memories")

    __table_args__ = (
        Index("ix_mem_npc_importance", "npc_id", "importance_score"),
        Index("ix_mem_char_turn", "character_id", "turn_number"),
    )

    def __repr__(self) -> str:
        return f"<NpcMemory npc={self.npc_id} char={self.character_id} score={self.importance_score}>"


# ──────────────────────────────────────────────────────────────
#  world_events — kampanya boyunca kaydedilen olaylar
# ──────────────────────────────────────────────────────────────
class WorldEvent(Base):
    """
    Dünya olayı kaydı.
    affected_entities: {"npc_ids": [1,2], "location": "dark_forest", "item": "sword"}
    """
    __tablename__ = "world_events"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    campaign_id         = Column(Integer, ForeignKey("campaigns.id"), nullable=False)
    event_type          = Column(SAEnum(WorldEventType), nullable=False)
    description         = Column(Text, nullable=False)
    affected_entities   = Column(JSONType, default=dict)
    turn_number         = Column(Integer, default=0)
    created_at          = Column(DateTime, default=datetime.utcnow)

    campaign            = relationship("Campaign", back_populates="world_events")

    __table_args__ = (
        Index("ix_we_campaign_turn", "campaign_id", "turn_number"),
    )


# ──────────────────────────────────────────────────────────────
#  character_flags — oyuncu kararlarının kalıcı bayrakları
# ──────────────────────────────────────────────────────────────
class CharacterFlag(Base):
    """
    Karakter kararı/eylemi kaydı.
    Örnekler:
      flag_key="saved_village_elder", flag_value="true"
      flag_key="faction_alignment", flag_value="shadow_guild"
    """
    __tablename__ = "character_flags"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    character_id    = Column(Integer, ForeignKey("characters.id"), nullable=False)
    flag_key        = Column(String(80), nullable=False)
    flag_value      = Column(String(200), default="true")
    set_at_turn     = Column(Integer, default=0)
    created_at      = Column(DateTime, default=datetime.utcnow)

    character       = relationship("Character", back_populates="flags")

    __table_args__ = (
        UniqueConstraint("character_id", "flag_key", name="uq_char_flag"),
        Index("ix_flag_char", "character_id"),
    )

    def __repr__(self) -> str:
        return f"<Flag {self.flag_key}={self.flag_value}>"


# ──────────────────────────────────────────────────────────────
#  relationships — karakter ↔ NPC ilişki ağı
# ──────────────────────────────────────────────────────────────
class CharacterRelationship(Base):
    """
    Karakter-NPC ilişki kaydı.
    strength_score: -100 (derin düşmanlık) → +100 (derin dostluk)
    """
    __tablename__ = "relationships"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    character_id        = Column(Integer, ForeignKey("characters.id"), nullable=False)
    npc_id              = Column(Integer, ForeignKey("npcs.id"), nullable=False)
    relationship_type   = Column(SAEnum(RelationshipType), default=RelationshipType.neutral)
    strength_score      = Column(Integer, default=0)   # -100 → +100
    updated_at          = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    character           = relationship("Character", back_populates="relationships_")
    npc                 = relationship("Npc", back_populates="relationships_")

    __table_args__ = (
        UniqueConstraint("character_id", "npc_id", name="uq_char_npc_rel"),
    )


# ──────────────────────────────────────────────────────────────
#  monsters — D&D SRD tabanlı canavar veritabanı
# ──────────────────────────────────────────────────────────────
class Monster(Base):
    """
    Canavar şablonu.

    base_stats: {
        "hp": 7, "ac": 11, "atk_bonus": 2,
        "damage_dice": "1d4+1", "xp": 50,
        "speed": 30, "save_dc": null
    }
    environment_tags: ["forest", "cave", "ruins"]  — lokasyona göre filtreleme
    rarity_weight: 1-100 (yüksek = daha sık çıkar)
    flavor_prompt_hint: LLM'e görünüm/davranış ipucu (kısa metin)

    Kaynak: D&D 5e SRD 5.1 (OGL) — telif uyumlu istatistik blokları
    """
    __tablename__ = "monsters"

    id                  = Column(Integer, primary_key=True, autoincrement=True)
    monster_key         = Column(String(60), unique=True, nullable=False)   # "goblin", "skeleton"
    name                = Column(String(80), nullable=False)
    name_tr             = Column(String(80), nullable=False)                 # Türkçe isim
    challenge_rating    = Column(Float, default=0.25)                        # CR (SRD değeri)
    base_stats          = Column(JSONType, nullable=False)
    environment_tags    = Column(JSONType, default=list)
    rarity_weight       = Column(Integer, default=50)                        # 1-100
    flavor_prompt_hint  = Column(Text, default="")
    is_rare             = Column(Boolean, default=False)                     # Özel/nadir canavar
    loot_table          = Column(JSONType, default=dict)                     # {"gold": [min, max], "items": [...]}

    encounters          = relationship("CombatEncounter", back_populates="monster")

    __table_args__ = (
        Index("ix_monster_rarity", "rarity_weight"),
    )

    def __repr__(self) -> str:
        return f"<Monster {self.name_tr} (CR {self.challenge_rating}, rarity={self.rarity_weight})>"


# ──────────────────────────────────────────────────────────────
#  combat_encounters — savaş kayıtları
# ──────────────────────────────────────────────────────────────
class CombatEncounter(Base):
    """
    Savaş karşılaşma kaydı.
    turn_log: [{"round": 1, "actor": "player", "action": "attack", "roll": 15, "damage": 8}, ...]
    """
    __tablename__ = "combat_encounters"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    character_id    = Column(Integer, ForeignKey("characters.id"), nullable=False)
    monster_id      = Column(Integer, ForeignKey("monsters.id"), nullable=True)
    monster_count   = Column(Integer, default=1)
    monster_hp_json = Column(JSONType, default=list)    # [{"id": "g1", "hp": 7}, ...]
    turn_log        = Column(JSONType, default=list)
    status          = Column(SAEnum(CombatStatus), default=CombatStatus.active)
    xp_awarded      = Column(Integer, default=0)
    gold_awarded    = Column(Integer, default=0)
    turn_number     = Column(Integer, default=0)        # Oyun turu
    started_at      = Column(DateTime, default=datetime.utcnow)
    ended_at        = Column(DateTime, nullable=True)

    character       = relationship("Character", back_populates="encounters")
    monster         = relationship("Monster", back_populates="encounters")

    __table_args__ = (
        Index("ix_enc_char_status", "character_id", "status"),
    )

    def __repr__(self) -> str:
        return f"<CombatEncounter char={self.character_id} monster={self.monster_id} status={self.status}>"


# ──────────────────────────────────────────────────────────────
#  game_saves — grup (party) oturumu: paylaşılan hikâye durumu
# ──────────────────────────────────────────────────────────────
class GameSave(Base):
    """
    Bir grubun (party) oyun ilerlemesi — hikâye durumu gruba aittir: kampanya, aşama, konum, ziyaret edilenler,
    tanışılan NPC'ler, yan görevler, ara boss'lar, NPC ilişkileri, zaman/hava, savaş, geçmiş.
    Karaktere özel olanlar (can, mana, envanter, ekipman, büyüler, XP, altın, kaynaklar) Character'da kalır.
    Üyeler party_members tablosundadır (engine/party.py); character_id grubu kuran (lider) karakterdir.
    Uygulama kapansa bile oyun kaldığı yerden sürer.

    status: "active" | "awaiting_choice" (boss yenildi, son seçimi bekleniyor)
            | "completed" (kampanya bitti) | "dead" (karakter düştü)
    world:   {"current_location", "time_of_day", "weather", "active_quest"}
    combat:  savaş durumu (in_combat, round, initiative_order, enemies, is_boss)
    history: [{"turn", "player_action", "dice_roll", "dm_response", ...}]
    stats:   {"kills", "deaths", "gold_earned", "potions_used", "bosses"}
    """
    __tablename__ = "game_saves"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    character_id    = Column(Integer, ForeignKey("characters.id"), unique=True, nullable=False)
    campaign_id     = Column(Integer, ForeignKey("campaigns.id"), nullable=True)
    location_key    = Column(String(60), default="")
    world           = Column(JSONType, default=dict)
    combat          = Column(JSONType, default=dict)
    history         = Column(JSONType, default=list)
    turn            = Column(Integer, default=0)
    campaign_stage  = Column(Integer, default=1)
    status          = Column(String(20), default="active")
    ending          = Column(String(40), default="")
    visited         = Column(JSONType, default=list)
    met_npcs        = Column(JSONType, default=list)
    stats           = Column(JSONType, default=dict)
    encounter_id    = Column(Integer, nullable=True)
    boss_defeated   = Column(Boolean, default=False)
    npc_relations   = Column(JSONType, default=dict)   # {"scores": {npc_key: -100…+100}, "gifted": [npc_key]}
    minibosses      = Column(JSONType, default=list)   # yenilen ara boss anahtarları
    side_quests     = Column(JSONType, default=dict)   # {quest_id: {"status", "wins"}} (engine/side_quests.py)
    mode            = Column(String(20), default="")   # "multiplayer" → odayla oynanan grup; boş/NULL → tek kişilik
    gm              = Column(JSONType, default=None)   # insan GM: {"name","key","leader","ai","fog","open","log","notes"};
                                                       # NULL → anlatıcı yapay zekâ. Oyunculara hiç gönderilmez (engine/gm.py)
    updated_at      = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    def __repr__(self) -> str:
        return f"<GameSave char={self.character_id} stage={self.campaign_stage} status={self.status}>"


# grup = oturum. Kod içinde "Party" adıyla da kullanılabilir.
Party = GameSave


# ──────────────────────────────────────────────────────────────
#  party_members — gruba üye karakterler
# ──────────────────────────────────────────────────────────────
class PartyMember(Base):
    """Bir karakterin üyesi olduğu grup (oturum). Karakter aynı anda tek gruptadır.
    seat: tur ve inisiyatif eşitliklerinde sıra (0 = lider)."""
    __tablename__ = "party_members"

    id              = Column(Integer, primary_key=True, autoincrement=True)
    save_id         = Column(Integer, ForeignKey("game_saves.id"), nullable=False, index=True)
    character_id    = Column(Integer, ForeignKey("characters.id"), unique=True, nullable=False)
    seat            = Column(Integer, default=0, nullable=False)
    player_name     = Column(String(60), default="")   # koltuğun oyuncusu
    player_key      = Column(String(64), default="")   # oyuncu jetonunun SHA-256 özeti; boş → koltuk boş
    joined_at       = Column(DateTime, default=datetime.utcnow)

    def __repr__(self) -> str:
        return f"<PartyMember save={self.save_id} char={self.character_id} seat={self.seat}>"
