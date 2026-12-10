"""MemoryService.record_scene_outcome: sahte LLM çıktısıyla hafıza kaydı (geçici DB, Ollama gerekmez).

Model çıktısındaki tipik sapmalar: npc_key yerine NPC adı, sayı yerine metin önem puanı,
bozuk satırlar, boşluklu/büyük harfli bayrak anahtarı. Hiçbiri tüm özeti düşürmemeli.

Çalıştırma: python tests/test_memory_service.py
"""
import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="dnd_mem_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(_TMP / 'mem.db').as_posix()}"   # gerçek kayda dokunma
os.environ["DND_USER_STORIES_DIR"] = str(_TMP / "stories")
sys.path.insert(0, str(ROOT))

from database.session import init_db, db_session            # noqa: E402
from database.models import Npc, NpcMemory, CharacterFlag, WorldEvent  # noqa: E402
from engine.game_service import get_campaigns, create_character        # noqa: E402
from engine.memory_service import MemoryService, _build_summary_prompt  # noqa: E402


class FakeLLM:
    def __init__(self, payload):
        self.payload = payload
        self.prompts = []

    async def summarize(self, messages):
        self.prompts.append(messages[-1]["content"])
        return "```json\n" + json.dumps(self.payload, ensure_ascii=False) + "\n```"


def main():
    init_db(seed=True)
    with db_session() as db:
        camp = get_campaigns(db)[0]
        char, _ = create_character(db=db, name="Hafıza", race="Human", char_class="Warrior",
                                   stats={"STR": 16, "DEX": 12, "CON": 14, "INT": 8, "WIS": 10, "CHA": 10},
                                   origin="wanderer", campaign_id=camp.id)
        db.flush()
        npcs = db.query(Npc).filter(Npc.campaign_id == camp.id).all()
        by_key = {n.npc_key: n for n in npcs}
        assert "old_merchant" in by_key, list(by_key)
        merchant = by_key["old_merchant"]
        other = next(n for n in npcs if n.npc_key != "old_merchant")
        absent = next(n for n in npcs if n.npc_key not in ("old_merchant", other.npc_key))

        fake = FakeLLM({
            "npc_memories": [
                {"npc_key": "old_merchant", "summary": "Oyuncu yardım sözü verdi", "sentiment": "positive",
                 "importance": 8},
                {"npc_key": merchant.name.split()[-1], "summary": "Adıyla anıldı", "sentiment": "neutral",
                 "importance": "7"},                                      # ad + metin önem puanı
                {"npc_key": other.name, "summary": "Tam adla", "sentiment": "bilinmez", "importance": None},
                {"npc_key": "yok_boyle_biri", "summary": "eşleşmemeli"},
                {"npc_key": absent.npc_key, "summary": "sahnede yoktu, yazılmamalı"},
                "bozuk satır",
            ],
            "world_events": [{"type": "uydurma", "description": "Köprü yıkıldı", "entities": "x"},
                             {"type": "combat_won"},
                             {"type": "combat_won", "description": "Goblin yenildi"},      # sistem zaten yazar
                             {"type": "milestone", "description": "Aşama 2'ye geçildi"}],  # sistem zaten yazar
            "character_flags": [{"key": "Saved Elder", "value": True}, {"key": ""}, 42],
        })
        counts = asyncio.run(MemoryService(db).record_scene_outcome(
            f"Bilinen NPC anahtarları: {', '.join(f'{n.npc_key} ({n.name})' for n in npcs)}\n\n"
            f"Oyuncu: selam\nDM: {merchant.name} başını kaldırıyor. Köşede {other.name} bekliyor.",
            char.id, camp.id, 5, fake))
        print("counts:", counts)
        assert counts == {"memories_added": 3, "events_added": 1, "flags_added": 1}, counts

        mems = db.query(NpcMemory).filter(NpcMemory.character_id == char.id).all()
        assert sorted(m.npc_id for m in mems) == sorted([merchant.id, merchant.id, other.id])
        assert {m.importance_score for m in mems} == {8, 7, 5}
        flag = db.query(CharacterFlag).filter(CharacterFlag.character_id == char.id,
                                              CharacterFlag.flag_key == "saved_elder").one()
        assert flag.flag_value == "True"
        ev = db.query(WorldEvent).filter(WorldEvent.description == "Köprü yıkıldı").one()
        assert ev.affected_entities == {}
        print("OK: anahtar/ad eşleme, metin önem puanı, bozuk satırlar, bayrak anahtarı")

        # Bağlamda hafıza görünür mü?
        ctx = MemoryService(db).get_scene_context(char.id, merchant.current_location, camp.id, 6)
        assert "Oyuncu yardım sözü verdi" in ctx, ctx
        print("OK: hafıza sahne bağlamına giriyor")

    # Uzun dökümde başlık (NPC listesi) ve en yeni turlar korunur
    long = "Bilinen NPC anahtarları: a (A)\n" + "\n".join(f"Oyuncu: hamle {i}\nDM: {'x' * 200}" for i in range(30))
    p = _build_summary_prompt(long)
    assert "Bilinen NPC anahtarları" in p and "hamle 29" in p and "hamle 0\n" not in p
    print("OK: uzun dökümde başlık ve son turlar korunuyor")
    print("\n>>> Hafıza servisi testi BASARILI!")


if __name__ == "__main__":
    main()
