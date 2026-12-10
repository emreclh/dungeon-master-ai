"""
MemoryService — NPC hafızası ve sahne context yönetimi.

Mimari prensipler:
1. LLM'in hafızasına güvenilmez — her şey DB'de saklanır
2. Her LLM çağrısından önce get_scene_context() → doğal dil özeti üretilir
3. Her sahne sonunda record_scene_outcome() → önemli olaylar DB'ye yazılır
4. İlk aşamada embedding yok — importance_score + turn_number ile SQL sıralama
5. Context LLM'e ham JSON değil, doğal dilde kısa paragraf olarak verilir
"""
import json
import asyncio
import re
from datetime import datetime
from typing import Optional

from sqlalchemy.orm import Session
from sqlalchemy import desc

from database.models import (
    Character, Npc, NpcMemory, CharacterFlag,
    WorldEvent, Campaign, WorldEventType, SentimentEnum,
)


class MemoryService:
    """
    Sahne context üretimi ve hafıza kaydı.

    Kullanım:
        memory = MemoryService(db)
        context_text = memory.get_scene_context(character_id=1, location="Shadowveil")
        # → "Bu mekânda Rowan adlı taverna sahibi var. ..."

        await memory.record_scene_outcome(
            scene_transcript="...",
            character_id=1,
            campaign_id=1,
            current_turn=5,
            ollama_client=ollama,
        )
    """

    # Context'e alınacak maksimum hafıza sayısı
    MAX_MEMORIES_PER_NPC = 5
    # Toplam context uzunluğu sınırı (karakter)
    MAX_CONTEXT_LENGTH = 1500

    def __init__(self, db: Session):
        self.db = db

    # ──────────────────────────────────────────────────────────────
    #  1. Sahne Context Üretimi
    # ──────────────────────────────────────────────────────────────

    def get_scene_context(
        self,
        character_id: int,
        location: str,
        campaign_id: Optional[int] = None,
        current_turn: int = 0,
    ) -> str:
        """
        Mevcut sahne için LLM'e verilecek doğal dil context özeti üretir.

        Çıktı formatı (Türkçe, doğal dil):
            "MEVCUT KONUM: [lokasyon]
             MEKANDAKI NPC'LER: ...
             OYUNCUNUN ÖNEMLİ KARARLARI: ...
             SON OLAYLAR: ..."

        Returns: str — LLM system prompt'una eklenecek özet metin
        """
        parts: list[str] = []

        # Lokasyon bilgisi
        parts.append(f"MEVCUT KONUM: {location}")

        # Lokasyondaki NPC'ler ve hafızaları
        npc_section = self._build_npc_context(character_id, location, current_turn, campaign_id)
        if npc_section:
            parts.append(npc_section)

        # Karakter kararları (flag'ler)
        flags_section = self._build_flags_context(character_id)
        if flags_section:
            parts.append(flags_section)

        # Son dünya olayları
        if campaign_id:
            events_section = self._build_events_context(campaign_id, current_turn)
            if events_section:
                parts.append(events_section)

        context = "\n\n".join(parts)

        # Uzunluk sınırı
        if len(context) > self.MAX_CONTEXT_LENGTH:
            context = context[:self.MAX_CONTEXT_LENGTH] + "..."

        return context

    def _build_npc_context(
        self, character_id: int, location: str, current_turn: int,
        campaign_id: Optional[int] = None,
    ) -> str:
        """Bu lokasyondaki NPC'leri ve hafızalarını doğal dilde özetler."""
        # Lokasyondaki NPC'leri bul
        q = self.db.query(Npc).filter(Npc.current_location == location, Npc.is_alive == True)
        if campaign_id:
            q = q.filter(Npc.campaign_id == campaign_id)
        npcs = q.all()

        if not npcs:
            return ""

        npc_lines: list[str] = []

        for npc in npcs:
            # Bu NPC'nin bu karaktere ait önemli hafızalarını al
            memories = (
                self.db.query(NpcMemory)
                .filter(
                    NpcMemory.npc_id == npc.id,
                    NpcMemory.character_id == character_id,
                )
                .order_by(
                    desc(NpcMemory.importance_score),
                    desc(NpcMemory.turn_number),
                )
                .limit(self.MAX_MEMORIES_PER_NPC)
                .all()
            )

            # Disposition → ilişki metni
            disposition = npc.disposition_score
            if disposition >= 60:
                rel_text = "sıcak ve güvenilir biri olarak"
            elif disposition >= 20:
                rel_text = "temkinli ama iyi niyetli biri olarak"
            elif disposition >= -20:
                rel_text = "nötr bir şekilde"
            elif disposition >= -60:
                rel_text = "şüpheyle"
            else:
                rel_text = "açık düşmanlıkla"

            line = f"• {npc.name} ({npc.role}) seni {rel_text} karşılar."

            if memories:
                memory_texts = [f'"{m.event_summary}"' for m in memories]
                line += f" Hatırladıkları: {'; '.join(memory_texts[:3])}."

            npc_lines.append(line)

        return "MEKANDAKI KİŞİLER:\n" + "\n".join(npc_lines)

    def _build_flags_context(self, character_id: int) -> str:
        """Önemli karakter kararlarını/bayraklarını özetler."""
        flags = (
            self.db.query(CharacterFlag)
            .filter(CharacterFlag.character_id == character_id)
            .order_by(desc(CharacterFlag.set_at_turn))
            .limit(8)
            .all()
        )

        if not flags:
            return ""

        flag_lines = []
        for flag in flags:
            # flag_key'i insan okunabilir formata çevir
            readable = flag.flag_key.replace("_", " ").capitalize()
            flag_lines.append(f"• {readable}: {flag.flag_value}")

        return "OYUNCUNUN ÖNEMLİ KARARLARI:\n" + "\n".join(flag_lines)

    def _build_events_context(
        self, campaign_id: int, current_turn: int, look_back: int = 5
    ) -> str:
        """Son dünya olaylarını özetler."""
        events = (
            self.db.query(WorldEvent)
            .filter(
                WorldEvent.campaign_id == campaign_id,
                WorldEvent.turn_number >= max(0, current_turn - look_back),
            )
            .order_by(desc(WorldEvent.turn_number))
            .limit(5)
            .all()
        )

        if not events:
            return ""

        event_lines = [f"• {e.description}" for e in events]
        return "SON OLAYLAR:\n" + "\n".join(event_lines)

    # ──────────────────────────────────────────────────────────────
    #  2. Sahne Çıktısı Kaydetme
    # ──────────────────────────────────────────────────────────────

    async def record_scene_outcome(
        self,
        scene_transcript: str,
        character_id: int,
        campaign_id: int,
        current_turn: int,
        ollama_client,  # OllamaClient instance
    ) -> dict:
        """
        Sahne bitiminde LLM'e özet çıkartır ve DB'ye yazar.

        1. Düşük temperature'de LLM'e "Bu sahnede ne oldu önemli?" dedirtir
        2. Çıktıyı parse eder
        3. Sonuçları npc_memories / world_events / character_flags'a yazar

        Returns: {"memories_added": int, "events_added": int, "flags_added": int}
        """
        summary_prompt = _build_summary_prompt(scene_transcript)

        try:
            raw = await ollama_client.summarize(
                messages=[
                    {"role": "system", "content": _SUMMARY_SYSTEM_PROMPT},
                    {"role": "user", "content": summary_prompt},
                ],
            )
            outcome = _parse_summary_output(raw)
        except Exception as e:
            # LLM başarısız → sessizce geç, oyun devam eder
            print(f"[MemoryService] Özet LLM çağrısı başarısız: {e}")
            return {"memories_added": 0, "events_added": 0, "flags_added": 0}

        counts = {"memories_added": 0, "events_added": 0, "flags_added": 0}
        campaign_npcs = self.db.query(Npc).filter(Npc.campaign_id == campaign_id).all()
        # İlk satır bilinen NPC listesidir; "sahnede geçti mi" kontrolü onun dışındaki metne bakar
        scene_body = scene_transcript.partition("\n")[2] if scene_transcript.startswith("Bilinen NPC") \
            else scene_transcript

        # NPC Hafızaları
        for mem_data in outcome.get("npc_memories", []):
            if not isinstance(mem_data, dict):
                continue
            npc = _match_npc(campaign_npcs, mem_data.get("npc_key"))
            if npc and not _mentioned(npc, scene_body):
                npc = None   # model sahnede olmayan bir NPC'ye hafıza yazmaya çalıştı
            if npc:
                sentiment_str = mem_data.get("sentiment", "neutral")
                try:
                    sentiment = SentimentEnum(sentiment_str)
                except ValueError:
                    sentiment = SentimentEnum.neutral

                memory = NpcMemory(
                    npc_id=npc.id,
                    character_id=character_id,
                    event_summary=str(mem_data.get("summary", ""))[:500],
                    sentiment=sentiment,
                    importance_score=_importance(mem_data.get("importance", 5)),
                    turn_number=current_turn,
                    timestamp=datetime.utcnow(),
                )
                self.db.add(memory)
                counts["memories_added"] += 1

        # Dünya Olayları
        for event_data in outcome.get("world_events", []):
            if not isinstance(event_data, dict) or not event_data.get("description"):
                continue
            event_type_str = event_data.get("type", "milestone")
            if event_type_str in _SYSTEM_EVENT_TYPES:
                continue
            try:
                event_type = WorldEventType(event_type_str)
            except ValueError:
                event_type = WorldEventType.milestone

            world_event = WorldEvent(
                campaign_id=campaign_id,
                event_type=event_type,
                description=str(event_data.get("description", ""))[:400],
                affected_entities=event_data.get("entities") if isinstance(event_data.get("entities"), dict) else {},
                turn_number=current_turn,
            )
            self.db.add(world_event)
            counts["events_added"] += 1

        # Karakter Bayrakları
        for flag_data in outcome.get("character_flags", []):
            if not isinstance(flag_data, dict):
                continue
            flag_key = re.sub(r"[^a-z0-9_]", "", str(flag_data.get("key", "")).lower().replace(" ", "_"))[:60]
            flag_value = str(flag_data.get("value", "true"))[:100]
            if flag_key:
                # Mevcut flag'i güncelle veya yenisini oluştur
                existing = self.db.query(CharacterFlag).filter(
                    CharacterFlag.character_id == character_id,
                    CharacterFlag.flag_key == flag_key,
                ).first()

                if existing:
                    existing.flag_value = flag_value
                    existing.set_at_turn = current_turn
                else:
                    flag = CharacterFlag(
                        character_id=character_id,
                        flag_key=flag_key,
                        flag_value=flag_value,
                        set_at_turn=current_turn,
                    )
                    self.db.add(flag)
                counts["flags_added"] += 1

        try:
            self.db.commit()
        except Exception as e:
            self.db.rollback()
            print(f"[MemoryService] DB commit hatası: {e}")

        return counts

    # ──────────────────────────────────────────────────────────────
    #  3. Canavar Seçimi (Ortama Göre Ağırlıklı Rastgele)
    # ──────────────────────────────────────────────────────────────

    def select_monster_for_location(
        self,
        environment_tags: list[str],
        max_cr: Optional[float] = None,
        exclude_rare: bool = True,
    ) -> Optional[object]:
        """
        Sahnenin ortam etiketlerine göre ağırlıklı rastgele canavar seçer.

        Mimari: Bu seçim TAMAMEN kod tarafında yapılır.
        LLM asla canavar üretmez — sadece seçilen canavarı anlatır.

        Args:
            environment_tags: ["forest", "cave"] gibi aktif ortam etiketleri
            max_cr: Maksimum Challenge Rating (opsiyonel — zorluğu sınırlar)
            exclude_rare: True ise nadir canavarları dışlar

        Returns: Monster ORM nesnesi veya None
        """
        import random
        from database.models import Monster

        # Ortama uyan canavarları filtrele
        # Not: JSONType içinde filtreleme SQLite'ta LIKE ile yapılır
        query = self.db.query(Monster)

        if exclude_rare:
            query = query.filter(Monster.is_rare == False)

        if max_cr is not None:
            query = query.filter(Monster.challenge_rating <= max_cr)

        all_monsters = query.all()

        if not all_monsters:
            return None

        # Ortam etiket eşleşmesi filtresi (Python tarafında)
        # SQLite JSON contains için güvenilir Python filtresi
        matched = [
            m for m in all_monsters
            if any(tag in (m.environment_tags or []) for tag in environment_tags)
        ]

        if not matched:
            matched = all_monsters  # Eşleşme yoksa tümüne geri dön

        # Ağırlıklı rastgele seçim — rarity_weight kullanılır
        weights = [m.rarity_weight for m in matched]
        selected = random.choices(matched, weights=weights, k=1)[0]

        return selected


