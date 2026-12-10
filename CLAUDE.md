# Dungeon Master AI

Türkçe, LLM destekli, metin tabanlı D&D oyunu. Ana arayüz Flet masaüstü uygulamasıdır (`flet_app/`).


## Ortam
- Windows, Python 3.11, Flet 0.86 API'si.
- LLM (hibrit): bulut Claude (`claude-haiku-5-5`, `anthropic` SDK) + yerel Ollama `gemma3:12b` + şablon DM.
  Mod: `auto` (Claude → Ollama → şablon) / `cloud` / `local` / `template`; oyun içinden değişir, `config/llm_settings.json`'a yazılır.
  Ayarlar `config/config.json` → `llm`. API anahtarı: `ANTHROPIC_API_KEY` ya da `config/secrets.json` (gitignore'da;
  asla commit'leme, loglama, yazdırma). `DND_LLM_DISABLED=1` bulut dahil tüm LLM'leri kapatır (testler);
  `DND_LLM_MODE` modu geçici değiştirir; `DND_USER_CONFIG_DIR` mod/anahtar/maliyet dosyalarının klasörü (testler geçici klasör verir).
- Çalıştırma: `python flet_app/main.py` (arka uç otomatik başlar). Pencere için `set FLET_VIEW=desktop`.
- Paket: `py -3.11 paket/derle.py`, sonra `py -3.11 paket/dene.py`. Giriş `paket/baslat.py` (veri `%LOCALAPPDATA%\DungeonMasterAI`,
  ortam değişkenleri oyun yüklenmeden ayarlanır). Yeni veri dosyası/klasörü `paket/DungeonMasterAI.spec`'e eklenmeli; `config/` topluca
  eklenmez (anahtar orada). Paylaşılan her yeni pakette `engine/version.py` artar; oda iletişimi değişirse `PROTOCOL` de.
- Sadece arka uç: `python -m uvicorn api.routes:app --port 8000`.

## Mimari
- `stories/builtin/*.json` — yerleşik kampanyalar; kullanıcı hikâyeleri `stories/user/` (gitignore; testler `DND_USER_STORIES_DIR` verir)
- `engine/story_loader.py` — hikâye dosyası okuma/doğrulama/çevirme; `engine/story_library.py` — ekleme/silme/eşitleme
- `engine/story.py` — yüklü hikâyeler (`STORIES`), yollar, aşama tetikleyicileri, boss, sonlar (ilerleme kodda; LLM sadece anlatır)
- `engine/turn.py` — grubun turunu işler → `TurnPlan` (`process_party_turn`; tek karakter = 1 kişilik grup)
- `engine/party.py` — grup: `GameSave` = oturum, üyeler `party_members`; savaşta oyuncu listesi ve odak
- `engine/narrator.py` — anlatıcı arayüzü (LLM/şablon/insan GM); `engine/authority.py` — kod kararı / yetkili karar
- `engine/grid.py` — harita geometrisi ve tek doğrulayıcı (saf; Flet de kullanır); `engine/grid_combat.py` — haritada savaş
  kuralları, düşman hamleleri, arayüz görünümü (`combat["grid"]` yoksa soyut savaş); `engine/battle_maps.py` — harita
  kaynakları (kullanıcı → hikâye → `stories/maps/<env>/` → soyut) ve Claude ile üretim;
  `engine/map_text.py` — harita dosyası/yapıştırılan metin ayrıştırma ve dışa aktarma (saf)
- **Çok oyunculu:** `engine/initiative.py` — grupta gerçek sıra, ölüm zarları, düşman turları; `engine/loot.py` — ganimet
  zarı, eşya verme; `engine/transfer.py` — karakter kopyası (gelen veri güvenilmez). `api/multiplayer.py` — oda, ikinci kapı
  (0.0.0.0:8765, jeton + izin listesi `ALLOWED`), WebSocket yayını; tek kişilik API yalnızca 127.0.0.1. Yeni uç nokta odada da
  gerekiyorsa `ALLOWED`'a ekle. Arayüz: `flet_app/services/room_client.py` (RoomClient/RoomLink),
  `components/party_panel.py`, `views/multiplayer_lobby.py`; oyun ekranı ortak (`build_game_view(room=…)`)
- **İnsan GM:** `save.gm` doluysa oyunu insan anlatır. `engine/gm.py` — müdahaleler (`OPS`, `GMWarning`/`force`), GM'in
  durumu; `engine/gm_filter.py` — oyuncuya giden her şeyin **izin listesi** (yeni olay/alan oyuncuya gidecekse buraya ekle;
  sır, düşman canı/ZS, ZK gitmez). Uçlar `/room/gm/*`. Arayüz: `views/gm_view.py`, `components/gm_map.py`. Test: `tests/test_gm_mode.py`
- `engine/game_state.py` — `game_saves` tablosu, karşılaşma dengesi, dinlenme, NPC ilişkileri
- `engine/shop.py`, `engine/status_effects.py`, `engine/side_quests.py` — dükkân/ekipman, durum etkileri, yan görevler
- `engine/items.py` — SRD 5.1 eşya seti: kuşanma, bağlanma (3), ZS/hasar, iksirler, dükkân stoku, ganimet
- `engine/checks.py` — zar kararı (zarsız/riskli/Sağduyu), LLM `dice_check` doğrulaması; `engine/options.py` — hazır seçenekler
- `flet_app/components/dialog_utils.py` — tüm diyalogların ortak yardımcısı (`open_dialog`, kaydırılabilir; yeni diyalog buradan)
- `engine/llm.py` — Ollama istemcisi, prompt şablonları, `NarrationExtractor`
- `engine/user_settings.py` — zorluk/ses ayarları; arayüz: `flet_app/components/map_panel.py`, `saves_dialog.py`, `settings_dialog.py`, `flet_app/services/sound.py`
- `flet_app/components/battle_map.py` (savaş haritası), `grid_canvas.py` (ortak çizim), `maps_dialog.py` (harita listesi/düzenleyici).
  Flet 8 haneli rengi `#AARRGGBB` okur; kontrollerde `key` gibi Flet alan adlarını metot adı yapma
- `engine/llm_router.py` — mod/sağlayıcı seçimi, yedeğe düşme, anahtar, maliyet; `engine/llm_cloud.py` — Claude sağlayıcısı
- `api/routes.py` — FastAPI + SSE (`/action`, `/game/state`, `/character/revive`, `/shop/buy`, `/characters`, `/settings`, `/stories/*`, `/llm/*`; haritada turu bitirmeyen adım: `/combat/step`, haritalar: `/stories/maps/*`)
- `database/` — SQLAlchemy modelleri ve seed verisi

## Kurallar
- Her değişiklikten sonra: `python tests/test_campaigns_e2e.py` (geçici veritabanı kullanır; `--abstract` haritasız savaş).
- `work/` klasörüne dokunma (oyunla ilgisiz Ren'Py dosyaları).
- `saves/` içindeki gerçek kayıtları silme veya sıfırlama.
- Oyuncuya görünen tüm metinler Türkçe.
- HTML arayüzü (`frontend/`) ve CLI (`cli/`) kapsam dışı; arka uç değişiklikleri onları kırmamalı.
- Çok oyunculu mod var (`docs/COK_OYUNCULU.md`; test: `tests/test_multiplayer.py`). Yeni kodda tek karakter varsayımını derinleştirme:
  karakter listesi/grup kabul eden yapılar kur, savaşta oyuncu tarafı bir liste olsun.
- Hikâye dosyası formatının tek kaynağı `docs/HIKAYE_FORMATI.md`; format değişirse önce o belgeyi güncelle.
- Oyun dengesi ve hikâye içeriği kararlarını kullanıcıya sor; teknik kararları kendin ver.
