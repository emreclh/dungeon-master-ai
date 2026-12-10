"""
Büyüler — SRD 5.1 "Spells" bölümünden seçilmiş, mana sistemine uyarlanmış büyüler.

Kaynak: System Reference Document 5.1 (CC BY 4.0; atıf README'de). Sadece SRD 5.1'deki büyüler; kitaplara özgü
büyü yok. Türkçe açıklamalar özgündür (SRD metni çevrilmedi), `srd` alanı kaynağın adını tutar. Seçim kuralı: oyunun
mevcut mekaniklerine sade bağlanabilenler (uçma, ışınlanma, çağırma, şekil değiştirme, büyük alan kontrolü yok).

Mana maliyeti büyü seviyesine göre (MANA_COST). Yüksek seviyeden yapmak = fazladan mana harcayıp güçlendirmek
(`upcast`: seviye başına ek zar/ok/hedef). Etkileri engine/abilities.py uygular; LLM yalnız anlatır.

Alanlar:
  key, name, srd, level (0 = hüner büyüsü), classes, school ("evocation" Çağırma Bilgini/Güçlendirilmiş Çağırma için)
  kind:  attack (büyü saldırısı) | save (kurtulma) | auto (kesin isabet) | heal | buff | debuff | utility | passive
  damage, save (stat), half (kurtulmada yarı hasar), aoe (tüm düşmanlar), targets (en fazla hedef)
  cond:  düşmana bırakılan durum (engine/abilities.CONDITIONS), conc (konsantrasyon), bonus (bonus aksiyon:
         ardından silahla saldırırsın), reaction (turunu harcamaz), combat / ooc (keşifte kullanılabilir),
  ritual (Büyücü/Rahip savaş dışında manasız yapar), self_risk (yakın dövüşte yapana da zarar verebilir),
  words (keşifte serbest metinden algılama), upcast, desc
"""
from __future__ import annotations

MANA_COST = {0: 0, 1: 2, 2: 3, 3: 5, 4: 6, 5: 7}
COPY_COST_PER_LEVEL = 20          # Büyücünün parşömeni kitabına kopyalaması (SRD: 50 altın/sv; oyun ekonomisine ölçekli)


def _s(key, name, srd, level, classes, kind, desc, **kw) -> dict:
    d = {"key": key, "name": name, "srd": srd, "level": level, "classes": tuple(classes), "kind": kind,
         "desc": desc, "combat": True, "ooc": False}
    d.update(kw)
    return d


W, C, P, R = "Wizard", "Cleric", "Paladin", "Ranger"

