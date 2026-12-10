"""
D&D SRD 5.1 Canavar Seed Verisi

Kaynak: System Reference Document 5.1 (Creative Commons sürümü), CC BY 4.0 — atıf cümlesi README'de.
Sadece SRD 5.1'deki yaratıklar kullanılır; tasvirler (flavor_prompt_hint) özgündür, SRD metni çevrilmemiştir.
Oyunun sade savaşına göre her yaratık tek saldırı + tek hasar zarına indirgenmiştir (çoklu saldırı → ortalamaya
göre birleşik hasar; büyü/direnç yok sayılır ya da engine/status_effects.py'de durum etkisi olur).
Sonradan eklenenlerin canı/hasarı tek kişilik oyun için SRD'ye göre ~%30 düşüktür; XP değerleri SRD'dir.
"Forest Wraith" ve "Dark Knight" SRD'de yoktur; oyuna özgü tasarımlardır.

Kolonlar:
  monster_key      — benzersiz program kodu
  name             — İngilizce SRD adı
  name_tr          — Türkçe çeviri/karşılık
  challenge_rating — SRD CR değeri
  base_stats       — HP, AC, saldırı bonusu, hasar zarı, XP, hız
  environment_tags — lokasyon filtreleme
  rarity_weight    — 1-100 (düşük CR = yaygın = yüksek ağırlık)
  flavor_prompt_hint — LLM'e görünüm/atmosfer ipucu
  is_rare          — nadir/özel canavar mı
  loot_table       — altın (min/max) ve olası eşyalar

CR → rarity_weight eşleme mantığı:
  CR 0-1/4  → weight 70-95 (çok yaygın)
  CR 1/2    → weight 50-70 (orta)
  CR 1-2    → weight 30-55 (seyrek)
  CR 3-5    → weight 15-30 (nadir)
  CR 6+     → weight 5-15  (çok nadir)
"""

