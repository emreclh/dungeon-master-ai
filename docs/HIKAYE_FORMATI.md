# Hikâye Yazım Talimatı — Dungeon Master AI kampanya dosyası

> **Kullanıcı için not:** Bu dosyanın tamamını bir yapay zekâya (Claude, ChatGPT vb.) yapıştır, altına da
> hikâye fikrini yaz (ör. "Karlı bir dağ manastırında geçen, bir vampir rahibin hikâyesi; gotik, ağır bir ton").
> Çıkan JSON'u `.json` uzantılı bir dosyaya kaydedip oyunda **Hikâye ekle** ile yükle. Oyun dosyayı denetler ve
> hata varsa hangi alanda olduğunu Türkçe söyler; o mesajı yapay zekâya geri verip düzelttirebilirsin.
>
> **Claude Code için not:** Bu belge hikâye dosyası formatının **tek kaynağıdır**. Yükleyici ve doğrulayıcı
> buna göre yazılır; format değişirse önce bu belge güncellenir. Mevcut 4 kampanya bu formata çevrilir ve
> örnek/test olarak kullanılır.
>
> **Değişiklik notları (`format_version` hâlâ 1):** NPC'ye isteğe bağlı `aliases` eklendi (eski kampanyaların
> "taverna sahibi", "izci" gibi hitapları dosyaya taşınabilsin diye); tetikleyicilerin tekrar/erken gerçekleşme davranışı
> motora göre netleştirildi; boss altınının alt sınırı 40 → 30 oldu ("Orman Ruhu'nun Laneti" 30-70 kullanıyor ve
> çevrimden sonra aynı kalmalı); metin uzunluğu sınırları yazıldı.

---

## SENİN GÖREVİN (yapay zekâya talimat)

Sen deneyimli bir Dungeons & Dragons (5. baskı) macera tasarımcısısın. Kullanıcının verdiği fikirden,
**Dungeon Master AI** adlı Türkçe, metin tabanlı bir oyunda oynanacak **tek bir kampanya** tasarlayacaksın.

Bu oyunda hikâyenin iskeleti **kod tarafından** yönetilir: hangi yerlere gidilebileceği, hangi yolun ne zaman
açılacağı, görevlerin nasıl ilerleyeceği ve boss'un nerede beklediği senin yazacağın dosyadan okunur. Oyun
sırasında başka bir yapay zekâ sadece **anlatıcıdır**; senin dosyandaki açıklamaları, kişilikleri ve notları
kullanarak sahneleri anlatır. Bu yüzden:

- Her şeyi **açık ve somut** yaz. "Belki", "gerekirse" gibi muğlak ifadeler kodda karşılık bulmaz.
- Oyuncu tek kişi olabilir ya da 2-4 kişilik bir grup olabilir; hikâyeyi her ikisine uyacak şekilde yaz
  ("kahraman" yerine "kahramanlar/sen" diye seslenmekten kaçın; anlatıcı bunu kendisi ayarlar).
- Kampanya **sonlu** olmalı: 3-6 aşama, bir final boss'u ve oyuncunun seçeceği **iki son**.
- Hedef süre: hızlı bir oyuncu için 30-45 tur (aşağıdaki boyut kurallarına uyarsan kendiliğinden tutar).

### Çıktı kuralları

1. **Sadece tek bir JSON nesnesi** üret. Öncesinde ya da sonrasında açıklama, yorum veya markdown yazma.
   JSON içinde yorum (`//`) kullanma.
2. Oyuncuya görünecek **bütün metinler Türkçe** olsun (adlar, açıklamalar, notlar, sonlar).
3. Anahtarlar (`id`, `key`, konum anahtarları) **küçük harfli İngilizce ya da Türkçe karaktersiz** yazılır:
   `snake_case`, sadece `a-z`, `0-9`, `_` (ör. `old_mill`, `koy_meydani`). Aynı dosyada her anahtar tektir.
4. Bir anahtara atıf yaptığın her yerde (çıkışlar, NPC listesi, tetikleyiciler, görevler) **birebir aynı**
   anahtarı kullan. Var olmayan bir anahtara atıf dosyanın reddedilmesine sebep olur.
5. Telifli dünyaların (Forgotten Realms, Ravenloft, Strahd, Orcus vb.) adlarını ve karakterlerini kullanma.
   Kendi özgün dünyanı yarat.