_SPELL_LIST = [
    # ── Hüner büyüleri (0. seviye)
    _s("fire_bolt", "Ateş Oku", "Fire Bolt", 0, [W], "attack", "Bir alev zerresi fırlatırsın: 1d10 ateş hasarı.",
       damage="1d10", school="evocation"),
    _s("ray_of_frost", "Buz Işını", "Ray of Frost", 0, [W], "attack",
       "Buz mavisi bir ışın: 1d8 soğuk hasarı ve hedef bir tur yavaşlar (saldırılarına −2).",
       damage="1d8", cond="hindered", cond_turns=1, school="evocation"),
    _s("shocking_grasp", "Şok Dokunuşu", "Shocking Grasp", 0, [W], "attack",
       "Elinden yıldırım sıçrar: 1d8 yıldırım hasarı; metal zırhlı (ZS 15+) hedefe karşı avantajlı.",
       damage="1d8", school="evocation", metal_advantage=True),
    _s("acid_splash", "Asit Sıçraması", "Acid Splash", 0, [W], "save",
       "Bir asit kabarcığı patlar: en fazla iki düşman ÇEV kurtulması yapar, başaramayan 1d6 asit hasarı alır.",
       damage="1d6", save="DEX", targets=2),
    _s("chill_touch", "Soğuk Dokunuş", "Chill Touch", 0, [W], "attack",
       "Hayaletimsi bir el: 1d8 nekrotik hasar; ölümsüz hedef bir tur boyunca dezavantajla saldırır.",
       damage="1d8", undead_disadvantage=True),
    _s("light", "Işık", "Light", 0, [W, C], "utility",
       "Bir nesne meşale gibi parlar: karanlık yerlerde bir sonraki keşif kontrolün avantajlı.",
       combat=False, ooc=True, words=("ışık yak", "ışık büyüsü", "ışık saç", "işik", "aydınlat")),
    _s("minor_illusion", "Küçük Yanılsama", "Minor Illusion", 0, [W], "utility",
       "Kısa bir ses ya da görüntü yaratırsın: bir sonraki gizlilik ya da aldatma kontrolün avantajlı.",
       combat=False, ooc=True, words=("yanılsama", "illüzyon", "ses yanılsaması")),
    _s("sacred_flame", "Kutsal Alev", "Sacred Flame", 0, [C], "save",
       "Hedefin üstüne ışıltılı bir alev iner: ÇEV kurtulmasını geçemezse 1d8 ışıltı hasarı.",
       damage="1d8", save="DEX", school="evocation"),
    _s("guidance", "Kılavuz", "Guidance", 0, [C], "utility",
       "Tanrından yol gösterme dilersin: bir sonraki zar kontrolüne +1d4.",
       combat=False, ooc=True, words=("kılavuz", "yol göster", "rehberlik", "kilavuz")),
    _s("resistance", "Direnç", "Resistance", 0, [C], "utility",
       "Koruyucu bir dua: bir sonraki kurtulma zarına +1d4.",
       combat=False, ooc=True, words=("direnç", "koruyucu dua", "direnc")),
    _s("thaumaturgy", "Mucize İşareti", "Thaumaturgy", 0, [C], "utility",
       "Sesin gök gürültüsü gibi yankılanır, alevler titrer: bir sonraki gözdağı/ikna kontrolün avantajlı.",
       combat=False, ooc=True, words=("mucize", "taumaturji", "sesimi yükselt", "gürleyen ses")),

    # ── 1. seviye
    _s("magic_missile", "Büyülü Ok", "Magic Missile", 1, [W], "auto",
       "Üç parlayan ok kesin isabet eder, her biri 1d4+1 kuvvet hasarı. Güçlendirme: seviye başına +1 ok.",
       damage="1d4+1", darts=3, upcast={"darts": 1}, school="evocation"),
    _s("burning_hands", "Yanan Eller", "Burning Hands", 1, [W], "save",
       "Parmaklarından alev yelpazesi: tüm düşmanlar ÇEV kurtulması, 3d6 ateş (başarıda yarı). +1d6/sv.",
       damage="3d6", save="DEX", half=True, aoe=True, upcast={"dice": 1}, school="evocation"),
    _s("shield", "Kalkan", "Shield", 1, [W], "buff",
       "Tepki: görünmez bir güç kalkanı bu tur ZS'ne +5 ekler; turunu harcamazsın, ardından saldırırsın.",
       reaction=True),
    _s("sleep", "Uyku", "Sleep", 1, [W], "debuff",
       "5d8 canlık düşmanı (en düşük candan başlayarak) uyutur; hasar alan uyanır. Ölümsüzleri etkilemez. +2d8/sv.",
       pool="5d8", cond="asleep", upcast={"pool": "2d8"}),
    _s("mage_armor", "Büyülü Zırh", "Mage Armor", 1, [W], "buff",
       "Zırhsız ya da hafif kaftanlıyken ZS'n 13 + ÇEV olur; dinlenene kadar sürer.",
       combat=False, ooc=True, words=("büyülü zırh", "mage armor")),
    _s("hideous_laughter", "Akıl Bulandıran Kahkaha", "Hideous Laughter", 1, [W], "debuff",
       "Hedef BİL kurtulmasını geçemezse kahkahadan yere yığılır, saldıramaz (her tur yeniden dener).",
       save="WIS", cond="incapacitated", conc=True, repeat=True),
    _s("charm_person", "Kişiyi Büyüle", "Charm Person", 1, [W], "utility",
       "Bir insan seni dost sanar: o kişiyle bir sonraki ikna/sosyal kontrolün avantajlı.",
       combat=False, ooc=True, words=("büyüle", "kişiyi büyüle", "charm")),
    _s("fog_cloud", "Sis Bulutu", "Fog Cloud", 1, [W, R], "buff",
       "Kalın bir sis yayılır: bu tur düşmanlar dezavantajla saldırır, kaçış denemen kesin başarılı olur.",
       conc=True),
    _s("detect_magic", "Büyü Algıla", "Detect Magic", 1, [W, C, P, R], "utility",
       "Çevrendeki büyüyü sezersin: bu yerde saklı büyülü bir şey varsa ortaya çıkar. (Ayin: Büyücü/Rahip manasız.)",
       combat=False, ooc=True, ritual=True, words=("büyü algıla", "büyüyü algıla", "büyü sez", "detect magic",
                                                     "buyu algila")),
    _s("protection_from_evil_and_good", "Kötülüğe Karşı Koruma", "Protection from Evil and Good", 1, [W, C, P],
       "buff", "Ölümsüz, iblis, peri ve elementaller sana dezavantajla saldırır ve seni korkutamaz.", conc=True),
    _s("bless", "Kutsama", "Bless", 1, [C, P], "buff",
       "Saldırı zarlarına ve kurtulmalara +1d4.", conc=True),
    _s("cure_wounds", "Yaraları İyileştir", "Cure Wounds", 1, [C, P, R], "heal",
       "Dokunuşla 1d8 + büyü değiştiricisi can. +1d8/sv.", heal="1d8", upcast={"dice": 1}, ooc=True,
       words=("yaraları iyileştir", "yaralarımı iyileştir", "iyileştir", "cure wounds")),
    _s("healing_word", "Şifa Sözü", "Healing Word", 1, [C], "heal",
       "Bonus aksiyon: tek bir sözle 1d4 + büyü değiştiricisi can; aynı tur saldırırsın. +1d4/sv.",
       heal="1d4", bonus=True, upcast={"dice": 1}),
    _s("guiding_bolt", "Yol Gösteren Işık", "Guiding Bolt", 1, [C], "attack",
       "Bir ışık oku: 4d6 ışıltı hasarı; hedefe bir sonraki saldırı avantajlı. +1d6/sv.",
       damage="4d6", cond="guided", upcast={"dice": 1}, school="evocation"),
    _s("inflict_wounds", "Yara Aç", "Inflict Wounds", 1, [C], "attack",
       "Nekrotik dokunuş: 3d10 hasar. +1d10/sv.", damage="3d10", upcast={"dice": 1}),
    _s("shield_of_faith", "İnanç Kalkanı", "Shield of Faith", 1, [C, P], "buff",
       "Bonus aksiyon: parlayan bir alan ZS'ne +2 ekler; aynı tur saldırırsın.", conc=True, bonus=True),
    _s("command", "Emir", "Command", 1, [C, P], "debuff",
       "Tek kelimelik emir (\"Diz çök!\"): hedef BİL kurtulmasını geçemezse bir sonraki turunu kaybeder. "
       "+1 hedef/sv.", save="WIS", cond="commanded", cond_turns=1, targets=1, upcast={"targets": 1}),
    _s("divine_favor", "İlahi Kudret", "Divine Favor", 1, [P], "buff",
       "Bonus aksiyon: silah isabetlerine +1d4 ışıltı hasarı; aynı tur saldırırsın.", conc=True, bonus=True),
    _s("heroism", "Kahramanlık", "Heroism", 1, [P], "buff",
       "Korkuya bağışık olursun ve her tur başında büyü değiştiricin kadar geçici can kazanırsın.", conc=True),
    _s("hunters_mark", "Avcı İşareti", "Hunter's Mark", 1, [R], "buff",
       "Bonus aksiyon: hedefi işaretlersin, ona silah isabetlerin +1d6 hasar; işaretli hedef ölünce işaret "
       "sıradakine geçer. Aynı tur saldırırsın.", conc=True, bonus=True),

    # ── 2. seviye
    _s("scorching_ray", "Kızgın Işın", "Scorching Ray", 2, [W], "attack",
       "Üç ateş ışını, her biri ayrı saldırı: 2d6 ateş. +1 ışın/sv.", damage="2d6", rays=3,
       upcast={"rays": 1}, school="evocation"),
    _s("misty_step", "Sisli Adım", "Misty Step", 2, [W], "buff",
       "Bonus aksiyon: gümüşi sisle gördüğün boş bir noktaya (en fazla 6 kare) ışınlanırsın, fırsat saldırısı almazsın. "
       "Haritasız savaşta: savaştan kesin kaçarsın (final savaşında bu tur düşmanlar dezavantajlı).", bonus=True),
    _s("hold_person", "Kişiyi Durdur", "Hold Person", 2, [W, C], "debuff",
       "Bir insansı BİL kurtulmasını geçemezse felç olur: saldıramaz, ona isabetler kritik olur "
       "(her tur yeniden dener). +1 hedef/sv.", save="WIS", cond="paralyzed", conc=True, repeat=True,
       only_type="humanoid", targets=1, upcast={"targets": 1}),
    _s("shatter", "Parçala", "Shatter", 2, [W], "save",
       "Kulak tırmalayan bir çınlama: tüm düşmanlar DAY kurtulması, 3d8 gök gürültüsü (başarıda yarı). +1d8/sv.",
       damage="3d8", save="CON", half=True, aoe=True, upcast={"dice": 1}, school="evocation", self_risk=True),
    _s("web", "Ağ", "Web", 2, [W], "debuff",
       "Yapışkan ağlar: düşmanlar ÇEV kurtulmasını geçemezse bağlanır (saldırıları dezavantajlı, onlara "
       "saldırılar avantajlı; her tur kurtulmayı dener).", save="DEX", cond="restrained", conc=True, aoe=True,
       repeat=True),
    _s("blindness_deafness", "Körlük", "Blindness/Deafness", 2, [W, C], "debuff",
       "Hedef DAY kurtulmasını geçemezse kör olur: saldırıları dezavantajlı, ona saldırılar avantajlı "
       "(her tur yeniden dener). +1 hedef/sv.", save="CON", cond="blinded", repeat=True, targets=1,
       upcast={"targets": 1}),
    _s("knock", "Kilidi Aç", "Knock", 2, [W], "utility",
       "Kilitler yüksek bir tıkırtıyla açılır: kilit/kapı ile ilgili bir sonraki kontrolün kendiliğinden başarılı.",
       combat=False, ooc=True, words=("kilidi aç", "kilit aç", "knock", "kilidi ac")),
    _s("magic_weapon", "Büyülü Silah", "Magic Weapon", 2, [W, P], "buff",
       "Bonus aksiyon: silahın büyülenir, saldırı ve hasarına +1; aynı tur saldırırsın.", conc=True, bonus=True),
    _s("spiritual_weapon", "Ruhani Silah", "Spiritual Weapon", 2, [C], "buff",
       "Bonus aksiyon: havada süzülen bir silah çağırırsın; savaş boyunca her tur 1d8 + büyü değiştiricisi "
       "kuvvet hasarıyla ayrıca saldırır. Aynı tur sen de saldırırsın. +1d8 / 2 sv.", bonus=True,
       damage="1d8", upcast={"dice_per_2": 1}),
    _s("lesser_restoration", "Küçük Onarım", "Lesser Restoration", 2, [C, P, R], "heal",
       "Zehir, kanama, sersemleme ya da korkudan birini anında giderirsin.", cure=1, ooc=True,
       words=("küçük onarım", "zehri temizle", "arındır", "lesser restoration")),
    _s("aid", "Yardım", "Aid", 2, [C, P], "buff",
       "Can üst sınırın ve canın 5 artar (dinlenene kadar). +5/sv.", ooc=True, upcast={"hp": 5},
       words=("yardım büyüsü", "aid")),
    _s("zone_of_truth", "Doğruluk Alanı", "Zone of Truth", 2, [C, P], "utility",
       "Bu alanda yalan söylenemez: bir sonraki sorgu/ikna kontrolün avantajlı.",
       combat=False, ooc=True, words=("doğruluk alanı", "yalan söyleyemez", "zone of truth")),
    _s("barkskin", "Ağaç Kabuğu", "Barkskin", 2, [R], "buff",
       "Derin ağaç kabuğu gibi sertleşir: ZS'n en az 16 olur.", conc=True),
    _s("spike_growth", "Dikenli Büyüme", "Spike Growth", 2, [R], "debuff",
       "Toprak dikenlerle kaplanır: düşmanlar yavaşlar ve her tur 2d4 delici hasar alır.", conc=True, aoe=True,
       cond="hindered", tick="2d4"),
    _s("pass_without_trace", "İz Bırakmadan", "Pass without Trace", 2, [R], "utility",
       "Gölgeler seni sarar: bir sonraki gizlilik kontrolüne +10, sonraki 3 yolculukta pusu ihtimali yarıya iner.",
       combat=False, ooc=True, words=("iz bırakmadan", "izimi gizle", "pass without trace")),

    # ── 3. seviye
    _s("fireball", "Ateş Topu", "Fireball", 3, [W], "save",
       "Patlayan bir alev küresi: tüm düşmanlar ÇEV kurtulması, 8d6 ateş (başarıda yarı). +1d6/sv.",
       damage="8d6", save="DEX", half=True, aoe=True, upcast={"dice": 1}, school="evocation", self_risk=True),
    _s("haste", "Hız", "Haste", 3, [W], "buff",
       "Zaman senin için yavaşlar: ZS +2 ve her tur bir ek silah saldırısı.", conc=True),
    _s("slow", "Yavaşlat", "Slow", 3, [W], "debuff",
       "En fazla altı düşman BİL kurtulmasını geçemezse ağırlaşır: ZS −2, her tur yarı ihtimalle hareket "
       "edemez (her tur yeniden dener).", save="WIS", cond="slowed", conc=True, aoe=True, repeat=True),
    _s("hypnotic_pattern", "Büyüleyici Desen", "Hypnotic Pattern", 3, [W], "debuff",
       "Renkli bir desen: düşmanlar BİL kurtulmasını geçemezse dalıp gider (hasar alana kadar saldıramaz).",
       save="WIS", cond="entranced", conc=True, aoe=True),
    _s("vampiric_touch", "Vampir Dokunuşu", "Vampiric Touch", 3, [W], "attack",
       "Gölge dokunuşu: 3d6 nekrotik hasar, verdiğin hasarın yarısı kadar iyileşirsin. +1d6/sv.",
       damage="3d6", drain=True, upcast={"dice": 1}),
    _s("spirit_guardians", "Ruh Muhafızları", "Spirit Guardians", 3, [C], "buff",
       "Koruyucu ruhlar etrafında döner: her tur tüm düşmanlar BİL kurtulması, 3d8 ışıltı (başarıda yarı). "
       "+1d8/sv.", conc=True, damage="3d8", save="WIS", upcast={"dice": 1}),
    _s("revivify", "Canlandırma", "Revivify", 3, [C, P], "passive",
       "Hazırken canın 0'a düşerse 5 mana ve 100 altınlık elmas tozu harcanır, tanrın seni 1 canla geri "
       "gönderir (savaş başına bir kez).", combat=False),
    _s("beacon_of_hope", "Umut Işığı", "Beacon of Hope", 3, [C, P], "buff",
       "Umut seni doldurur: şifa büyüleri en yüksek değerden iyileştirir, kurtulmaların avantajlı.", conc=True),
    _s("plant_growth", "Bitki Büyümesi", "Plant Growth", 3, [R], "debuff",
       "Sarmaşıklar ve çalılar düşmanları sarar: savaş boyunca hepsi yavaşlar (saldırılarına −2).",
       aoe=True, cond="hindered", cond_turns=99, no_save=True),
    _s("daylight", "Gün Işığı", "Daylight", 3, [C, P, R], "buff",
       "Gün ışığı parlar: ölümsüzler savaş boyunca dezavantajla saldırır.", ooc=True,
       words=("gün ışığı", "gun isigi", "daylight")),

    # ── 4. seviye
    _s("greater_invisibility", "Gelişmiş Görünmezlik", "Greater Invisibility", 4, [W], "buff",
       "Görünmez olursun: saldırıların avantajlı, düşmanlar sana dezavantajla saldırır.", conc=True),
    _s("stoneskin", "Taş Deri", "Stoneskin", 4, [W], "buff",
       "Derin taş gibi sertleşir: aldığın silah hasarı yarıya iner.", conc=True),
    _s("blight", "Kurutma", "Blight", 4, [W], "save",
       "Hedefin özsuyunu kurutursun: DAY kurtulması, 8d8 nekrotik (başarıda yarı). Ölümsüzleri etkilemez. +1d8/sv.",
       damage="8d8", save="CON", half=True, upcast={"dice": 1}, not_undead=True),
    _s("banishment", "Sürgün", "Banishment", 4, [W, C], "debuff",
       "Hedef KAR kurtulmasını geçemezse başka bir düzleme sürülür (konsantrasyon sürdükçe savaşa dönemez; "
       "diğer düşmanlar düşünce o da kaybolmuş sayılır).", save="CHA", cond="banished", conc=True, targets=1),
    _s("death_ward", "Ölüm Kalkanı", "Death Ward", 4, [C], "buff",
       "Dinlenene kadar: canın ilk kez 0'a düştüğünde 1 canla ayakta kalırsın.", ooc=True,
       words=("ölüm kalkanı", "death ward")),
    _s("guardian_of_faith", "İnanç Muhafızı", "Guardian of Faith", 4, [C], "buff",
       "Işıltılı bir muhafız belirir: her tur düşmanlara 10 ışıltı hasarı (ÇEV kurtulmasında yarı), toplam 60 "
       "hasar verince kaybolur."),

    # ── 5. seviye
    _s("cone_of_cold", "Soğuk Konisi", "Cone of Cold", 5, [W], "save",
       "Dondurucu rüzgâr: tüm düşmanlar DAY kurtulması, 8d8 soğuk (başarıda yarı). +1d8/sv.",
       damage="8d8", save="CON", half=True, aoe=True, upcast={"dice": 1}, school="evocation"),
    _s("hold_monster", "Canavarı Durdur", "Hold Monster", 5, [W], "debuff",
       "Ölümsüz olmayan bir yaratık BİL kurtulmasını geçemezse felç olur (her tur yeniden dener).",
       save="WIS", cond="paralyzed", conc=True, repeat=True, targets=1, not_undead=True),
    _s("flame_strike", "Alev Sütunu", "Flame Strike", 5, [C], "save",
       "Gökten ilahi ateş iner: tüm düşmanlar ÇEV kurtulması, 8d6 ateş ve ışıltı (başarıda yarı). +1d6/sv.",
       damage="8d6", save="DEX", half=True, aoe=True, upcast={"dice": 1}, school="evocation"),
    _s("mass_cure_wounds", "Toplu Yara İyileştirme", "Mass Cure Wounds", 5, [C], "heal",
       "Şifa dalgası: 3d8 + büyü değiştiricisi can.", heal="3d8", ooc=True,
       words=("toplu yara", "mass cure")),
    _s("greater_restoration", "Büyük Onarım", "Greater Restoration", 5, [C], "heal",
       "Tüm durum etkilerini giderir ve 2d8 can verir.", heal="2d8", cure=99, ooc=True,
       words=("büyük onarım", "greater restoration")),
]