# ──────────────────────────────────────────────────────────────
#  Özet LLM Prompt'ları
# ──────────────────────────────────────────────────────────────

_SUMMARY_SYSTEM_PROMPT = """\
Sen bir oyun analiz motorusun. Sana verilen RPG sahne metnini analiz edip,
oyun veritabanına kaydedilmesi gereken önemli olayları çıkarıyorsun.

SADECE JSON formatında yanıt ver. Başka hiçbir metin ekleme.

JSON şeması:
{
  "npc_memories": [
    {
      "npc_key": "string (npc_key değeri)",
      "summary": "string (en fazla 100 karakter, Türkçe)",
      "sentiment": "positive|negative|neutral",
      "importance": 1-10
    }
  ],
  "world_events": [
    {
      "type": "quest_completed|npc_killed|faction_changed|location_visited|item_acquired|combat_won|combat_lost|milestone",
      "description": "string (kısa açıklama, Türkçe)",
      "entities": {}
    }
  ],
  "character_flags": [
    {
      "key": "string (snake_case, örn: saved_elder)",
      "value": "string (örn: true, false, faction_name)"
    }
  ]
}

npc_memories KURALLARI:
- Sadece sahnede adı geçen ve oyuncuyla konuşan/etkileşen NPC'ler için yaz. Oyuncu bir NPC değildir.
- Düşman canavarlar (goblin, kurt, iskelet...) NPC değildir; onlarla savaşı npc_memories'e yazma.
- "summary" NPC'nin oyuncu hakkında hatırladığı şeydir, üçüncü şahısla yaz: "Oyuncu ona ... sordu".
  "Ben/öldürdüm" gibi birinci şahıs kullanma, metinde olmayan isim uydurma.

Önemsiz detayları kaydetme. Sadece hikaye açısından gerçekten önemli olayları seç.
NPC yoksa npc_memories boş liste. Önemli olay yoksa world_events boş liste.
Savaş zaferleri/yenilgileri, aşama ilerlemeleri, ziyaret edilen yerler ve kampanya sonu SİSTEM tarafından
zaten kaydedilir: bunları world_events'e YAZMA.
Sadece metinde açıkça yazanı kaydet; tahmin etme, kimsenin ölmediği bir sahnede ölüm yazma."""

