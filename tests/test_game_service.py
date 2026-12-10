"""GameService entegrasyon testi (geçici veritabanı; gerçek kayda dokunmaz).

Çalıştırma: python tests/test_game_service.py
"""
import os, sys, tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="dnd_gs_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(_TMP / 'gs.db').as_posix()}"   # gerçek kayda dokunma
os.environ["DND_USER_STORIES_DIR"] = str(_TMP / "stories")
sys.path.insert(0, str(ROOT))

from database.session import init_db, db_session
from database.models import Character, Campaign, Monster, CombatEncounter, CombatStatus
from engine.game_service import (
    create_character, character_to_dict, update_character_from_dict,
    get_active_character, get_campaigns, get_campaign, get_campaign_context,
    check_and_advance_stage, get_monster_for_location, monster_to_combat_template,
    create_combat_encounter, close_combat_encounter, check_and_apply_level_up,
    set_character_flag, get_character_flags,
)

print("DB baslatiliyor...")
init_db(seed=True)
print("OK: DB hazir\n")

with db_session() as db:
    # 1. Kampanya listesi
    campaigns = get_campaigns(db)
    print(f"OK: {len(campaigns)} kampanya bulundu")
    campaign = campaigns[0]
    ctx = get_campaign_context(campaign)
    assert campaign.title in ctx
    print(f"OK: Kampanya context: {ctx[:60]}...")

    # 2. Karakter oluşturma
    char, world = create_character(
        db=db, name="Test Kahraman", race="Human",
        char_class="Warrior",
        stats={"STR":16,"DEX":12,"CON":14,"INT":8,"WIS":10,"CHA":10},
        origin="wanderer", campaign_id=campaign.id
    )
    db.flush()
    print(f"OK: Karakter olusturuldu — ID:{char.id}, HP:{char.hp_current}/{char.hp_max}, AC:{char.ac}")
    assert char.campaign_id == campaign.id
    assert char.hp_current > 0

    # 3. character_to_dict
    char_dict = character_to_dict(char)
    assert char_dict["name"] == "Test Kahraman"
    assert char_dict["hp"]["current"] == char.hp_current
    print("OK: character_to_dict calisiyor")

    # 4. Canavar secimi
    monster = get_monster_for_location(db, ["forest", "cave"], character_level=1)
    assert monster is not None
    print(f"OK: Canavar secildi — {monster.name_tr} (CR {monster.challenge_rating}, rarity:{monster.rarity_weight})")
    
    tmpl = monster_to_combat_template(monster, 0, 2)
    assert tmpl["name"]
    assert tmpl["hp"]["current"] > 0
    print(f"OK: monster_to_combat_template — {tmpl['name']} HP:{tmpl['hp']['current']}")

    # 5. Combat encounter kaydi
    enc = create_combat_encounter(db, char.id, monster, 2, turn_number=1)
    db.flush()
    assert enc.id is not None
    assert enc.status == CombatStatus.active
    print(f"OK: CombatEncounter olusturuldu — ID:{enc.id}")

    close_combat_encounter(db, enc.id, CombatStatus.won, xp_gained=150, gold_gained=20)
    db.flush()
    enc_check = db.query(CombatEncounter).filter(CombatEncounter.id == enc.id).first()
    assert enc_check.status == CombatStatus.won
    assert enc_check.xp_awarded == 150
    print(f"OK: CombatEncounter kapatildi — XP:{enc_check.xp_awarded}")

    # 6. Karakter bayragi
    set_character_flag(db, char.id, "saved_elder", "true", turn_number=1)
    db.flush()
    flags = get_character_flags(db, char.id)
    assert flags.get("saved_elder") == "true"
    print("OK: CharacterFlag yazildi ve okundu")

    # 7. Kampanya aşama ilerlemesi
    old_stage = campaign.current_stage
    # Başlangıç trigger'ını test et
    result = check_and_advance_stage(db, campaign, char, event_type="campaign:start")
    db.flush()
    print(f"OK: Kampanya aşama kontrolü — eski:{old_stage}, yeni:{campaign.current_stage}, trigger:{result}")

    # 8. update_character_from_dict
    char_dict["hp"]["current"] = 5
    char_dict["experience"] = 350
    update_character_from_dict(db, char, char_dict)
    db.flush()
    assert char.hp_current == 5
    assert char.xp == 350
    print("OK: update_character_from_dict calisiyor")

    # 9. Seviye atlama (350 XP > 300 eşiği → Level 2)
    gained = check_and_apply_level_up(db, char, char_dict)
    db.flush()
    assert char.level == 2
    print(f"OK: Level-up! Level {char.level}, kazanilan yetenekler: {gained}")

print()
print(">>> Tum oyun servisi testleri BASARILI!")
