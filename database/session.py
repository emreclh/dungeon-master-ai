"""
Veritabanı Oturumu — SQLAlchemy bağlantı yönetimi.

Özellikler:
- SQLite (geliştirme) / PostgreSQL (prod) — config'den seçilir
- Lazy initialization — ilk çağrıda bağlanır
- init_db() — tabloları oluşturur + seed data yükler
- get_db() — FastAPI dependency injection için generator
"""
import json
from pathlib import Path
from contextlib import contextmanager
from typing import Generator

from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import sessionmaker, Session
from sqlalchemy.pool import StaticPool

from database.models import Base

# ──────────────────────────────────────────────────────────────
#  Config okuma (circular import olmadan)
# ──────────────────────────────────────────────────────────────
_CFG_PATH = Path(__file__).parent.parent / "config" / "config.json"


def _load_db_url() -> tuple[str, bool]:
    """(db_url, echo) döndürür."""
    if _CFG_PATH.exists():
        try:
            with open(_CFG_PATH, encoding="utf-8") as f:
                cfg = json.load(f)
            db_cfg = cfg.get("database", {})
            return db_cfg.get("url", "sqlite:///./saves/dnd_game.db"), db_cfg.get("echo", False)
        except Exception:
            pass
    return "sqlite:///./saves/dnd_game.db", False


_DB_URL, _DB_ECHO = _load_db_url()

# Ortam değişkeniyle geçersiz kılma (testler için)
import os as _os
_DB_URL = _os.environ.get("DND_DB_URL", _DB_URL)

# Göreli SQLite yolunu proje köküne göre çöz (uygulama hangi klasörden başlatılırsa başlatılsın)
_PROJECT_ROOT = Path(__file__).parent.parent
if _DB_URL.startswith("sqlite:///./"):
    _DB_URL = "sqlite:///" + str((_PROJECT_ROOT / _DB_URL[len("sqlite:///./"):]).resolve()).replace("\\", "/")

# ──────────────────────────────────────────────────────────────
#  Engine Oluşturma
# ──────────────────────────────────────────────────────────────
def _make_engine():
    """DB URL'e göre uygun engine oluşturur."""
    if _DB_URL.startswith("sqlite:///") and not _DB_URL.startswith("sqlite:///:memory:"):
        Path(_DB_URL[len("sqlite:///"):]).parent.mkdir(parents=True, exist_ok=True)

    if _DB_URL.startswith("sqlite"):
        # SQLite — WAL modu + foreign key desteği
        engine = create_engine(
            _DB_URL,
            echo=_DB_ECHO,
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragmas(dbapi_conn, _):
            cursor = dbapi_conn.cursor()
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.close()

        return engine
    else:
        # PostgreSQL veya diğer
        return create_engine(_DB_URL, echo=_DB_ECHO, pool_pre_ping=True)


engine = _make_engine()

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
    expire_on_commit=False,
)