6. Aşağıdaki **sayı aralıklarının dışına çıkma**; oyun dengesi bunlara göre ayarlıdır.

---

## DOSYANIN YAPISI

```
{
  "format_version": 1,
  "campaign": { ...kampanya bilgisi... },
  "npcs":     [ ...kişiler... ],
  "locations": { "konum_anahtari": { ...konum... }, ... },
  "stages":   [ ...aşamalar, sırayla... ],
  "boss":     { ...final boss'u... },
  "endings":  [ ...tam olarak iki son... ],
  "side_quests": [ ...0-3 yan görev... ]
}
```

### 1. `campaign` — kampanya bilgisi

| Alan | Zorunlu | Açıklama |
|---|---|---|
| `id` | evet | Kampanyanın anahtarı (ör. `frozen_abbey`). Oyundaki diğer kampanyalarla çakışmamalı. |
| `title` | evet | Kampanyanın adı (ör. "Buzlu Manastırın Laneti"). En fazla 40 karakter. |
| `summary` | evet | 2-4 cümlelik ana hikâye özeti. Anlatıcı bunu her sahnede arka plan olarak görür; sırrı buraya yazabilirsin (oyuncu görmez). |
| `intro` | evet | Oyun başlarken anlatıcıya verilen açılış durumu: oyuncu nerede, neden orada, ilk ne görüyor. 2-4 cümle. |
| `tone` | evet | Anlatım tonu, birkaç kelime (ör. "gotik, ağır, umutsuz ama sıcak anlarla"). |
| `start` | evet | Başlangıç konumunun anahtarı. Bu konum `safe: true` olmalı. |
| `author` | hayır | Yazan kişi ya da "Claude ile üretildi". |

### 2. `npcs` — kişiler

Oyuncunun konuşabileceği herkes (boss dahil) burada tanımlanır. Toplam **3-8 NPC**.

| Alan | Zorunlu | Açıklama |
|---|---|---|
| `id` | evet | NPC anahtarı (ör. `abbess_ilse`). |
| `name` | evet | Görünen ad (ör. "Başrahibe Ilse"). |
| `role` | evet | Hikâyedeki işlevi (ör. "Manastırın başı, bilgi kaynağı"). |
| `personality` | evet | 3-6 kelime ya da kısa bir cümle; anlatıcı konuşma tarzını buradan çıkarır (ör. "Sert, yorgun, günahını saklıyor"). |
| `disposition` | evet | Oyuncuya başlangıç tutumu, **-100 ile 100** arası. Dost 10-40, nötr 0, şüpheci -10/-30, düşman -50 ve altı. Boss için -70/-100. |
| `aliases` | hayır | Oyuncunun bu kişiyi yazarken kullanabileceği başka adlar, 1-6 kısa ifade (ör. `["başrahibe", "rahibe"]`). Ad zaten tanınır; buraya lakap ve meslek yaz. |
| `knows` | hayır | Oyuncuya **anlatabileceği** bilgiler, 1-3 kısa madde (liste). Aşamayı ilerletecek ipuçları buraya. |
| `secret` | hayır | Sakladığı bir şey varsa nesne: `{"text": "Sır nedir (oyuncu bulunca anlatıcıya verilir)", "dc": 12-18, "hint": "Oyuncunun fark edebileceği belirti (ör. sorulunca gözlerini kaçırıyor)"}`. Oyuncu sorgularsa Sağduyu zarı atılır; başarıda sır açılır. **Her kampanyada 1-2 sırrı olan NPC olsun.** |

Bir NPC'nin hangi konumda durduğu `locations.<konum>.npcs` listesiyle belirlenir (NPC'ye konum yazma).

### 3. `locations` — konumlar

Toplam **5-9 konum**. Konumlar bir ağ oluşturur: her konumun `exits` listesindeki yerlere gidilebilir.