SPELLS: dict[str, dict] = {s["key"]: s for s in _SPELL_LIST}

# Kareli haritada menzil ve alan (SRD 5.1 değerleri, 1 kare = 5 ft). Burada olmayan büyüler kendine yapılır.
# range 1 = dokunuş, 0 = kendinden çıkar · area: engine/grid.area_cells
_RANGE = {"fire_bolt": 24, "ray_of_frost": 12, "shocking_grasp": 1, "acid_splash": 12, "chill_touch": 24,
          "sacred_flame": 12, "magic_missile": 24, "hideous_laughter": 6, "guiding_bolt": 24, "inflict_wounds": 1,
          "command": 12, "hunters_mark": 18, "scorching_ray": 24, "hold_person": 12, "blindness_deafness": 6,
          "vampiric_touch": 1, "blight": 6, "banishment": 12, "hold_monster": 18}
_AREA = {"burning_hands": (0, "cone", 3), "sleep": (18, "sphere", 4), "shatter": (12, "sphere", 2),
         "web": (12, "cube", 4), "spike_growth": (30, "sphere", 4), "fireball": (30, "sphere", 4),
         "slow": (24, "cube", 8), "hypnotic_pattern": (24, "cube", 6), "plant_growth": (30, "sphere", 20),
         "cone_of_cold": (0, "cone", 12), "flame_strike": (12, "sphere", 2)}