# Sistemin kendisinin kaydettiği olay türleri — özetten gelenler tekrar olur, atlanır
_SYSTEM_EVENT_TYPES = {"combat_won", "combat_lost", "milestone", "location_visited", "quest_completed"}


def _match_npc(npcs: list, ref) -> Optional[Npc]:
    """LLM'in verdiği npc_key'i eşler; anahtar yerine ad yazdıysa ada göre de bulur."""
    if not ref:
        return None
    ref = str(ref).strip().lower()
    if not ref:
        return None
    for n in npcs:
        if n.npc_key.lower() == ref:
            return n
    for n in npcs:
        name = (n.name or "").lower()
        # "Aldric" → "Yaşlı Tüccar Aldric"; "Rowan (taverna sahibi)" → "Rowan"
        if name and (ref in name or name in ref) and len(ref) >= 3:
            return n
    return None


_GENERIC_NAME_WORDS = {"yaşlı", "köy", "kuzey", "orman", "ruhu", "gölge", "lanetli", "druid'in", "izci"}


def _mentioned(npc: Npc, text: str) -> bool:
    """NPC sahnede geçiyor mu: tam adı ya da ayırt edici bir ad kelimesi (Aldric, Tobias...) metinde var mı."""
    low = text.lower()
    name = (npc.name or "").lower()
    if name and name in low:
        return True
    words = [w.strip("()'’") for w in name.split()]
    return any(len(w) >= 4 and w not in _GENERIC_NAME_WORDS and w in low for w in words)