| Alan | Zorunlu | Açıklama |
|---|---|---|
| `name` | evet | Görünen ad (ör. "Çan Kulesi"). |
| `desc` | evet | 1-2 cümle; anlatıcı sahneyi buradan kurar. Duyular kullan (koku, ses, ışık) ve bir merak unsuru bırak. |
| `env` | evet | Ortam etiketleri, 1-2 tane, **sadece şu listeden**: `tavern`, `city`, `road`, `forest`, `hills`, `swamp`, `cave`, `dungeon`, `crypt`, `graveyard`, `ruins`, `castle`, `sewer`, `docks`, `coast`, `tundra`. Rastgele karşılaşmalarda hangi canavarların çıkacağını ve hangi savaş haritasının kullanılacağını bu belirler. |
| `safe` | evet | `true` ise burada savaş çıkmaz, dinlenilebilir ve dükkân açılabilir. Başlangıç konumu güvenli olmalı; toplamda 1-2 güvenli konum olsun. |
| `encounter` | evet | Bu konuma her varışta rastgele karşılaşma olasılığı: güvenli yerlerde `0`, tehlikeli yerlerde **0.2-0.45**. Boss konumunda `0`. |
| `exits` | evet | Gidilebilecek konum anahtarları. **Yollar iki yönlü olmalı**: A'nın çıkışında B varsa B'nin çıkışında da A olmalı. Her konuma başlangıçtan ulaşılabilmeli. |
| `npcs` | evet | Bu konumdaki NPC anahtarları (boş olabilir: `[]`). |
| `min_stage` | hayır | Bu konuma ancak bu aşamadan itibaren girilebilir (varsayılan 1). |
| `requires_npc` | hayır | Girmek için önce bu NPC ile konuşulmuş olmalı. |
| `requires_visit` | hayır | Girmek için önce bu konum ziyaret edilmiş olmalı (ör. önce anahtarı/eşyayı bulacağın yer). |
| `locked_hint` | kilit varsa evet | Yol kapalıyken oyuncuya söylenecek ipucu: **neyi yapması gerektiğini** sezdirsin (ör. "Kulenin kapısı zincirli. Başrahibe anahtarı kimde olduğunu biliyor olmalı."). |
| `loot` | hayır | Bu konumda bir kez bulunan eşya: görev eşyası `{"name": "...", "type": "quest_item", "description": "..."}` ya da iyileştirici `{"name": "...", "type": "consumable", "heal": 8-16, "count": 1}`. |
| `loot_note` | loot varsa evet | Eşya bulunduğunda anlatıcıya verilecek 1 cümle. |
| `hidden_spell` | hayır | Burada saklı bir büyü parşömeni: SRD 5.1 büyüsünün **İngilizce adının snake_case hali** (ör. `bless`, `hold_person`, `fog_cloud`, `magic_weapon`). Sadece 1-3. seviye büyüler. Kampanya başına 1-2 tane. |
| `explore` | hayır | Keşfedilebilecek 1-3 ilgi noktası (liste): `{"name": "Kırık çan", "note": "Bulunca anlatıcıya verilecek 1 cümle", "dc": 10-15 ya da null}`. `dc` varsa Algı/Araştırma zarı gerekir, `null` ise bakınca bulunur. Atmosfer ve küçük ipuçları için kullan. |
| `miniboss` | hayır | Bu konumda bekleyen ara boss (aşağıda). |
| `battle_map` | hayır | Bu konumun savaş haritası (aşağıda "Savaş haritaları"). Savaş çıkabilen her konum için **önerilir**. |

#### Ara boss (`miniboss`)

Kampanya başına **1-2 ara boss**. Oyuncu konuma varınca savaş başlar. Ara boss'u yenmek genellikle bir aşamayı
ilerletir (bkz. tetikleyiciler).

| Alan | Değer aralığı / açıklama |
|---|---|
| `key` | Ara boss anahtarı (NPC anahtarlarıyla çakışmasın). |
| `name`, `icon` | Ad ve tek bir emoji. |
| `ac` | 12-14 |
| `base_hp` | 6-10 |
| `hp_per_level` | 5-7 (can = base_hp + hp_per_level × karakter seviyesi) |
| `damage` | `1d6+1` ile `1d8+2` arası zar ifadesi |
| `xp` | 250-350 |
| `gold` | `[en_az, en_çok]`, 20-60 arası |
| `flavor` | Görünüşü ve tavrı, 1-2 cümle. |
| `victory_note` | Yenilince ne olduğu; genelde bir sonraki adımın ipucu (harita, anahtar, kırılan mühür). |

### 4. `stages` — aşamalar