MONSTER_SEED_DATA = [

    # ── ÇOOOK YAYGIN (CR 0 - 1/4) ────────────────────────────────────────
    {
        "monster_key":       "bandit",
        "name":              "Bandit",
        "name_tr":           "Soyguncu",
        "challenge_rating":  0.125,
        "base_stats": {
            "hp": 11, "ac": 12, "atk_bonus": 3,
            "damage_dice": "1d6+1", "xp": 25, "speed": 30,
        },
        "environment_tags":  ["road", "tavern", "ruins", "forest", "city"],
        "rarity_weight":     95,
        "flavor_prompt_hint": (
            "Yırtık pırtık giysiler içinde, açgözlü gözleri yol kenarını tarayan bir soyguncu. "
            "Elinde pas tutmuş kısa kılıcı, sırtında eskimiş deri zırhı var. "
            "Tetikte, sinirli ve desperate biri."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [3, 10], "items": []},
    },
    {
        "monster_key":       "goblin",
        "name":              "Goblin",
        "name_tr":           "Goblin",
        "challenge_rating":  0.25,
        "base_stats": {
            "hp": 7, "ac": 15, "atk_bonus": 4,
            "damage_dice": "1d6+2", "xp": 50, "speed": 30,
        },
        "environment_tags":  ["forest", "cave", "ruins", "dungeon"],
        "rarity_weight":     90,
        "flavor_prompt_hint": (
            "Küçük, yeşil tenli, geniş sarı gözlü bir yaratık. "
            "Dişleri keskin, kulakları sivri, sesi tiz ve sinir bozucu. "
            "Çabuk hareket eder, kalabalıkta cesur ama yalnız ödlek."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [2, 8], "items": []},
    },
    {
        "monster_key":       "skeleton",
        "name":              "Skeleton",
        "name_tr":           "İskelet",
        "challenge_rating":  0.25,
        "base_stats": {
            "hp": 13, "ac": 13, "atk_bonus": 4,
            "damage_dice": "1d6+2", "xp": 50, "speed": 30,
        },
        "environment_tags":  ["graveyard", "dungeon", "ruins", "crypt"],
        "rarity_weight":     85,
        "flavor_prompt_hint": (
            "Büyü ile canlandırılmış sararmış kemikler. "
            "Boş göz çukurlarında donuk ateş yanar. "
            "Her harekette kemik gıcırtısı, hiç acı duymaz, hiç yorulmaz."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 4], "items": []},
    },
    {
        "monster_key":       "zombie",
        "name":              "Zombie",
        "name_tr":           "Zombi",
        "challenge_rating":  0.25,
        "base_stats": {
            "hp": 22, "ac": 8, "atk_bonus": 3,
            "damage_dice": "1d6+1", "xp": 50, "speed": 20,
        },
        "environment_tags":  ["graveyard", "dungeon", "ruins", "swamp"],
        "rarity_weight":     80,
        "flavor_prompt_hint": (
            "Çürümüş tenli, salya akan, yavaş ama amansız bir ölü. "
            "Çene çukurlarından tıkırtı çıkar. "
            "Acıyı hissetmez — onu durdurmak için başını kesmek gerekir."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 3], "items": []},
    },
    {
        "monster_key":       "wolf",
        "name":              "Wolf",
        "name_tr":           "Kurt",
        "challenge_rating":  0.25,
        "base_stats": {
            "hp": 11, "ac": 13, "atk_bonus": 4,
            "damage_dice": "2d4+2", "xp": 50, "speed": 40,
        },
        "environment_tags":  ["forest", "tundra", "hills"],
        "rarity_weight":     75,
        "flavor_prompt_hint": (
            "Gözleri karanlıkta parlayan, sırtındaki kılları diken diken bir kurt. "
            "Önce koku alır, sonra çevre kuşatır, en sonda hücum eder. "
            "Yalnız tehlikelidir, sürüyle ölümcüldür."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 0], "items": []},
    },

    # ── ORTA SIKLIKTA (CR 1/2 - 1) ────────────────────────────────────────
    {
        "monster_key":       "orc",
        "name":              "Orc",
        "name_tr":           "Ork",
        "challenge_rating":  0.5,
        "base_stats": {
            "hp": 15, "ac": 13, "atk_bonus": 5,
            "damage_dice": "1d12+3", "xp": 100, "speed": 30,
        },
        "environment_tags":  ["forest", "hills", "ruins", "cave"],
        "rarity_weight":     65,
        "flavor_prompt_hint": (
            "İri yapılı, yeşilimsi tenli, alt çeneden fırlayan uzun dişleri olan bir savaşçı. "
            "Vahşi gözler, hayvan postundan yapılma zırh, pis bir balta. "
            "Acıya güler, kandan zevk alır."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [5, 15], "items": []},
    },
    {
        "monster_key":       "shadow",
        "name":              "Shadow",
        "name_tr":           "Gölge Varlığı",
        "challenge_rating":  0.5,
        "base_stats": {
            "hp": 16, "ac": 12, "atk_bonus": 4,
            "damage_dice": "2d6+2", "xp": 100, "speed": 40,
        },
        "environment_tags":  ["dungeon", "crypt", "graveyard", "ruins"],
        "rarity_weight":     50,
        "flavor_prompt_hint": (
            "Fiziksel form almış bir gölge — ışıkta eriyip karanlıkta yoğunlaşan. "
            "Soğuk dokunuşu ruhtan güç çalar. "
            "Sessize yüksek varlık; nerede olduğunu değil, nerede olmadığını hissedersin."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 0], "items": []},
    },
    {
        "monster_key":       "giant_spider",
        "name":              "Giant Spider",
        "name_tr":           "Dev Örümcek",
        "challenge_rating":  1.0,
        "base_stats": {
            "hp": 26, "ac": 14, "atk_bonus": 5,
            "damage_dice": "1d8+3", "xp": 200, "speed": 30,
        },
        "environment_tags":  ["forest", "cave", "dungeon", "ruins"],
        "rarity_weight":     55,
        "flavor_prompt_hint": (
            "Kedi büyüklüğünde, sekiz gözlü, pisliklerin içinden fırlayan bir örümcek. "
            "Ağı görünmez ipekten, zehri uyuşturucudur. "
            "Tavandan sarkar, en dar boşluktan geçer."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 5], "items": []},
    },
    {
        "monster_key":       "ghoul",
        "name":              "Ghoul",
        "name_tr":           "Ghul",
        "challenge_rating":  1.0,
        "base_stats": {
            "hp": 22, "ac": 12, "atk_bonus": 4,
            "damage_dice": "2d6+2", "xp": 200, "speed": 30,
        },
        "environment_tags":  ["graveyard", "dungeon", "crypt"],
        "rarity_weight":     45,
        "flavor_prompt_hint": (
            "İnsan kalmış bir ölü yiyen; pençeleri çengel gibi, "
            "tırnakları felç edebilen bir zehir taşır. "
            "Çürük et kokusu, ürpertici kahkahalar ve ani sıçramalar."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [0, 8], "items": []},
    },

    # ── SEYREKten NADİRE (CR 2-5) ─────────────────────────────────────────
    {
        "monster_key":       "wight",
        "name":              "Wight",
        "name_tr":           "Lanetli Savaşçı",
        "challenge_rating":  3.0,
        "base_stats": {
            "hp": 45, "ac": 14, "atk_bonus": 4,
            "damage_dice": "1d8+2", "xp": 700, "speed": 30,
        },
        "environment_tags":  ["dungeon", "crypt", "graveyard", "ruins"],
        "rarity_weight":     25,
        "flavor_prompt_hint": (
            "Yaşamını karanlığa adayarak ölümsüzlük kazanmış eski bir savaşçı. "
            "Gözlerinde donuk mavi ateş, zırhı çürümüş ama sağlam. "
            "Hayat gücünü emerek güçlenir — öldürdüğü kurbanlar hizmetine girer."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [15, 40], "items": []},
    },
    {
        "monster_key":       "troll",
        "name":              "Troll",
        "name_tr":           "Trol",
        "challenge_rating":  5.0,
        "base_stats": {
            "hp": 84, "ac": 15, "atk_bonus": 7,
            "damage_dice": "2d6+4", "xp": 1800, "speed": 30,
        },
        "environment_tags":  ["forest", "cave", "swamp", "hills"],
        "rarity_weight":     18,
        "flavor_prompt_hint": (
            "Üç metreyi aşan, yeşil benekli derisi olan dev bir yaratık. "
            "Kendini saniyeler içinde iyileştirir — ateş veya asit olmadan öldürmek neredeyse imkânsız. "
            "Ahmak ama acımasız; koku alarak izler, çığlık atarak saldırır."
        ),
        "is_rare":   False,
        "loot_table": {"gold": [10, 30], "items": []},
    },

    # ── NADİR / ÖZEL ─────────────────────────────────────────────────────
    {
        "monster_key":       "vampire_spawn",
        "name":              "Vampire Spawn",
        "name_tr":           "Vampir Döl",
        "challenge_rating":  5.0,
        "base_stats": {
            "hp": 82, "ac": 15, "atk_bonus": 6,
            "damage_dice": "2d6+3", "xp": 1800, "speed": 30,
        },
        "environment_tags":  ["crypt", "dungeon", "ruins", "city"],
        "rarity_weight":     12,
        "flavor_prompt_hint": (
            "Solgun, güzel ve ölümcül. Efendisine bağlı bir vampir döl — "
            "henüz tam vampir olmamış ama ondan az tehlikeli değil. "
            "Gözleri kırmızıya döner, pençeleri uzar, gülümsemesi bıçak gibi keser."
        ),
        "is_rare":   True,
        "loot_table": {"gold": [20, 60], "items": []},
    },
    {
        "monster_key":       "forest_wraith",
        "name":              "Forest Wraith",
        "name_tr":           "Orman Ruhu (Lanetli)",
        "challenge_rating":  4.0,
        "base_stats": {
            "hp": 67, "ac": 13, "atk_bonus": 6,
            "damage_dice": "2d6+3", "xp": 1100, "speed": 0,
        },
        "environment_tags":  ["forest"],
        "rarity_weight":     8,
        "flavor_prompt_hint": (
            "Ormanın kendisinden doğmuş, lanetlenmiş bir ruh. "
            "Ağaç gövdeleri arasında süzülür, dallar onu çerçeveler. "
            "Fiziksel form alıp dağılabilen, soğuk dokunuşuyla yaşam gücü çalan eski bir varlık. "
            "İsmini sorma — söylerse sen ölürsün."
        ),
        "is_rare":   True,
        "loot_table": {"gold": [0, 0], "items": []},
    },
    {
        "monster_key":       "dark_knight",
        "name":              "Dark Knight (Custom)",
        "name_tr":           "Karanlık Şövalye",
        "challenge_rating":  4.0,
        "base_stats": {
            "hp": 78, "ac": 18, "atk_bonus": 7,
            "damage_dice": "1d10+4", "xp": 1100, "speed": 30,
        },
        "environment_tags":  ["dungeon", "ruins", "road", "castle"],
        "rarity_weight":     15,
        "flavor_prompt_hint": (
            "Kapkara zırhı içinde devasa bir savaşçı — yüzü görünmez, gözleri kıpkırmızı yanar. "
            "Her adımda zemin titrer, zırhı kanlı geçmişin izleriyle örtülü. "
            "Bir zamanlar kahraman, şimdi karanlığın hizmetçisi."
        ),
        "is_rare":   True,
        "loot_table": {"gold": [25, 60], "items": []},
    },

    # ── SRD 5.1"den uyarlananlar (tek saldırı + tek zar; tek kişilik denge için can/hasar ~%30 düşük)
    {
        "monster_key":       "sahuagin",
        "name":              "Sahuagin",
        "name_tr":           "Köpekbalığı Adam",
        "challenge_rating":  0.5,
        "base_stats": {
            "hp": 15, "ac": 12, "atk_bonus": 3,
            "damage_dice": "1d8+1", "xp": 100, "speed": 30,
        },
        "environment_tags":  ["coast", "docks", "sewer"],
        "rarity_weight":     60,
        "flavor_prompt_hint": "Pulları yosunla kaplı, köpekbalığı dişli bir deniz yaratığı; sudan çıkınca bile ağzı kan kokusu arıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [2, 10], "items": []},
    },
    {
        "monster_key":       "bugbear",
        "name":              "Bugbear",
        "name_tr":           "Kıllı Pusucu",
        "challenge_rating":  1.0,
        "base_stats": {
            "hp": 19, "ac": 16, "atk_bonus": 4,
            "damage_dice": "1d10+2", "xp": 200, "speed": 30,
        },
        "environment_tags":  ["forest", "cave"],
        "rarity_weight":     45,
        "flavor_prompt_hint": "İri, kıllı, şaşırtıcı derecede sessiz bir goblin akrabası; dikenli topuzunu omzunda taşıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [3, 15], "items": []},
    },
    {
        "monster_key":       "specter",
        "name":              "Specter",
        "name_tr":           "Hortlak",
        "challenge_rating":  1.0,
        "base_stats": {
            "hp": 16, "ac": 12, "atk_bonus": 4,
            "damage_dice": "2d4+1", "xp": 200, "speed": 30,
        },
        "environment_tags":  ["crypt", "graveyard", "ruins"],
        "rarity_weight":     45,
        "flavor_prompt_hint": "Soluk, yüzü silinmiş bir ruh; geçtiği yerde nefesler buğulanıyor ve mumlar sönüyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 5], "items": []},
    },
    {
        "monster_key":       "ghast",
        "name":              "Ghast",
        "name_tr":           "Leş Gulyabanisi",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 25, "ac": 13, "atk_bonus": 5,
            "damage_dice": "1d10+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["graveyard", "crypt", "dungeon"],
        "rarity_weight":     35,
        "flavor_prompt_hint": "Gulyabanilerin en iğrenci; leş kokusu öyle ağır ki yaklaştıkça göz yaşartıyor, pençesi kasları uyuşturuyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 10], "items": []},
    },
    {
        "monster_key":       "ogre",
        "name":              "Ogre",
        "name_tr":           "Dev Yamyam",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 40, "ac": 11, "atk_bonus": 6,
            "damage_dice": "2d6+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["forest", "cave", "swamp", "hills"],
        "rarity_weight":     35,
        "flavor_prompt_hint": "Kafası küçük, gövdesi dağ gibi bir dev; elindeki kütük kemiklerle süslenmiş, aklı sadece yemekte.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 20], "items": []},
    },
    {
        "monster_key":       "wererat",
        "name":              "Wererat",
        "name_tr":           "Sıçan Adam",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 23, "ac": 12, "atk_bonus": 4,
            "damage_dice": "1d8+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["sewer", "docks", "city"],
        "rarity_weight":     40,
        "flavor_prompt_hint": "Gündüz sıradan bir liman işçisi, gece pis bıyıklı, kızıl gözlü bir sıçan adam; ısırığı hastalık taşıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 20], "items": []},
    },
    {
        "monster_key":       "bandit_captain",
        "name":              "Bandit Captain",
        "name_tr":           "Haydut Reisi",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 40, "ac": 15, "atk_bonus": 5,
            "damage_dice": "2d6+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["road", "docks", "city", "tavern"],
        "rarity_weight":     35,
        "flavor_prompt_hint": "Yaralı yüzlü, iki kılıçlı bir haydut reisi; adamları onun bir işaretiyle saldırıya geçer.",
        "is_rare":   False,
        "loot_table": {"gold": [15, 40], "items": []},
    },
    {
        "monster_key":       "cult_fanatic",
        "name":              "Cult Fanatic",
        "name_tr":           "Tarikat Fanatiği",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 23, "ac": 13, "atk_bonus": 4,
            "damage_dice": "1d8+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["dungeon", "ruins", "city"],
        "rarity_weight":     35,
        "flavor_prompt_hint": "Gözleri kendinden geçmiş, dudakları durmadan dua mırıldanan bir tarikatçı; hançeri karanlık bir ışıkla parlıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 20], "items": []},
    },
    {
        "monster_key":       "sea_hag",
        "name":              "Sea Hag",
        "name_tr":           "Deniz Cadısı",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 36, "ac": 14, "atk_bonus": 5,
            "damage_dice": "1d10+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["coast", "docks"],
        "rarity_weight":     30,
        "flavor_prompt_hint": "Yosun saçlı, balık derisi pelerinli bir cadı; yüzüne bakanın dizleri titriyor.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 25], "items": []},
    },
    {
        "monster_key":       "merrow",
        "name":              "Merrow",
        "name_tr":           "Deniz Devi",
        "challenge_rating":  2.0,
        "base_stats": {
            "hp": 32, "ac": 13, "atk_bonus": 6,
            "damage_dice": "2d6+2", "xp": 450, "speed": 30,
        },
        "environment_tags":  ["coast"],
        "rarity_weight":     30,
        "flavor_prompt_hint": "Zıpkın taşıyan, yarı balık yarı dev bir deniz yaratığı; dalgaların arasından bir anda yükseliyor.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 20], "items": []},
    },
    {
        "monster_key":       "werewolf",
        "name":              "Werewolf",
        "name_tr":           "Kurt Adam",
        "challenge_rating":  3.0,
        "base_stats": {
            "hp": 40, "ac": 12, "atk_bonus": 4,
            "damage_dice": "2d6+2", "xp": 700, "speed": 30,
        },
        "environment_tags":  ["forest"],
        "rarity_weight":     25,
        "flavor_prompt_hint": "Yırtık giysileri içinde yarı insan yarı kurt bir beden; dolunay olmasa bile gözleri sarı yanıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [5, 25], "items": []},
    },
    {
        "monster_key":       "owlbear",
        "name":              "Owlbear",
        "name_tr":           "Baykuşayı",
        "challenge_rating":  3.0,
        "base_stats": {
            "hp": 41, "ac": 13, "atk_bonus": 7,
            "damage_dice": "2d6+3", "xp": 700, "speed": 30,
        },
        "environment_tags":  ["forest", "cave"],
        "rarity_weight":     25,
        "flavor_prompt_hint": "Ayı gövdeli, baykuş başlı korkunç bir yaratık; çığlığı ormanı susturuyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 5], "items": []},
    },
    {
        "monster_key":       "green_hag",
        "name":              "Green Hag",
        "name_tr":           "Bataklık Cadısı",
        "challenge_rating":  3.0,
        "base_stats": {
            "hp": 50, "ac": 15, "atk_bonus": 6,
            "damage_dice": "2d6+2", "xp": 700, "speed": 30,
        },
        "environment_tags":  ["swamp", "forest"],
        "rarity_weight":     20,
        "flavor_prompt_hint": "Yeşil derili, uzun tırnaklı bir cadı; bataklık sisinin içinden tatlı bir sesle yolcuları çağırıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [10, 30], "items": []},
    },
    {
        "monster_key":       "mummy",
        "name":              "Mummy",
        "name_tr":           "Mumya",
        "challenge_rating":  3.0,
        "base_stats": {
            "hp": 40, "ac": 11, "atk_bonus": 5,
            "damage_dice": "2d6+3", "xp": 700, "speed": 30,
        },
        "environment_tags":  ["crypt", "dungeon", "ruins"],
        "rarity_weight":     20,
        "flavor_prompt_hint": "Kararmış sargılara sarılı, yüzyıllık bir ölü; dokunduğu yer çürüyüp kararıyor.",
        "is_rare":   False,
        "loot_table": {"gold": [10, 30], "items": []},
    },
    {
        "monster_key":       "ghost",
        "name":              "Ghost",
        "name_tr":           "Hayalet",
        "challenge_rating":  4.0,
        "base_stats": {
            "hp": 32, "ac": 11, "atk_bonus": 5,
            "damage_dice": "2d8+2", "xp": 1100, "speed": 30,
        },
        "environment_tags":  ["ruins", "crypt", "docks"],
        "rarity_weight":     18,
        "flavor_prompt_hint": "Yarım kalmış bir hayatın öfkesini taşıyan, duvarlardan geçen saydam bir ruh; dokunuşu yılları emiyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 10], "items": []},
    },
    {
        "monster_key":       "banshee",
        "name":              "Banshee",
        "name_tr":           "Feryatçı Ruh",
        "challenge_rating":  4.0,
        "base_stats": {
            "hp": 40, "ac": 12, "atk_bonus": 4,
            "damage_dice": "2d8+2", "xp": 1100, "speed": 30,
        },
        "environment_tags":  ["forest", "ruins"],
        "rarity_weight":     18,
        "flavor_prompt_hint": "Uzun saçları rüzgârsız havada dalgalanan bir kadın ruhu; feryadı insanın kanını donduruyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 10], "items": []},
    },
    {
        "monster_key":       "wraith",
        "name":              "Wraith",
        "name_tr":           "Gölge Ruh",
        "challenge_rating":  5.0,
        "base_stats": {
            "hp": 47, "ac": 13, "atk_bonus": 6,
            "damage_dice": "2d10+2", "xp": 1800, "speed": 30,
        },
        "environment_tags":  ["crypt", "dungeon", "graveyard"],
        "rarity_weight":     15,
        "flavor_prompt_hint": "Kara bir pelerinin içinde yalnızca iki kızıl göz; yaşam gücünü emerek beslenen kadim bir ruh.",
        "is_rare":   False,
        "loot_table": {"gold": [10, 30], "items": []},
    },
    {
        "monster_key":       "shambling_mound",
        "name":              "Shambling Mound",
        "name_tr":           "Yürüyen Bataklık Yığını",
        "challenge_rating":  5.0,
        "base_stats": {
            "hp": 70, "ac": 15, "atk_bonus": 7,
            "damage_dice": "2d8+3", "xp": 1800, "speed": 30,
        },
        "environment_tags":  ["swamp", "forest"],
        "rarity_weight":     15,
        "flavor_prompt_hint": "Çürük yapraklardan ve çamurdan bir yığın; yavaşça yürüyor ve yakaladığını içine çekiyor.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 15], "items": []},
    },
    {
        "monster_key":       "water_elemental",
        "name":              "Water Elemental",
        "name_tr":           "Su Elementali",
        "challenge_rating":  5.0,
        "base_stats": {
            "hp": 65, "ac": 14, "atk_bonus": 7,
            "damage_dice": "2d8+3", "xp": 1800, "speed": 30,
        },
        "environment_tags":  ["coast"],
        "rarity_weight":     15,
        "flavor_prompt_hint": "Kıyıdaki dalgalardan yükselen, insan biçimli bir su kütlesi; çarptığında kıyıya vuran bir fırtına gibi.",
        "is_rare":   False,
        "loot_table": {"gold": [0, 0], "items": []},
    },
]