for _k, _r in _RANGE.items():
    SPELLS[_k]["range"] = _r
for _k, (_r, _shape, _size) in _AREA.items():
    SPELLS[_k].update(range=_r, area={"shape": _shape, "size": _size})
TELEPORT = {"misty_step": 6}

# Alan/yemin büyüleri: sınıf seviyesi → her zaman hazır (hazırlık sayısına girmez)
DOMAIN_SPELLS = {"Cleric": {1: ("bless", "cure_wounds"), 3: ("lesser_restoration", "spiritual_weapon"),
                            5: ("beacon_of_hope", "revivify"), 7: ("death_ward", "guardian_of_faith"),
                            9: ("mass_cure_wounds",)},
                 "Paladin": {3: ("protection_from_evil_and_good",), 5: ("lesser_restoration", "zone_of_truth"),
                             9: ("beacon_of_hope",)}}

DEFAULT_WIZARD_CANTRIPS = ("fire_bolt", "ray_of_frost", "light", "shocking_grasp", "minor_illusion")
DEFAULT_WIZARD_BOOK = ("magic_missile", "burning_hands", "shield", "sleep", "mage_armor", "detect_magic")
DEFAULT_CLERIC_CANTRIPS = ("sacred_flame", "guidance", "thaumaturgy", "resistance", "light")
# Seviye atlayınca öneri sırası (henüz kitapta/listede olmayan ilk uygun büyüler)
WIZARD_PICK_ORDER = ("magic_missile", "shield", "sleep", "burning_hands", "mage_armor", "detect_magic",
                     "scorching_ray", "misty_step", "hold_person", "web", "shatter", "fireball", "haste",
                     "hypnotic_pattern", "slow", "greater_invisibility", "blight", "stoneskin", "cone_of_cold",
                     "hold_monster", "fog_cloud", "hideous_laughter", "blindness_deafness", "vampiric_touch",
                     "banishment", "protection_from_evil_and_good", "magic_weapon", "charm_person", "knock")