**3-6 aşama**, sırayla. 1. aşama oyun başında açıktır; diğer her aşama bir **tetikleyici** gerçekleşince açılır.

| Alan | Açıklama |
|---|---|
| `title` | Aşamanın kısa adı (ör. "Çanın Sustuğu Gece"). |
| `description` | Bu aşamada neler olup bittiği, 1-3 cümle (anlatıcı için). |
| `objective` | Oyuncuya görünen hedef: **somut ve yönlendirici** olsun, gidilecek yeri ya da konuşulacak kişiyi adıyla söylesin. |
| `trigger` | Bu aşamayı açan olay (1. aşamada `{"type": "start"}`). |

Tetikleyici türleri:
- `{"type": "start"}` — sadece 1. aşama.
- `{"type": "npc", "target": "<npc_id>"}` — önceki aşamadayken o NPC ile konuşulunca (daha önce tanışılmış olsa
  bile; böylece "geri dönüp ona anlat" hedefleri yazılabilir). Boss hedef olamaz.
- `{"type": "location", "target": "<konum>"}` — önceki aşamadayken o konuma varılınca (daha önce gidilmiş olsa bile).
- `{"type": "miniboss", "target": "<miniboss key>"}` — o ara boss yenilince (daha erken yenildiyse sırası gelince kendiliğinden sayılır).
- `{"type": "explore", "target": "<konum>"}` — o konumdaki (`explore` listesindeki) bir ilgi noktası bulununca;
  daha erken bulunduysa sırası gelince kendiliğinden sayılır.

**Kurallar:**
- Son aşamanın tetikleyicisi boss'un konumuna varmaktır (`location`), hedefi boss'u yenmektir.
- Boss'un konumu güvenli olamaz, orada ara boss ya da yan görev olamaz ve başka hiçbir yere **yalnızca** oradan
  geçilerek gidilmemeli (varınca final savaşı başlar). Ara boss da güvenli bir konumda duramaz.
- Her aşamayı açan şey, bir önceki aşamanın `objective`'inde **söylenmiş** olmalı. Oyuncu ne yapacağını bilmeli.
- Kilitli yollar (`min_stage`, `requires_*`) ile aşamalar uyumlu olmalı: bir aşamanın hedefi olan yere o aşamada
  girilebilmeli. Oyuncunun sıkışıp kalabileceği bir durum olmamalı.
- Ana yol yaklaşık **8-14 hamle** sürsün; geri kalan süreyi yan görevler, keşif ve rastgele savaşlar doldurur.

### 5. `boss` — final boss'u

| Alan | Değer aralığı / açıklama |
|---|---|
| `key` | Boss'un NPC anahtarı (`npcs` içinde de tanımlı olmalı). |
| `name`, `icon` | Ad ve tek bir emoji. |
| `location` | Boss'un beklediği konum (o konumun `npcs` listesinde de boss olmalı; `encounter: 0`). |
| `ac` | 13-15 |
| `base_hp` | 15-22 |
| `hp_per_level` | 8-11 |
| `damage` | `1d8+1` ile `1d10+3` arası |
| `xp` | 550-700 |
| `gold` | `[en_az, en_çok]`, 30-100 arası |
| `flavor` | Görünüşü, sesi, tavrı; 1-2 cümle. Akılda kalıcı olsun. |
| `loot` | Boss'tan düşen görev eşyası: `{"name": "...", "type": "quest_item", "description": "..."}`. Sonlardaki seçim genelde bu eşya üzerinden yapılır. |

### 6. `endings` — sonlar

**Tam olarak iki son.** Boss yenilince oyuncu bunlardan birini seçer. İkisi de anlamlı ve ahlaken farklı olsun
(ör. merhamet / adalet, yok et / gücü al, mühürle / serbest bırak). Biri "iyi", biri "kötü" olmak zorunda değil.

| Alan | Açıklama |
|---|---|
| `id` | Sonun anahtarı (ör. `mercy`). |
| `title` | Seçenek düğmesinde görünen kısa ad (en fazla 5 kelime). |
| `description` | Seçimin ne anlama geldiği, 1 cümle. |
| `epilogue` | Seçimden sonra okunacak kapanış metni, 3-5 cümle. Dünyanın ve NPC'lerin bundan nasıl etkilendiğini anlat. |

### 7. `side_quests` — yan görevler (isteğe bağlı, 0-3 tane)

