# Dungeon Master AI — LLM Destekli D&D Oyunu

Türkçe, metin tabanlı bir rol yapma oyunu. Hikâyeyi bir LLM anlatır — bulutta Claude (Anthropic API) ya da yerelde Ollama (`gemma3:12b`); zarlar, savaş, konumlar ve kampanya ilerlemesi kodla yönetilir. İkisi de yoksa oyun şablon DM ile çalışmaya devam eder.

## Çalıştırma

```bat
run_game.bat          :: 1 = Flet masaüstü uygulaması (önerilen)
```

Doğrudan çalıştırmak için:

```bash
pip install -r requirements.txt
python flet_app/main.py                 # arka uç otomatik başlar
set FLET_VIEW=desktop                   # (isteğe bağlı) tarayıcı yerine ayrı pencere
```

LLM için iki yol var (ikisi birden de olabilir; bkz. "LLM modları"):
- **Bulut (Claude):** Claude API anahtarı. Oyunda LLM rozetine tıkla → anahtarı yapıştır → "Bağlantıyı test et ve kaydet".
- **Yerel (Ollama):** `ollama pull gemma3:12b` ve Ollama'nın açık olması.

## LLM modları

Oyun ekranındaki LLM rozetine (ya da açılış ekranındaki LLM rozetlerine) tıklayınca mod seçilir; seçim
bir sonraki turdan itibaren geçerli olur ve sonraki açılışta hatırlanır.

| Mod | Anlatım | Hafıza özeti |
|---|---|---|
| Otomatik (varsayılan) | Claude hazırsa Claude → değilse yerel Gemma → değilse şablon DM | Son anlatımla aynı sağlayıcı |
| Bulut (Claude) | Sadece Claude; hata olursa o tur şablon DM + uyarı | Claude |
| Yerel (Gemma) | Sadece Ollama | Ollama `summary_model` |
| Şablon DM | LLM yok | Yapılmaz |