CLERIC_PREP_ORDER = ("guiding_bolt", "healing_word", "shield_of_faith", "spiritual_weapon", "aid",
                     "spirit_guardians", "hold_person", "command", "flame_strike", "banishment",
                     "greater_restoration", "detect_magic", "inflict_wounds", "protection_from_evil_and_good",
                     "blindness_deafness", "daylight", "zone_of_truth")
PALADIN_PREP_ORDER = ("bless", "cure_wounds", "divine_favor", "shield_of_faith", "aid", "magic_weapon",
                      "heroism", "command", "revivify", "daylight", "detect_magic")
RANGER_PICK_ORDER = ("hunters_mark", "cure_wounds", "spike_growth", "barkskin", "plant_growth",
                     "lesser_restoration", "fog_cloud", "pass_without_trace", "daylight", "detect_magic")

# Büyü yapan düşmanlar yenilince düşen parşömenler (SRD stat bloklarındaki büyülerinden)
ENEMY_SPELL_DROPS = {"cult_fanatic": ("command", "shield_of_faith", "hold_person", "spiritual_weapon",
                                      "inflict_wounds"),
                     "bone_priestess": ("blindness_deafness", "inflict_wounds"),
                     "green_hag": ("minor_illusion", "fog_cloud"), "sea_hag": ("fog_cloud",)}
ENEMY_SCROLL_CHANCE = 0.5


def get(key: str):
    return SPELLS.get(key)


def cost(spell: dict, cast_level: int = 0) -> int:
    return MANA_COST.get(max(spell["level"], cast_level or spell["level"]), 7)


def class_list(char_class: str, max_level: int = 9, include_cantrips: bool = True) -> list[dict]:
    return [s for s in _SPELL_LIST if char_class in s["classes"] and s["level"] <= max_level
            and (include_cantrips or s["level"] > 0)]


def domain_spells(char_class: str, level: int) -> list[str]:
    return [k for lv, keys in DOMAIN_SPELLS.get(char_class, {}).items() if lv <= level for k in keys]


def scroll_item(key: str) -> dict:
    s = SPELLS[key]
    lv = "hüner" if s["level"] == 0 else f"{s['level']}. sv"
    return {"name": f"Parşömen: {s['name']}", "type": "scroll", "spell": key, "count": 1,
            "description": f"{s['name']} ({lv}) büyüsünü taşıyan parşömen. {s['desc']}"}