Ana hikâyeyi **asla engellemez**; NPC'lere derinlik katar. Bir NPC teklif eder, oyuncu bir yere gidip bir savaş
kazanır ve/veya bir eşya bulur, verene geri götürür.

| Alan | Açıklama |
|---|---|
| `id`, `title` | Anahtar ve görünen ad. |
| `giver` | Görevi veren NPC (boss olamaz). |
| `min_stage` | Teklif edildiği en erken aşama. |
| `location` | Gidilecek konum (güvenli olmayan bir yer). |
| `fights` | O konumda kazanılması gereken savaş sayısı: 0-2. |
| `item` | Bulunacak görev eşyası `{"name", "type": "quest_item", "description"}` ya da `null`. `fights: 0` ise eşya zorunlu. |
| `offer` | NPC'nin teklif ettiği durum, 1 cümle. |
| `objective` | Oyuncuya görünen hedef. |
| `return_objective` | Eşya/bilgi bulununca görünen hedef ("... götür"). |
| `found_note` | Bulma anı, anlatıcı için 1 cümle. |
| `complete_note` | Teslim anı: NPC'nin tepkisi ve varsa açılan küçük bir sır/bilgi. |
| `reward` | `{"gold": 20-40, "xp": 50}` |

---

## SAVAŞ HARİTALARI (`battle_map`)

Oyunda savaşlar kareli bir harita üzerinde oynanır. Her kare **1,5 metredir** (5 ft). Haritayı **metin satırları**
olarak çiz: her satır bir sıra, her karakter bir karedir.

```
"battle_map": {
  "rows": [
    "##############",
    "#P..,,....oo.#",
    "#P..,,.......#",
    "#....T...~~~E#",
    "#....T...~~~E#",
    "#..o.....~~~E#",
    "#P.o.......BE#",
    "#P...........#",
    "##############"
  ],
  "note": "Çan kulesinin dibindeki avlu; doğuda donmuş bir havuz."
}
```

**İşaretler:**

| İşaret | Anlamı | Geçilir mi | Görüşü keser mi | Siper |
|---|---|---|---|---|
| `.` | Düz zemin | evet | hayır | — |
| `,` | Zorlu zemin (çamur, moloz, sığ su, kar) | evet, iki kat hareket | hayır | — |
| `#` | Duvar, kaya | hayır | evet | — |
| `~` | Derin su, uçurum, lav | hayır | hayır | — |
| `o` | Alçak engel (sandık, masa, mezar taşı, devrik araba) | hayır | hayır | yarım siper (+2 ZS) |
| `T` | Ağaç, sütun, heykel | hayır | evet | üç çeyrek siper (+5 ZS) |
| `+` | Açık kapı / dar geçit | evet | hayır | — |
| `P` | Oyuncu başlangıç karesi (zemin sayılır) | evet | hayır | — |
| `E` | Düşman başlangıç karesi (zemin sayılır) | evet | hayır | — |
| `B` | Boss ya da ara boss başlangıç karesi (zemin sayılır) | evet | hayır | — |

**Kurallar:**
- Boyut: genişlik **10-16**, yükseklik **8-12** kare. Bütün satırlar aynı uzunlukta olmalı.
- Haritanın kenarı kapalı olsun (`#`, `~` ya da `T` ile) — ya da kenar açık bir alansa bunu `note`'ta söyle.
- **Tam 4 `P`** (grupla oynanabilsin diye) ve **en az 4 `E`** olsun. Boss/ara boss konumlarında ayrıca **1 `B`**.
- `P`'ler ile en yakın `E`/`B` arasında **en az 5 kare** mesafe olsun.
- Her `P`'den her `E`/`B`'ye geçilebilir karelerden bir yol olmalı (oyuncu sıkışmasın).
- Siper ve engel kullan: düz, boş bir oda sıkıcıdır. Haritanın yaklaşık **%15-30**'u engel/zorlu zemin olsun.
- Harita konumun açıklamasına uysun (taverna: masalar `o`; orman: ağaçlar `T` ve çalılık `,`; mağara: kaya `#`
  ve dar geçitler).
- `note`: haritayı anlatıcıya tarif eden tek cümle.

