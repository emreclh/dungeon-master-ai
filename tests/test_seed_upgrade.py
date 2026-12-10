"""Seed senkronu: eski bir veritabanında init_db() yeni kampanya/NPC/canavarları eklemeli,
var olanları değiştirmemeli, tekrar çalışınca hiçbir şey eklememeli.

Geçici veritabanı; gerçek kayda dokunmaz. Çalıştırma: python tests/test_seed_upgrade.py
"""
import copy
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_seed_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'seed.db').as_posix()}"
os.environ["DND_USER_STORIES_DIR"] = str(TMP / "stories")
sys.path.insert(0, str(ROOT))


def counts(db):
    from database.models import Campaign, Monster, Npc
    return db.query(Campaign).count(), db.query(Monster).count(), db.query(Npc).count()


def main():
    from database import session as dbs
    from database.models import Campaign, Monster, Npc
    from database.seed_data import campaigns as camp_seed, monsters as mon_seed

    try:
        dbs.init_db()
        with dbs.db_session() as db:
            c0, m0, n0 = counts(db)
            assert c0 == len(camp_seed.CAMPAIGN_TEMPLATES) and m0 == len(mon_seed.MONSTER_SEED_DATA)
            # Oyuncunun değiştirdiği bir alan (ör. NPC ilişkisi) korunmalı
            npc = db.query(Npc).first()
            npc.disposition_score = 42
            first_ids = {c.theme: c.id for c in db.query(Campaign).all()}
        print(f"OK: boş veritabanı — {c0} kampanya, {m0} canavar, {n0} NPC")

        # "Kodun yeni sürümü": yeni kampanya, var olan kampanyaya yeni NPC, yeni canavar
        old_camps, old_mons = camp_seed.CAMPAIGN_TEMPLATES, mon_seed.MONSTER_SEED_DATA
        new_camp = copy.deepcopy(old_camps[0])
        new_camp.update({"title": "Test Limanı", "theme": "test_port",
                         "key_npcs": [{"id": "test_captain", "name": "Kaptan", "role": "Kaptan"}]})
        changed = copy.deepcopy(old_camps[1])
        changed["key_npcs"].append({"id": "test_miniboss", "name": "Ara Boss", "role": "Düşman"})
        changed["environment_tags"] = changed["environment_tags"] + ["test_tag"]
        changed["main_quest_summary"] = "DEĞİŞMEMELİ"
        new_mon = copy.deepcopy(old_mons[0])
        new_mon.update({"name": "Test Canavarı", "monster_key": "test_monster"})
        camp_seed.CAMPAIGN_TEMPLATES = [old_camps[0], changed, *old_camps[2:], new_camp]
        mon_seed.MONSTER_SEED_DATA = [*old_mons, new_mon]
        try:
            dbs.init_db()
            dbs.init_db()     # ikinci çalıştırma hiçbir şey eklememeli
        finally:
            camp_seed.CAMPAIGN_TEMPLATES, mon_seed.MONSTER_SEED_DATA = old_camps, old_mons

        with dbs.db_session() as db:
            c1, m1, n1 = counts(db)
            assert (c1, m1, n1) == (c0 + 1, m0 + 1, n0 + 2), ((c0, m0, n0), (c1, m1, n1))
            assert {c.theme: c.id for c in db.query(Campaign).all() if c.theme in first_ids} == first_ids
            cm = db.get(Campaign, first_ids[changed["theme"]])
            assert any(n["id"] == "test_miniboss" for n in cm.key_npcs)
            assert "test_tag" in cm.environment_tags
            assert cm.main_quest_summary != "DEĞİŞMEMELİ"
            assert db.query(Npc).filter(Npc.npc_key == "test_miniboss", Npc.campaign_id == cm.id).count() == 1
            assert db.query(Npc).filter(Npc.disposition_score == 42).count() == 1
            assert db.query(Monster).filter(Monster.name == "Test Canavarı").count() == 1
        print("OK: yeni sürüm seed'i — +1 kampanya, +1 canavar, +2 NPC; var olan kayıt ve alanlar değişmedi; "
              "ikinci çalıştırma bir şey eklemedi")
    finally:
        dbs.engine.dispose()
        shutil.rmtree(TMP, ignore_errors=True)
    print("\n>>> Seed senkron testi BASARILI!")


if __name__ == "__main__":
    main()