- Rozet o turda gerçekten kullanılan anlatıcıyı gösterir: ☁ Claude / 🖥 Gemma3 / 📓 Şablon DM.
- Tur ortasında bulut hatası olursa Otomatik mod o turu yerel modele, o da yoksa şablona devreder ve sohbette bildirir.
- **API anahtarı** sırasıyla `ANTHROPIC_API_KEY` ortam değişkeninden ya da `config/secrets.json` dosyasından okunur
  (git'e girmez, loglanmaz, arayüzde maskeli görünür: `sk-ant-…abcd`). Anahtarı
  [Claude Console](https://platform.claude.com)'da oluştur (ödeme yöntemi/kredi ve aylık harcama limiti oradan).
  claude.ai aboneliği API'yi kapsamaz; API kullanımı ayrıca ücretlendirilir.
- **Maliyet:** Claude yanıtlarındaki token kullanımı toplanır; oturum ve aylık yaklaşık $ tutarı LLM diyaloğunda görünür
  (`config/llm_usage.json`). `config/config.json` → `llm.monthly_budget_usd` (0 = sınırsız) aşılırsa Otomatik mod yerele düşer.
- Ayarlar `config/config.json` → `llm`: `cloud_model` (varsayılan `claude-haiku-5-5`), `cloud_max_tokens`,
  `cloud_thinking` (`disabled` = hızlı; düşünmeyi kapatmaya izin vermeyen modellerde `default` yap),
  `narration_length` (bulut anlatımı: `long` 2-3 paragraf, varsayılan / `short` ~120 kelime), `cloud_price_in/out` ($/1M token).
- API uçları: `GET /llm/status`, `POST /llm/mode {mode}`, `POST /llm/key {api_key}` (boş anahtar kayıtlıyı siler).

## Oynanış

- **Karakter:** Irk, sınıf, köken ve kampanya seçilir. Her karakter 2 Şifa İksiri ile başlar.
- **Görev paneli:** Kampanyanın aşaması (1-4) ve bir sonraki hedef; altında kabul ettiğin yan görevler (❗ = teslim et).
- **Yan görevler:** Her kampanyada 2 isteğe bağlı görev. Veren NPC ile konuşunca açılır (sana soğuksa vermez); hedef yere git, gerekiyorsa oradaki savaşı kazan, verene dön. Ödül: altın, XP, eşyalı görevlerde iksir ve ilişki +15.
- **NPC ilişkileri:** Konuşma zarı ilişkiyi değiştirir (başarı +10, başarısızlık -5, kritik ±20). +30'da dost olur: bir kerelik hediye iksir ve o konumdaki dükkânda %20 indirim. -30'da soğur: ipucu vermez. Ana hikâye hiçbir zaman engellenmez.
- **Dükkân ve ekipman:** Güvenli yerlerde "🛒 Dükkân": konuma ve seviyeye göre değişen küçük bir stok (iksirler, sınıfının kullanabildiği temel silah/zırh/kalkan, 2. seviyeden sıra dışı büyülü eşyalar). Satış yarı fiyata. Envanterden "Kuşan", ekipmandan "Çıkar" (savaş dışında). Ayrıntılar aşağıda, "Eşyalar".
- **Durum etkileri:** Zehir (3 tur × 2), kanama (2 tur × 1d4), sersemleme (1 tur saldıramazsın) ve korku (saldırılar dezavantajlı) bazı canavarların isabetinde gelir; önce kurtulma zarı atılır (ZK 12). İksir zehir ve kanamayı, dinlenme hepsini temizler.
- **Konum paneli:** Gidilebilecek yollar (🔒 kilitli olanların üstüne gelince neyin gerektiği yazar), konuşulabilecek kişiler (🤝 dost, ❄ soğuk), dinlenme ve güvenli yerlerde dükkân.
- **Serbest hamle:** Metin kutusuna ne yazarsan yaz; zar atılır, DM anlatır ve 3 öneri sunar. "Orman Yolu'na git" ya da "Aldric ile konuş" gibi ifadeler de yolculuk ve konuşma olarak algılanır.
- **Savaş:** Hedef seçimi, saldırı, sınıf özellikleri ve büyüler (seviyeye göre gruplu; mana ya da kullanım hakkı yetmeyen gri), iksir, parşömen ve kaçma. Pasif özellikler (Sinsi Saldırı, Gelişmiş Kritik, Ekstra Saldırı, savaş tarzları…) otomatik uygulanır.
- **Savaş haritası:** Savaşlar kareli haritada oynanır (kare = 1,5 m; aşağıda "Haritada savaş"). Ayarlar'dan kapatılırsa ya da uygun harita yoksa haritasız, hızlı savaş çalışır.
- **Dinlenme:** Can ve manayı doldurur; tehlikeli bölgelerde pusu riski vardır.
- **Ölüm:** Kampanyanın başlangıcında yarı canla yeniden doğarsın (altının 1/4'ü gider, XP ve eşyalar kalır).
- **Ara boss:** Her kampanyada bir ara boss kendi mekânında bekler; onu yenmek bir sonraki aşamayı açar.
- **Aynı karakterle yeni macera:** Kampanya bitince "Bu karakterle yeni maceraya başla" ile seviye, XP, büyüler, eşyalar ve altın korunarak başka bir kampanyaya geçilir; hikâye, konum, NPC ilişkileri ve yan görevler sıfırlanır. Bitirilen kampanyalar karakter sayfasında listelenir.
- **Final:** Son konumda boss savaşı → iki farklı son arasında seçim → epilog (karakterinin kökeninin sonucu da anlatılır) ve istatistik ekranı.

### Sınıflar ve gelişim (SRD 5.1)

Altı sınıf 1–10. seviye arası SRD 5.1 özellik tablolarıyla ilerler; her sınıfın SRD'deki tek alt sınıfı belirli
seviyede tanıtım ekranıyla açılır. XP eşikleri standart 5e tablosudur.

| Sınıf | Can zarı | Büyü | Öne çıkanlar |
|---|---|---|---|
| Savaşçı (Fighter → Şampiyon) | d10 | — | Savaş tarzı, İkinci Soluk, Aksiyon Patlaması, 19-20 kritik, Ekstra Saldırı, Boyun Eğmez, 6. seviyede ek özellik puanı |
| Hırsız (Rogue → Hırsız) | d8 | — | Sinsi Saldırı, Uzmanlık, Kurnaz Eylem (saklan/kaç), Hızlı Eller, Tekinsiz Kaçınma, Kaçınma |
| Paladin (Yemin: Adanmışlık) | d10 | CHA, yarı | El ile Şifa, İlahi Çarpı (isabet ederse mana harcanır), Kutsal Silah, Koruma ve Cesaret haleleri |
| Rahip (Alan: Yaşam) | d8 | WIS, tam | Güçlü şifa, Ölümsüzü Kov/Yok Et, Hayatı Koru, İlahi Vuruş, İlahi Müdahale; büyüleri dinlenince hazırlar |
| Korucu (Avcı) | d10 | WIS, yarı | Seçilmiş Düşman, Doğal Kâşif (pusu riski yarı), Dev Katili, Arazi Adımı, Ortama Karış |
| Büyücü (Yıkım Okulu) | d6 | INT, tam | Büyü kitabı (oluşturmada 3 hüner + 6 büyü, her seviyede +2), Gizemli Toparlanma, alan büyüleri seni vurmaz |

- **Mana ve büyüler:** Büyü yuvası yerine mana: hüner 0, 1. seviye 2, 2. seviye 3, 3. seviye 5, 4. seviye 6, 5. seviye 7.
  Yükseltilebilir büyüler daha yüksek seviyeden yapılabilir (fazla mana). Tam büyücüler 9. seviyede 5., yarı büyücüler
  3. seviye büyülere ulaşır. Aynı anda tek konsantrasyon büyüsü; hasar alınca Dayanıklılık kurtulması.
- **Seviye seçimleri:** Savaş tarzı, uzmanlık, seçilmiş düşman/arazi, yeni büyüler ve özellik puanı (+2 ya da +1/+1, en
  fazla 20) seviye diyaloğunda seçilir; seçmeden diyalog kapanmaz, bekleyen seçim karakter panelinde uyarı olarak kalır.
- **Keşifte büyü:** "Büyü algıla", "ışık yak", "kilidi aç" gibi ifadeler ya da panelden "Kullan" ile; etkiyi kod uygular
  (gizli parşömeni bulma, sonraki kontrole avantaj…), DM yalnızca anlatır. Her kampanyada gizli büyü parşömenleri var;
  büyücü parşömeni altınla kitabına kopyalar, diğerleri tek kullanımlık okur.
- **Karakter sayfası:** Özellikler, kaynaklar (kalan kullanım), büyü kitabı/hazırlanan büyüler, büyü ZK ve saldırı bonusu.

### Eşyalar (SRD 5.1)

44 eşya: 17 temel silah/zırh/kalkan, 5 iksir ve panzehir, büyülü silah/zırh/takılar ve her kampanyanın final
boss'una özgü birer eşya (SRD mekaniği, özgün ad ve tasvir — ör. *Alacakaranlık Pelerini*, *Dalgakıran Kemeri*).

- **Kurallar:** Silah hasarı = zar + özellik değiştiricisi (+ büyü bonusu); çevik silahlar STR/DEX'in yükseğini,
  menzilliler DEX'i kullanır. Hafif zırh taban + DEX, orta zırh en fazla +2 DEX, ağır zırh sabit; kalkan +2 ZS
  (iki elli silahla kullanılmaz). Ağır zırhın STR şartı ve gizlilik dezavantajı uygulanmaz. Her sınıf yalnızca SRD
  yeterliliklerindeki silah/zırhları kuşanabilir (Büyücü: hançer, asa, hafif arbalet; zırh yerine kaftan).
- **Bağlanma:** Güçlü eşyaların çoğu bağlanma ister; aynı anda en fazla 3 tanesi takılı olabilir (takı yuvası 4).
  Etkiler kodda hesaplanır: ZS ve kurtulma bonusu, "özelliği 19 yapar" eşyaları (can/mana yeniden hesaplanır),
  zehir/sersemleme bağışıklığı, can yenileme, dinlenme başına mana, ek ateş/ışıltı hasarı.
- **Nereden:** Dükkân (sıradan ve sıra dışı; dost NPC %20 indirim), savaş ganimeti (CR'a göre %5-15 şans; nadirlik
  CR ile artar), ara boss (nadir eşya), final boss (kampanya eşyası), yan görev teslimi (%50 ihtimalle sıra dışı eşya).
  Nadir ve çok nadir eşyalar satın alınamaz; yarı değerine (300 / 750 altın) satılabilir.
- **Arayüz:** Eşya adları nadirlik renginde (yeşil sıra dışı, mavi nadir, mor çok nadir); ipucunda istatistikler ve
  "Kuşanırsan: ZS 14 → 15" karşılaştırması; bağlanma sayacı karakter panelinde. Eski kayıtlardaki eşyalar (sabit
  hasarlı silahlar, eski dükkân zırhları) olduğu gibi çalışır.

| Kampanya | Yol | Sonlar |
|---|---|---|
| Shadowveil'in Gölgesi | Taverna → Aldric → Orman Yolu → Eski Mezarlık (ara boss) → Eski Harabeler (Kutsal Kandil) → Mağara → Lanet Odası | Laneti Yok Et / Gücü Ele Geçir |
| Nekromanser'in Gölgesi | Köy Kapısı → Mezarlık (Tobias) → Kemikhane (ara boss) → Yeraltı Kriptosu → Kuzey Kriptosu | Merhamet / Adalet |
| Orman Ruhu'nun Laneti | Orman Girişi → Derin Orman → Terk Edilmiş Değirmen (ara boss) → Kadim Koru (Druid'in Hayaleti) → Orman Kalbi | Özgürleştir / Yok Et |
| Tuzkıyı'nın Sisi | Çapa Meyhanesi → Sisli Rıhtım (Kerem) → Kaçakçı Tünelleri (ara boss) → Liman Ağası'nın Konağı → Terk Edilmiş Fener (Fener Kristali) → Gümüş Martı'nın Enkazı | Kaptana Adaleti Ver / Sisi Mühürle |

### Haritada savaş

- **Turun:** hareket (çoğu tür 6 kare; bölünebilir) + bir eylem (+ varsa bonus eylem). Hazır olunca **Turu bitir**;
  düşmanlar oynar, DM bütün turu anlatır. "Eylemden sonra turu bitir" kutusu bunu kendiliğinden yapar.
- **Fare:** yeşil kareye tıkla = yürü; düşmana tıkla = hedef seç, yeniden tıkla = saldır (gerekirse yürüyerek yaklaşır,
  yetişemezse koşar). Sarı kareye gitmek fırsat saldırısı getirir ve ikinci tık ister. Alan büyüleri ve Sisli Adım kare
  seçtirir; etkilenecek kareler önceden görünür.
- **Klavye** (metin kutusunda değilken): oklar yürü · A saldır · H sonraki hedef · K Koş · G Geri Çekil · S Savun ·
  T turu bitir · Esc nişanı bırak.
- **Kurallar:** siper +2/+5 ZS; dibinde düşman varken ya da uzun menzilde uzak saldırı dezavantajlı; zorlu zemin iki
  kat hareket; Geri Çekil fırsat saldırısını önler (Hırsız'da bonus eylem).
- **Haritalar:** ana menü → Hikâye Ekle → 🗺: her savaş konumunun haritasını gör, karo boyayarak çiz/düzelt ya da
  (Claude API anahtarı varsa) Claude'a çizdir; tahmini maliyet önce gösterilir. Haritası olmayan konumlar
  `stories/maps/` içindeki 43 hazır haritadan ortama uyan birini rastgele alır.
- **Harita paylaşma:** aynı ekranda Çiz/Düzenle → **Dosyadan yükle** (`.json`/`.txt`, en fazla 64 KB) ya da **Metin
  yapıştır** (harita satırları, JSON ya da yapay zekânın yanıtı olduğu gibi). Hatalar yeriyle gösterilir; harita ancak
  **Kaydet** ile konuma bağlanır. **Dışa aktar** `.json` dosyası, **Panoya kopyala** düz metin verir.

### Paketlenmiş sürüm
Arkadaşların için Python gerektirmeyen Windows paketi:

```powershell
py -3.11 -m pip install -r requirements.txt -r paket/requirements.txt
py -3.11 paket/derle.py
```

Çıkan `dist/DungeonMasterAI-<sürüm>-windows.zip` dosyasını gönder; içindeki `OKUBENI.txt` açılışı, kayıtların yerini ve sorun
bildirmeyi anlatır. Kayıtların, ayarların ve API anahtarın pakete girmez. `py -3.11 paket/dene.py` derlenen paketi dener.

### Çok oyunculu
Ana menü → **Çok Oyunculu**: bir kişi oda açar, arkadaşları kendi bilgisayarlarındaki oyunla davet adresini yapıştırıp
katılır (aynı ağ; uzaktan Tailscale). Keşifte herkes hamlesini yazar ve tek anlatım herkese akar; savaşta gerçek inisiyatif
sırası işler. Yolculuk, dinlenme ve hikâyenin sonu için herkesin onayı gerekir. Oyun oda sahibinde kaydedilir ve sonra
sürdürülebilir. Kurulum, kurallar ve sorun giderme: [docs/COK_OYUNCULU.md](docs/COK_OYUNCULU.md).

### İnsan GM modu
Yapay zekâ olmadan oynanan çok oyunculu mod: oyunculardan biri GM olur, anlatımı yazar, düşmanları oynatır, hikâyeye müdahale eder.
Zar, hasar ve envanter kuralları kodda kalır; son söz GM'indir. Sırlar, düşman canı ve görüş dışındaki düşmanlar oyuncuların
bilgisayarına hiç gönderilmez. Ayrıntılar: [docs/COK_OYUNCULU.md](docs/COK_OYUNCULU.md).

### Arayüz ve ayarlar

- **Konum haritası** (sağ panel): gezilen yerler, aradaki yollar ve bilinen komşular ("?"). Kilitli yollar 🔒, ara
  boss 👹 ile işaretli; açık bir komşuya tıklamak oraya yolculuk eder.
- **Kayıtlı Karakterler** (ana menü): tüm karakterler; "Oyna" seçileni aktif yapar, "Sil" onaydan sonra karakteri ve
  kaydını kalıcı olarak siler.
- **Ayarlar** (ana menü ve oyun başlığındaki ⚙): zorluk (Kolay/Normal/Zor → düşman canı ve hasarı ×0.75/×1/×1.25;
  Zor'da ölünce altının yarısı gider), Claude anlatım uzunluğu, yerel model (gemma3:12b ya da hızlı gemma3:4b),
  ses efektleri, anlatıcı modu ve API anahtarı. Ayarlar gitignore'daki `config/llm_settings.json` ve
  `config/game_settings.json`'a yazılır.
- **Ses ve animasyon:** zar, kılıç, seviye atlama, büyülü eşya sesleri kodla üretilir ve Windows'ta `winsound` ile
  çalınır; zar sonucu kısa bir dönme animasyonuyla gelir. Sohbette en fazla 150 balon tutulur.

## Kendi hikâyeni ekle

1. Ana menüde **📖 Hikâye Ekle** → **Format belgesini kopyala**.
2. Belgeyi bir yapay zekâya yapıştır, altına hikâye fikrini yaz; verdiği JSON'u `.json` dosyası olarak kaydet.
3. **Hikâye dosyası seç…** → oyun dosyayı denetler. Hata varsa **Raporu kopyala** ile yapay zekâya geri verip düzelttir.
4. **Oyuna ekle** → hikâye, Yeni Oyun'daki kampanya listesinde "(kullanıcı hikâyesi)" etiketiyle görünür.

Aynı dosyanın yeni sürümünü yeniden ekleyebilir ya da `stories/user/` içinde düzenleyip **Yeniden yükle**'ye basabilirsin.
Silinen hikâyedeki kayıtlı karakterler oynanmaya devam eder. Hikâye dosyası yalnızca veridir; en fazla 1 MB.

## Mimari

| Dosya | Görev |
|---|---|
| `stories/builtin/*.json` | Yerleşik 4 kampanya (format: `docs/HIKAYE_FORMATI.md`); eklediklerin `stories/user/` içinde |
| `engine/story_loader.py` · `engine/story_library.py` | Hikâye dosyasını okuma/doğrulama; ekleme, silme, yeniden yükleme |
| `engine/story.py` | Yüklü hikâyelerin kuralları: yollar, kilitler, aşama tetikleyicileri, boss ve sonlar |
| `engine/turn.py` | Bir hamleyi işler (zar, savaş, yolculuk, ganimet, seviye, ölüm, son) |
| `engine/game_state.py` | Kalıcı oyun durumu (`game_saves` tablosu), karşılaşma dengesi, dinlenme, NPC ilişkileri |
| `engine/shop.py` · `engine/status_effects.py` · `engine/side_quests.py` | Dükkân/ekipman, durum etkileri, yan görev durumu |
| `engine/classes.py` · `engine/spells.py` | Sınıf özellik tabloları (1–10) ve büyü verisi (SRD 5.1, Türkçe tasvir) |
| `engine/items.py` | Eşya verisi ve kuralları: kuşanma, bağlanma, ZS/hasar, iksirler, dükkân stoku, ganimet (SRD 5.1) |
| `engine/checks.py` | Zar kararı: sıradan eylemler zarsız, riskli eylemler zarlı; DM'in istediği zarın doğrulanması |
| `engine/options.py` | Hazır seçenekler: kodun ürettiği, tekrar etmeyen adaylar (LLM yalnızca cümleleştirir) |
| `engine/grid.py` · `engine/grid_combat.py` | Harita geometrisi ve doğrulama; haritada savaş kuralları ve düşman hamleleri |
| `engine/map_text.py` | Harita dosyası/metni ↔ harita: yükleme ve dışa aktarma |
| `engine/battle_maps.py` · `stories/maps/` | Savaş haritası kaynakları, Claude ile üretim, kullanıcı haritaları; hazır harita kütüphanesi |
| `engine/party.py` | Grup (party): oturum, üyeler, savaşta oyuncu tarafı listesi |
| `engine/initiative.py` · `engine/loot.py` · `engine/transfer.py` | Grupta savaş sırası ve ölüm zarları; ganimet zarı; karakter kopyası |
| `engine/gm.py` · `engine/gm_filter.py` | İnsan GM'in yetkileri; oyunculara giden bilginin süzgeci |
| `api/multiplayer.py` | Çok oyunculu oda: davet kodu, jetonlu ikinci kapı, oylama, canlı yayın |
| `engine/narrator.py`, `engine/authority.py` | Anlatıcı arayüzü (LLM/şablon) ve kod kararı / yetkili karar ayrımı |
| `engine/progression.py` · `engine/abilities.py` | Seviye atlama, seçimler, mana; özellik kancaları ve büyü çözümleyicisi |
| `engine/llm.py` | Prompt şablonları, Ollama istemcisi; JSON yanıttan sadece anlatımı akıtan `NarrationExtractor` |
| `engine/llm_cloud.py` | Claude sağlayıcısı (resmî `anthropic` SDK, akış + yapılandırılmış JSON çıktı) |
| `engine/llm_router.py` | Mod seçimi, yedeğe düşme, API anahtarı, maliyet takibi, anlatım uzunluğu ve yerel model |
| `engine/user_settings.py` | Oyuncu ayarları: zorluk ve ses |
| `api/routes.py` | FastAPI + SSE (`/action`, `/game/state`, `/character/revive`, `/shop`, `/character/equip`, `/character/level-choice`, `/character/prepare`, `/character/copy-scroll`, `/character/new-campaign`, `/characters`, `/settings` …) |
| `flet_app/` | Masaüstü arayüzü |

LLM'e her turda kampanya, aşama, hedef, mekân, oradaki kişiler, yollar, NPC hafızası ve son 4 tur verilir. Her 5 turda bir son olaylar özetlenip NPC hafızasına yazılır.

## Test

```bash
python tests/test_campaigns_e2e.py --classes Warrior,Wizard,Cleric
```

Geçici bir veritabanıyla tüm kampanyaları bir bot oyuncuya baştan sona oynatır; gerçek kayıtlarına dokunmaz.
Denge ölçümü için `--classes all --repeat 5` kampanya başına ortalama tur, savaş ve ölüm sayısını yazdırır;
`--classes all --chain` aynı karakteri 4 kampanyada art arda oynatır (ulaşılan seviye, sınıf başına hasar/tur).
Sınıf/büyü kuralları için `python tests/test_classes.py`, arayüz için `python tests/test_flet_classes_headless.py`.
Eşyalar için `python tests/test_items.py` (eski kayıt uyumu dahil; gerçek kaydın yalnızca geçici kopyasını açar).
Harita, kayıt yuvaları, ayarlar, ses ve sohbet sınırı için `python tests/test_ui.py`.
Zar kuralı, DM zar düğmesi, seçenekler, sekmeler ve sınıf ekranları için `python tests/test_playtest_fixes.py`.
Grup (party) temeli — eski kayıt taşıma, grup kimlikleri, 2 karakterli grupla kampanya için `python tests/test_party.py`.
Hikâye dosyaları (doğrulayıcı, bozuk örnekler, ekleme/silme, örnek hikâyeyi botla bitirme) için `python tests/test_stories.py`.
Haritada savaş (geometri, kurallar, düşmanlar, harita kaynakları, düzenleyici) için `python tests/test_grid.py`.
Bot varsayılan olarak haritada savaşır; `test_campaigns_e2e.py --abstract` haritasız savaşı oynatır.
Harita dosyaları (yükleme, yapıştırma, dışa aktarma) için `python tests/test_map_files.py`.
Çok oyunculu oda (motor, sunucu, güvenlik, arayüz) için `python tests/test_multiplayer.py`, insan GM modu için `python tests/test_gm_mode.py`.

## Lisans ve atıf

Canavar istatistiklerinin bir kısmı (`database/seed_data/monsters.py`), sınıf özellikleri ve alt sınıflar
(`engine/classes.py`), büyüler (`engine/spells.py`) ve eşyalar — silah, zırh, büyülü eşya ve iksirler
(`engine/items.py`) — D&D 5e SRD 5.1'den uyarlanmıştır; her girdinin SRD'deki İngilizce adı `srd` alanında tutulur.
Türkçe tasvirler, mana uyarlaması, kampanya eşyalarının adları, kampanyalar, boss ve ara boss'lar oyuna özgüdür.

This work includes material taken from the System Reference Document 5.1 (“SRD 5.1”) by Wizards of the Coast LLC and available at https://dnd.wizards.com/resources/systems-reference-document. The SRD 5.1 is licensed under the Creative Commons Attribution 4.0 International License available at https://creativecommons.org/licenses/by/4.0/legalcode.