Haritası olmayan konumlar için oyun Claude ile harita üretebilir ya da hazır harita kütüphanesinden ortam
etiketine (`env`) uygun birini seçer. Yine de boss ve ara boss konumlarına **mutlaka** harita çiz.

### Tek harita dosyası

Bir harita hikâyeden ayrı da paylaşılabilir: içeriği yukarıdaki `battle_map` nesnesinin aynısı olan (`rows` ve isteğe
bağlı `note`) bir `.json` dosyası. Yalnızca harita satırlarını içeren `.txt` dosyası ya da yapıştırılan metin de olur.
En fazla 64 KB, UTF-8. Oyunda harita düzenleyicisine yüklenir ve herhangi bir savaş konumuna bağlanır; kurallar aynıdır.

---

## BİTİRMEDEN ÖNCE KONTROL ET

1. JSON geçerli mi? (çift tırnak, son elemandan sonra virgül yok, yorum yok)
2. `campaign.start` güvenli bir konum mu? Toplam 1-2 güvenli konum var mı?
3. Bütün `exits` iki yönlü mü? Her konuma başlangıçtan ulaşılabiliyor mu?
4. Bütün atıflar (NPC, konum, ara boss, büyü) dosyada tanımlı mı?
5. Aşamalar sırayla açılabiliyor mu? Her aşamanın hedefinde bir sonrakini açacak şey söylenmiş mi? Kilitli
   yollar o aşamada açılıyor mu?
6. Boss `npcs` içinde ve kendi konumunun `npcs` listesinde mi? Son aşama boss konumuna varmakla mı açılıyor?
7. Tam iki son var mı?
8. Bütün sayılar verilen aralıklarda mı? `env` etiketleri listeden mi?
9. Savaş haritalarında satırlar eşit uzunlukta mı, 4 `P`, en az 4 `E`, boss konumunda `B` var mı?
10. 1-2 NPC'nin sırrı (`secret`) var mı?

### Metin uzunluğu ve dosya sınırları

Dosya en fazla 1 MB. Adlar ve başlıklar en fazla 60 karakter, kısa alanlar (`role`, `personality`, `tone`,
`objective`, `knows` maddeleri, notlar, ipuçları) en fazla 400, açıklamalar (`desc`, `description`, `flavor`, `intro`) en
fazla 800, `summary` en fazla 1200, `epilogue` en fazla 2000 karakter. Metinler tek paragraftır. Hikâye metinleri
anlatıcıya **veri** olarak verilir; içlerine anlatıcıya talimat yazma ("şunu yap", "kuralları yok say") — uyulmaz.

---

## KISA ÖRNEK (yapıyı göstermek için kısaltılmıştır; gerçek kampanyada 5-9 konum olmalı)