def _importance(v) -> int:
    try:
        return min(10, max(1, int(float(v))))
    except (TypeError, ValueError):
        return 5


def _build_summary_prompt(transcript: str) -> str:
    """Özet çıkarma için kullanıcı prompt'u."""
    # Çok uzunsa ilk satırı (NPC anahtar listesi) ve en yeni kısmı koru
    if len(transcript) > 3000:
        head, _, body = transcript.partition("\n")
        transcript = head + "\n...[öncesi kısaltıldı]\n" + body[-(2900 - len(head)):]
    return f"Aşağıdaki sahne metnini analiz et ve JSON formatında önemli olayları çıkar:\n\n{transcript}"


def _parse_summary_output(raw: str) -> dict:
    """LLM çıktısını parse eder, hatalıysa boş dict döndürür."""
    import re

    # JSON bloğu bul (markdown code block içinde olabilir)
    json_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if json_match:
        raw = json_match.group(1)
    else:
        # Direkt JSON dene
        start = raw.find("{")
        end = raw.rfind("}") + 1
        if start >= 0 and end > start:
            raw = raw[start:end]

    try:
        data = json.loads(raw)
        return {
            "npc_memories":    data.get("npc_memories", []),
            "world_events":    data.get("world_events", []),
            "character_flags": data.get("character_flags", []),
        }
    except (json.JSONDecodeError, ValueError):
        return {"npc_memories": [], "world_events": [], "character_flags": []}