# ──────────────────────────────────────────────────────────────
#  FastAPI Dependency
# ──────────────────────────────────────────────────────────────
def get_db() -> Generator[Session, None, None]:
    """
    FastAPI route'larında kullanılır:
        db: Session = Depends(get_db)
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────
#  Context Manager (CLI / Script kullanımı)
# ──────────────────────────────────────────────────────────────
@contextmanager
def db_session() -> Generator[Session, None, None]:
    """
    CLI ve script'lerde kullanılır:
        with db_session() as db:
            db.query(Character)...
    """
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


# ──────────────────────────────────────────────────────────────
#  Veritabanı İlk Kurulum
# ──────────────────────────────────────────────────────────────
def init_db(seed: bool = True) -> None:
    """
    Tabloları oluşturur ve ilk seed veriyi yükler.
    Mevcut tablolar etkilenmez (idempotent).
    """
    # Tüm tabloları oluştur
    Base.metadata.create_all(bind=engine)
    _add_missing_columns()
    _migrate_parties()

    if not seed:
        return

    with db_session() as db:
        _seed_monsters(db)
        _seed_campaigns(db)
        from engine import story_library
        story_library.sync(db)                  # stories/user/*.json


def _migrate_parties() -> None:
    """Eski kayıtlar 1 kişilik gruba taşınır (party_members satırı eklenir; hiçbir veri silinmez)."""
    from engine import party
    with db_session() as db:
        n = party.migrate_all(db)
    if n:
        print(f"[DB] Göç: {n} kayıt 1 kişilik gruba taşındı.")


def _add_missing_columns() -> None:
    """Basit, sadece-ekleyen göç: modelde olup tabloda olmayan sütunları ALTER TABLE ile ekler.
    create_all mevcut tabloları değiştirmediği için eski kayıtlar (saves/) yeni sütunlarla da açılabilsin.
    Veri silmez, sütun değiştirmez; yeni sütunlar NULL başlar (kod None'u boş değer sayar)."""
    from sqlalchemy import inspect
    insp = inspect(engine)
    existing_tables = set(insp.get_table_names())
    with engine.begin() as conn:
        for table in Base.metadata.sorted_tables:
            if table.name not in existing_tables:
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name in have:
                    continue
                coltype = col.type.compile(dialect=engine.dialect)
                conn.execute(text(f'ALTER TABLE "{table.name}" ADD COLUMN "{col.name}" {coltype}'))
                print(f"[DB] Göç: {table.name}.{col.name} sütunu eklendi.")


def _seed_monsters(db: Session) -> None:
    """Seed'deki canavarlardan veritabanında olmayanları ekler (monster_key'e göre). Var olanlara dokunmaz,
    böylece eski kayıtlar da yeni canavarları alır."""
    from database.models import Monster
    from database.seed_data.monsters import MONSTER_SEED_DATA
    have = {k for (k,) in db.query(Monster.monster_key).all()}
    added = 0
    for data in MONSTER_SEED_DATA:
        if data["monster_key"] not in have:
            db.add(Monster(**data))
            added += 1
    db.flush()
    if added:
        print(f"[DB] {added} canavar yüklendi.")


def _seed_campaigns(db: Session) -> None:
    """Şablon kampanyaları senkronlar: olmayan kampanyayı (temaya göre) ekler; var olan şablona
    sadece eksik NPC'leri ve ortam etiketlerini ekler. Var olan alanları değiştirmez, hiçbir şey silmez.
    Her şablon NPC'si için kampanyaya bağlı Npc kaydı yoksa oluşturur (kayıtlı oyunlar yeni NPC'leri görsün)."""
    from database.models import Campaign, Npc
    from database.seed_data.campaigns import CAMPAIGN_TEMPLATES
    added = 0
    for data in CAMPAIGN_TEMPLATES:
        camp = (db.query(Campaign).filter(Campaign.theme == data["theme"], Campaign.is_template == True).first()  # noqa: E712
                or db.query(Campaign).filter(Campaign.title == data["title"]).first())
        if camp is None:
            camp = Campaign(**data)
            db.add(camp)
            db.flush()
            added += 1
        else:
            have_ids = {n.get("id") for n in (camp.key_npcs or [])}
            extra = [n for n in data.get("key_npcs", []) if n.get("id") not in have_ids]
            if extra:
                camp.key_npcs = list(camp.key_npcs or []) + extra
            tags = list(camp.environment_tags or [])
            more = [t for t in data.get("environment_tags", []) if t not in tags]
            if more:
                camp.environment_tags = tags + more
        have_npcs = {k for (k,) in db.query(Npc.npc_key).filter(Npc.campaign_id == camp.id).all()}
        for n in camp.key_npcs or []:
            if n.get("id") and n["id"] not in have_npcs:
                db.add(Npc(npc_key=n["id"], name=n.get("name", "Bilinmeyen"), role=n.get("role", ""),
                           personality_traits={"description": n.get("personality", "")},
                           current_location=n.get("location", ""), disposition_score=n.get("disposition", 0),
                           campaign_id=camp.id))
    db.flush()
    if added:
        print(f"[DB] {added} kampanya şablonu yüklendi.")