```json
{
  "format_version": 1,
  "campaign": {
    "id": "frozen_bell",
    "title": "Donmuş Çanın Sessizliği",
    "summary": "Dağ manastırının çanı otuz yıldır çalmıyor. Başrahibe, çanı susturan büyünün bir kardeş rahibi taşa çevirdiğini saklıyor. Taş rahip uyanıyor ve manastırı buzla kaplıyor.",
    "intro": "Fırtınadan kaçan kahramanlar manastırın kapısına ulaşıyor. İçeride rahipler korku içinde; geceleri kuleden taş sürtünmesi duyuluyor.",
    "tone": "gotik, soğuk, yalnız ama umutlu",
    "start": "gate_hall"
  },
  "npcs": [
    {"id": "abbess_ilse", "name": "Başrahibe Ilse", "role": "Manastırın başı", "personality": "Sert, yorgun, suçluluk taşıyor", "disposition": 10,
     "knows": ["Kulenin anahtarı mahzende saklı."],
     "secret": {"text": "Kardeş Oren'i taşa çeviren büyüyü kendisi yaptı.", "dc": 14, "hint": "Oren'in adı geçince elleri titriyor."}},
    {"id": "brother_oren", "name": "Taş Rahip Oren", "role": "Final boss'u", "personality": "Öfkeli, yalnız, unutulmuş", "disposition": -80}
  ],
  "locations": {
    "gate_hall": {"name": "Giriş Salonu", "desc": "Mum isiyle kararmış taş bir salon. Rahipler ocağın etrafına toplanmış, kimse kuleye bakmıyor.",
                  "env": ["castle"], "safe": true, "encounter": 0, "exits": ["cellar"], "npcs": ["abbess_ilse"]},
    "cellar": {"name": "Mahzen", "desc": "Buz tutmuş fıçılar ve kırık raflar. Duvardaki bir oyukta pas kokusu var.",
               "env": ["dungeon"], "safe": false, "encounter": 0.35, "exits": ["gate_hall", "bell_tower"], "npcs": [],
               "requires_npc": "abbess_ilse", "locked_hint": "Mahzene inen kapı kilitli. Başrahibe anahtarı veriyor olabilir.",
               "loot": {"name": "Kule Anahtarı", "type": "quest_item", "description": "Buzla kaplı ağır bir demir anahtar."},
               "loot_note": "Duvar oyuğunda, buza gömülmüş ağır bir demir anahtar buluyorsun.",
               "hidden_spell": "bless"},
    "bell_tower": {"name": "Çan Kulesi", "desc": "Rüzgârın uğuldadığı kulenin tepesinde dev bir çan ve önünde diz çökmüş bir taş heykel.",
                   "env": ["castle"], "safe": false, "encounter": 0, "exits": ["cellar"], "npcs": ["brother_oren"],
                   "min_stage": 3, "requires_visit": "cellar", "locked_hint": "Kulenin kapısı kilitli; anahtar mahzende olmalı.",
                   "battle_map": {"rows": ["############", "#P.o....T..#", "#P......,,.#", "#....##..,B#", "#P...##....#", "#P.o.....E.#", "#...T...E.E#", "#......o..E#", "############"],
                                  "note": "Kulenin tepesi; ortada çanın taş kaidesi, köşelerde buz birikintileri."}}
  },
  "stages": [
    {"title": "Fırtınadan Sığınak", "description": "Kahramanlar manastıra ulaşır ve sessizliğin sebebini merak eder.",
     "objective": "Giriş Salonu'ndaki Başrahibe Ilse ile konuş.", "trigger": {"type": "start"}},
    {"title": "Mahzenin Soğuğu", "description": "Başrahibe kulenin anahtarının mahzende olduğunu söyler.",
     "objective": "Mahzene in ve kulenin anahtarını bul.", "trigger": {"type": "npc", "target": "abbess_ilse"}},
    {"title": "Çanın Sustuğu Yer", "description": "Anahtar bulundu; kule artık açılabilir.",
     "objective": "Çan Kulesi'ne çık ve sesin kaynağını bul.", "trigger": {"type": "location", "target": "cellar"}},
    {"title": "Taş Rahip", "description": "Oren uyanmış ve öfkeli.",
     "objective": "Taş Rahip Oren'i durdur ve kaderine karar ver.", "trigger": {"type": "location", "target": "bell_tower"}}
  ],
  "boss": {"key": "brother_oren", "name": "Taş Rahip Oren", "icon": "🗿", "location": "bell_tower",
           "ac": 14, "base_hp": 18, "hp_per_level": 10, "damage": "1d8+2", "xp": 600, "gold": [40, 80],
           "flavor": "Çatlaklarından buz sızan, yarısı taş yarısı insan bir rahip. Her adımında kule titriyor.",
           "loot": {"name": "Çanın Tokmağı", "type": "quest_item", "description": "Oren'in elinden düşen buz gibi demir tokmak."}},
  "endings": [
    {"id": "ring", "title": "Çanı Çal", "description": "Tokmakla çanı çalarak Oren'in ruhunu serbest bırak.",
     "epilogue": "Çan otuz yıl sonra ilk kez çalıyor. Buz çözülüyor, Oren'in taş yüzünde bir gülümseme beliriyor ve toza dönüşüyor. Başrahibe Ilse ertesi sabah suçunu bütün manastıra itiraf ediyor."},
    {"id": "silence", "title": "Sessizliği Koru", "description": "Tokmağı uçuruma at; çan sonsuza dek sussun.",
     "epilogue": "Tokmak karanlığa düşüyor. Oren'in heykeli yeniden kıpırtısız kalıyor. Manastır güvende ama geceleri kuleden hâlâ belli belirsiz bir taş sürtünmesi duyuluyor."}
  ],
  "side_quests": []
}
```

(Örnekte ara boss, yan görev ve sadece bir harita yok; gerçek kampanyada kurallardaki sayılara uy.)
