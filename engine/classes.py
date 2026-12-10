"""
Sınıflar — SRD 5.1 tabanlı sınıf verisi, 1–10. seviye.

Kaynak: System Reference Document 5.1 (CC BY 4.0; atıf README'de). Sadece SRD 5.1'deki sınıflar ve her sınıfın
SRD'deki tek alt sınıfı kullanılır (Champion, Thief, Oath of Devotion, Life Domain, Hunter, School of Evocation).
Türkçe açıklamalar özgündür, SRD metni çevrilmemiştir; `srd` alanı kaynağın adını tutar. Tek kişilik, sade savaşa
uymayan kurallar kısa bir "uyarlama" ile bağlanır (açıklamada yazar). Kodda karşılığı olmayan özellik listelenmez.

İç anahtarlar (Warrior, Rogue, …) eski kayıtlarla uyum için değişmez; ekranda Türkçe adlar kullanılır.

Özellik sözlüğü:  {id, name, srd, level, kind: passive|active|choice, desc, [resource], [subclass]}
Etkiler engine/abilities.py'deki kancalarda (saldırı öncesi/sonrası, hasar alınca, tur sonu) uygulanır.
"""
from __future__ import annotations

import math

STATS = ("STR", "DEX", "CON", "INT", "WIS", "CHA")
STAT_TR = {"STR": "Güç", "DEX": "Çeviklik", "CON": "Dayanıklılık", "INT": "Zekâ", "WIS": "Bilgelik", "CHA": "Karizma"}

PROFICIENCY_BONUS = {lvl: 2 + (lvl - 1) // 4 for lvl in range(1, 21)}

# Mana: büyü yuvası yerine SRD dışı "büyü puanı" mantığı (yuva maliyetleri 2/3/5/6/7 ile tutarlı tablo).
# Tam büyücü: tablo[seviye] + büyü özelliği değiştiricisi. Yarı büyücü (Paladin, Ranger): tablo[⌈sv/2⌉] (2. sv'den).
MANA_TABLE = {1: 4, 2: 6, 3: 14, 4: 17, 5: 27, 6: 32, 7: 38, 8: 44, 9: 57, 10: 64,
              11: 73, 12: 73, 13: 83, 14: 83, 15: 94, 16: 94, 17: 107, 18: 114, 19: 123, 20: 133}

# ── Beceriler: zar kontrolü kategorileri (engine/mock_dm.categorize_action) ile eşleşir
SKILL_TR = {
    "Athletics": "Atletizm", "Acrobatics": "Akrobasi", "Stealth": "Gizlilik", "Lockpicking": "Kilit Açma",
    "Deception": "Aldatma", "Persuasion": "İkna", "Intimidation": "Gözdağı", "Perception": "Algı",
    "Investigation": "Araştırma", "Survival": "Hayatta Kalma", "Nature": "Doğa", "History": "Tarih",
    "Medicine": "Tıp", "Arcana": "Büyü Bilgisi", "Religion": "Din",
}
CATEGORY_SKILLS = {
    "social": ("Persuasion", "Deception", "Intimidation"),
    "explore": ("Perception", "Investigation", "Survival", "Nature", "History", "Medicine"),
    "stealth": ("Stealth", "Lockpicking"),
    "magic": ("Arcana", "Religion"),
    "move": ("Athletics", "Acrobatics"),
}
CATEGORY_STAT = {"social": "CHA", "explore": "WIS", "stealth": "DEX", "magic": "INT", "move": "DEX",
                 "combat": "STR", "rest": "CON", "default": "DEX"}

# ── Yaratık türleri (Seçilmiş Düşman, Ölümsüzü Kov, Kötülüğe Karşı Koruma…)
CREATURE_TYPE_TR = {"undead": "Ölümsüzler", "humanoid": "İnsansılar", "beast": "Hayvanlar",
                    "monstrosity": "Canavarlar", "fey": "Periler ve cadılar", "giant": "Devler",
                    "plant": "Bitkiler", "elemental": "Elementaller", "fiend": "İblisler"}
MONSTER_TYPES = {
    "skeleton": "undead", "zombie": "undead", "ghoul": "undead", "wight": "undead", "shadow": "undead",
    "vampire_spawn": "undead", "specter": "undead", "ghast": "undead", "mummy": "undead", "ghost": "undead",
    "banshee": "undead", "wraith": "undead",
    "bandit": "humanoid", "goblin": "humanoid", "orc": "humanoid", "bugbear": "humanoid", "sahuagin": "humanoid",
    "bandit_captain": "humanoid", "cult_fanatic": "humanoid", "wererat": "humanoid", "werewolf": "humanoid",
    "dark_knight": "humanoid", "ork": "humanoid",
    "wolf": "beast", "giant_spider": "beast", "spider": "beast",
    "troll": "giant", "ogre": "giant",
    "owlbear": "monstrosity", "merrow": "monstrosity",
    "sea_hag": "fey", "green_hag": "fey", "forest_wraith": "fey",
    "shambling_mound": "plant", "water_elemental": "elemental",
    # Ara boss / boss'lar (oyuna özgü)
    "grave_warden": "undead", "bone_priestess": "humanoid", "rootbound_miller": "plant",
    "smuggler_boss": "humanoid", "drowned_captain": "undead", "shadow_herald": "fiend",
    "undead_commander": "undead", "forest_wraith_boss": "fey",
}
EVIL_TYPES = {"undead", "fiend", "fey", "elemental"}      # Kötülüğe Karşı Koruma


def creature_type(enemy_or_key) -> str:
    key = enemy_or_key.get("type", "") if isinstance(enemy_or_key, dict) else str(enemy_or_key)
    return MONSTER_TYPES.get(key, "humanoid")


# ── Arazi (Doğal Kâşif): konum ortam etiketleri
TERRAINS = {
    "forest": ("Orman ve bataklık", {"forest", "swamp"}),
    "underdark": ("Yeraltı (mağara, kripta, zindan, lağım)", {"cave", "crypt", "dungeon", "sewer"}),
    "coast": ("Kıyı ve liman", {"coast", "docks"}),
    "grassland": ("Açık arazi (yol, harabe, mezarlık)", {"road", "ruins", "graveyard"}),
}

FIGHTING_STYLES = {
    "archery": {"name": "Okçuluk", "srd": "Archery", "desc": "Menzilli silahla saldırı zarlarına +2."},
    "defense": {"name": "Savunma", "srd": "Defense", "desc": "Zırh giyerken ZS +1."},
    "dueling": {"name": "Düello", "srd": "Dueling", "desc": "Yakın dövüş silahıyla isabette +2 hasar."},
    "great_weapon": {"name": "Ağır Silah Ustalığı", "srd": "Great Weapon Fighting",
                     "desc": "Yakın dövüş hasar zarında 1 ya da 2 gelirse zar bir kez yeniden atılır."},
}
DEFENSIVE_TACTICS = {
    "escape_the_horde": {"name": "Kalabalıktan Kaçış", "srd": "Escape the Horde",
                         "desc": "Savaştan kaçma denemelerin avantajlı."},
    "multiattack_defense": {"name": "Çoklu Saldırı Savunması", "srd": "Multiattack Defense",
                            "desc": "Bir turda ilk kez vurulduktan sonra o turun kalan saldırılarına karşı ZS +4."},
    "steel_will": {"name": "Çelik İrade", "srd": "Steel Will",
                   "desc": "Korkuya ve sersemlemeye karşı kurtulma zarlarında avantaj."},
}

ASI_DEFAULT = {"Warrior": ("STR", "CON"), "Paladin": ("STR", "CHA"), "Ranger": ("DEX", "WIS"),
               "Rogue": ("DEX", "CON"), "Cleric": ("WIS", "CON"), "Wizard": ("INT", "CON")}


def _f(fid, level, name, srd, desc, kind="passive", **kw) -> dict:
    return {"id": fid, "level": level, "name": name, "srd": srd, "desc": desc, "kind": kind, **kw}


CLASSES: dict[str, dict] = {
    # ── SAVAŞÇI ───────────────────────────────────────────────────────────
    "Warrior": {
        "name": "Savaşçı", "srd": "Fighter", "hit_die": 10, "primary": ("STR", "CON"),
        "saves": ("STR", "CON"), "armor": "Tüm zırhlar ve kalkan", "weapons": "Basit ve savaş silahları",
        "skills": ("Athletics", "Intimidation", "Survival"),
        "spell_stat": None, "caster": None,
        "subclass": {"key": "champion", "name": "Şampiyon", "srd": "Champion", "level": 3,
                     "intro": "Şampiyon, saf beden gücüyle ölümcül olmayı seçer: kritik vuruşları daha sık gelir, "
                              "bedeni bir atletinkinden üstündür."},
        "features": [
            _f("fighting_style", 1, "Savaş Tarzı", "Fighting Style", "Bir savaş tarzı seçersin.", "choice"),
            _f("second_wind", 1, "İkinci Soluk", "Second Wind",
               "Bonus aksiyon: 1d10 + seviye can kazanırsın (aynı tur saldırırsın). Dinlenme başına 1.",
               "active", resource="second_wind"),
            _f("action_surge", 2, "Aksiyon Patlaması", "Action Surge",
               "Bu tur iki kez Saldır aksiyonu yaparsın. Dinlenme başına 1.", "active", resource="action_surge"),
            _f("improved_critical", 3, "Gelişmiş Kritik", "Improved Critical",
               "Silah saldırısında 19 ve 20 kritik vuruştur.", subclass=True),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("extra_attack", 5, "Ekstra Saldırı", "Extra Attack", "Saldır aksiyonunda iki kez vurursun."),
            _f("asi_6", 6, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("remarkable_athlete", 7, "Olağanüstü Atlet", "Remarkable Athlete",
               "Yetkin olmadığın GÜÇ/ÇEV/DAY kontrollerine ve inisiyatife ustalığının yarısını eklersin.",
               subclass=True),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("indomitable", 9, "Boyun Eğmez", "Indomitable",
               "Başarısız bir kurtulma zarını otomatik olarak yeniden atarsın. Dinlenme başına 1.",
               resource="indomitable"),
            _f("fighting_style_2", 10, "Ek Savaş Tarzı", "Additional Fighting Style",
               "İkinci bir savaş tarzı seçersin.", "choice", subclass=True),
        ],
    },
    # ── HIRSIZ ────────────────────────────────────────────────────────────
    "Rogue": {
        "name": "Hırsız", "srd": "Rogue", "hit_die": 8, "primary": ("DEX",),
        "saves": ("DEX", "INT"), "armor": "Hafif zırh", "weapons": "Basit silahlar, kısa kılıç, rapier, yay",
        "skills": ("Stealth", "Lockpicking", "Deception", "Acrobatics"),
        "spell_stat": None, "caster": None,
        "subclass": {"key": "thief", "name": "Hırsız (Thief)", "srd": "Thief", "level": 3,
                     "intro": "Hırsız arketipi el çabukluğunu savaşa taşır: kemerindeki iksire uzanmak ona "
                              "bir nefes kadar kısa sürer."},
        "features": [
            _f("expertise", 1, "Uzmanlık", "Expertise",
               "Seçtiğin iki becerinin kontrollerinde ustalık bonusun iki katına çıkar.", "choice"),
            _f("sneak_attack", 1, "Sinsi Saldırı", "Sneak Attack",
               "Turda bir kez, avantajlıyken, savaşın ilk turunda, saklanmışken ya da hedef korkmuş/sersem/"
               "bağlıyken isabette ek hasar: 1d6 (her iki seviyede +1d6)."),
            _f("cunning_action", 2, "Kurnaz Eylem", "Cunning Action",
               "Bonus aksiyonla saklanırsın (Gizlilik kontrolü; başarı → bu turki saldırın avantajlı) "
               "ve kaçma denemelerin avantajlıdır."),
            _f("fast_hands", 3, "Hızlı Eller", "Fast Hands",
               "Savaşta eşya kullanmak turunu harcamaz: iksiri içip aynı tur saldırırsın.", subclass=True),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("uncanny_dodge", 5, "Tekinsiz Kaçınma", "Uncanny Dodge",
               "Her turun ilk isabet eden saldırısının hasarı yarıya iner."),
            _f("expertise_2", 6, "Uzmanlık", "Expertise", "İki beceri daha seçersin.", "choice"),
            _f("evasion", 7, "Kaçınma", "Evasion",
               "Uyarlama: ÇEV kurtulmasında başarırsan etkiden tamamen kurtulursun; başarısızlıkta etki yarı sürer."),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("supreme_sneak", 9, "Kusursuz Gizlilik", "Supreme Sneak",
               "Gizlilik kontrollerinde (savaşta saklanma dahil) avantajlısın.", subclass=True),
            _f("asi_10", 10, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
        ],
    },
    # ── PALADİN ───────────────────────────────────────────────────────────
    "Paladin": {
        "name": "Paladin", "srd": "Paladin", "hit_die": 10, "primary": ("STR", "CHA"),
        "saves": ("WIS", "CHA"), "armor": "Tüm zırhlar ve kalkan", "weapons": "Basit ve savaş silahları",
        "skills": ("Athletics", "Persuasion", "Religion"),
        "spell_stat": "CHA", "caster": "half",
        "subclass": {"key": "devotion", "name": "Adanmışlık Yemini", "srd": "Oath of Devotion", "level": 3,
                     "intro": "Adanmışlık Yemini dürüstlüğe, cesarete ve merhamete bağlılıktır. Kutsal güç "
                              "silahını aydınlatır, kötülüğe karşı seni korur."},
        "features": [
            _f("divine_sense", 1, "İlahi Algı", "Divine Sense",
               "Savaş dışı: yakındaki ölümsüz ve iblislerin varlığını sezersin. Dinlenme başına 1 + KAR.",
               "active", resource="divine_sense"),
            _f("lay_on_hands", 1, "El ile Şifa", "Lay on Hands",
               "Seviye×5 puanlık şifa havuzu; dokunarak can verirsin (5 puanla zehri kesersin). Dinlenmede dolar.",
               "active", resource="lay_on_hands"),
            _f("fighting_style", 2, "Savaş Tarzı", "Fighting Style", "Bir savaş tarzı seçersin.", "choice"),
            _f("spellcasting", 2, "Büyü", "Spellcasting", "Paladin büyülerini KARİZMA ile yaparsın; "
               "dinlendikten sonra hazırladığın büyüleri değiştirebilirsin."),
            _f("divine_smite", 2, "İlahi Çarpı", "Divine Smite",
               "Yakın dövüş isabetinde mana harcayıp +2d8 ışıltı hasarı (her ek büyü seviyesi +1d8, ölümsüz/"
               "iblise +1d8). Mana yalnız isabet ederse harcanır."),
            _f("divine_health", 3, "İlahi Sağlık", "Divine Health",
               "Uyarlama: hastalık ve zehir etkilerine bağışıksın.", subclass=False),
            _f("sacred_weapon", 3, "Kutsal Silah", "Channel Divinity: Sacred Weapon",
               "Kanal Gücü: savaş boyunca saldırı zarlarına +KAR (en az +1).", "active",
               resource="channel_divinity", subclass=True),
            _f("turn_the_unholy", 3, "Kutsal Olmayanı Kov", "Channel Divinity: Turn the Unholy",
               "Kanal Gücü: ölümsüz ve iblisler BİL kurtulmasını geçemezse kaçmaya çalışır (hasar alınca biter).",
               "active", resource="channel_divinity", subclass=True),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("extra_attack", 5, "Ekstra Saldırı", "Extra Attack", "Saldır aksiyonunda iki kez vurursun."),
            _f("aura_of_protection", 6, "Koruma Halesi", "Aura of Protection",
               "Tüm kurtulma zarlarına KAR değiştiricini (en az +1) eklersin."),
            _f("aura_of_devotion", 7, "Adanmışlık Halesi", "Aura of Devotion",
               "Uyarlama (büyülenmeye bağışıklık): sersemlemeye karşı kurtulma zarlarında avantaj.", subclass=True),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("aura_of_courage", 10, "Cesaret Halesi", "Aura of Courage", "Korkuya bağışıksın."),
        ],
    },
    # ── RAHİP ─────────────────────────────────────────────────────────────
    "Cleric": {
        "name": "Rahip", "srd": "Cleric", "hit_die": 8, "primary": ("WIS",),
        "saves": ("WIS", "CHA"), "armor": "Hafif, orta (Hayat Alanı: ağır) zırh, kalkan", "weapons": "Basit silahlar",
        "skills": ("Medicine", "Religion", "Persuasion"),
        "spell_stat": "WIS", "caster": "full",
        "subclass": {"key": "life", "name": "Hayat Alanı", "srd": "Life Domain", "level": 1,
                     "intro": "Hayat Alanı'nın rahibi yaşamın kendisine hizmet eder: şifa büyüleri onun elinde "
                              "daha güçlüdür, ölümsüzler onun ışığından kaçar."},
        "features": [
            _f("spellcasting", 1, "Büyü", "Spellcasting", "Rahip büyülerini BİLGELİK ile yaparsın; "
               "dinlendikten sonra hazırladığın büyüleri değiştirebilirsin. Alan büyüleri her zaman hazırdır."),
            _f("disciple_of_life", 1, "Hayatın Müridi", "Disciple of Life",
               "Şifa büyülerin 2 + büyü seviyesi kadar fazla iyileştirir.", subclass=True),
            _f("turn_undead", 2, "Ölümsüzü Kov", "Channel Divinity: Turn Undead",
               "Kanal Gücü: ölümsüzler BİL kurtulmasını geçemezse kaçmaya çalışır (hasar alınca biter).",
               "active", resource="channel_divinity"),
            _f("preserve_life", 2, "Hayatı Koru", "Channel Divinity: Preserve Life",
               "Kanal Gücü: seviye×5 can, en fazla can üst sınırının yarısına kadar iyileşirsin.",
               "active", resource="channel_divinity", subclass=True),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("destroy_undead", 5, "Ölümsüzü Yok Et", "Destroy Undead",
               "Kovduğun düşük güçlü ölümsüzler (5. sv: SD ½, 8. sv: SD 1) anında yok olur."),
            _f("channel_divinity_2", 6, "Kanal Gücü (2/dinlenme)", "Channel Divinity (2/rest)",
               "Kanal Gücü'nü dinlenme başına iki kez kullanırsın."),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("divine_strike", 8, "İlahi Vuruş", "Divine Strike",
               "Turda bir kez silah isabetine +1d8 ışıltı hasarı.", subclass=True),
            _f("divine_intervention", 10, "İlahi Müdahale", "Divine Intervention",
               "Tanrına yakarırsın: seviye% şansla canın ve manan dolar, düşmanlar kaçışır. Dinlenme başına 1 deneme.",
               "active", resource="divine_intervention"),
        ],
    },
    # ── KORUCU ────────────────────────────────────────────────────────────
    "Ranger": {
        "name": "Korucu", "srd": "Ranger", "hit_die": 10, "primary": ("DEX", "WIS"),
        "saves": ("STR", "DEX"), "armor": "Hafif, orta zırh ve kalkan", "weapons": "Basit ve savaş silahları",
        "skills": ("Perception", "Stealth", "Nature"),
        "spell_stat": "WIS", "caster": "half",
        "subclass": {"key": "hunter", "name": "Avcı", "srd": "Hunter", "level": 3,
                     "intro": "Avcı, uygarlığın kıyısında bekleyen dehşetlere karşı duran ilk kalkandır: yaralı "
                              "bir avı asla bırakmaz."},
        "features": [
            _f("favored_enemy", 1, "Seçilmiş Düşman", "Favored Enemy",
               "Bir düşman türü seçersin: savaşta onları tanırsın (inisiyatif avantajlı), izlerini sürme ve "
               "onlar hakkında bilgi kontrollerinde avantajlısın.", "choice"),
            _f("natural_explorer", 1, "Doğal Kâşif", "Natural Explorer",
               "Bir arazi seçersin: orada pusuya düşme ihtimalin yarıya iner, keşif kontrollerinde ustalığın "
               "iki katına çıkar.", "choice"),
            _f("fighting_style", 2, "Savaş Tarzı", "Fighting Style", "Bir savaş tarzı seçersin.", "choice"),
            _f("spellcasting", 2, "Büyü", "Spellcasting",
               "Korucu büyülerini BİLGELİK ile yaparsın; seviye atlayınca yeni büyüler öğrenirsin."),
            _f("colossus_slayer", 3, "Dev Katili", "Hunter's Prey: Colossus Slayer",
               "Turda bir kez, canı eksik bir hedefe isabette +1d8 hasar.", subclass=True),
            _f("primeval_awareness", 3, "Kadim Farkındalık", "Primeval Awareness",
               "Savaş dışı, 2 mana: seçilmiş düşmanlarının çevredeki yerlerde olup olmadığını sezersin.", "active"),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("extra_attack", 5, "Ekstra Saldırı", "Extra Attack", "Saldır aksiyonunda iki kez vurursun."),
            _f("favored_enemy_2", 6, "Seçilmiş Düşman ve Arazi", "Favored Enemy / Natural Explorer improvement",
               "Bir düşman türü ve bir arazi daha seçersin.", "choice"),
            _f("defensive_tactics", 7, "Savunma Taktikleri", "Defensive Tactics",
               "Bir savunma taktiği seçersin.", "choice", subclass=True),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("lands_stride", 8, "Arazi Adımı", "Land's Stride",
               "Uyarlama: yolculukta pusuya düşme ihtimalin azalır; yavaşlatan bitki etkileri seni tutamaz."),
            _f("hide_in_plain_sight", 10, "Ortama Karış", "Hide in Plain Sight",
               "Uyarlama: seçtiğin arazilerde savaşın ilk turundaki saldırıların avantajlı. Bir arazi daha seçersin.",
               "choice"),
        ],
    },
    # ── BÜYÜCÜ ────────────────────────────────────────────────────────────
    "Wizard": {
        "name": "Büyücü", "srd": "Wizard", "hit_die": 6, "primary": ("INT",),
        "saves": ("INT", "WIS"), "armor": "Zırh yok (Büyülü Zırh büyüsü)", "weapons": "Hançer, asa, hafif arbalet",
        "skills": ("Arcana", "History", "Investigation"),
        "spell_stat": "INT", "caster": "full",
        "subclass": {"key": "evocation", "name": "Çağırma Okulu", "srd": "School of Evocation", "level": 2,
                     "intro": "Çağırma okulu ateşi, buzu ve yıldırımı doğrudan çağırır. Bir çağırıcının alan "
                              "büyüleri dostunu değil yalnız düşmanını yakar."},
        "features": [
            _f("spellcasting", 1, "Büyü Kitabı", "Spellcasting / Spellbook",
               "Büyülerini ZEKÂ ile yaparsın; kitabındaki her büyüyü kullanabilirsin. Her seviyede kitabına 2 büyü "
               "eklersin; bulduğun parşömenleri altınla kitabına kopyalayabilirsin."),
            _f("arcane_recovery", 1, "Gizemli Toparlanma", "Arcane Recovery",
               "Savaş dışı kısa bir molada manandan 2×⌈seviye/2⌉ geri kazanırsın. Dinlenme başına 1.",
               "active", resource="arcane_recovery"),
            _f("evocation_savant", 2, "Çağırma Bilgini", "Evocation Savant",
               "Çağırma büyülerini kitabına yarı fiyata kopyalarsın.", subclass=True),
            _f("sculpt_spells", 2, "Büyüleri Şekillendir", "Sculpt Spells",
               "Alan büyülerin (Ateş Topu, Parçala…) yakın dövüşteyken bile seni asla vurmaz.", subclass=True),
            _f("asi_4", 4, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("potent_cantrip", 6, "Güçlü Hüner Büyüsü", "Potent Cantrip",
               "Kurtulmayı başaran düşman hasarlı hüner büyülerinden yine de yarı hasar alır.", subclass=True),
            _f("asi_8", 8, "Özellik Puanı", "Ability Score Improvement", "+2 bir özelliğe ya da +1/+1.", "choice"),
            _f("empowered_evocation", 10, "Güçlendirilmiş Çağırma", "Empowered Evocation",
               "Çağırma büyülerinin hasarına ZEKÂ değiştiricini eklersin.", subclass=True),
        ],
    },
}

# Bir özellik tanımlı mı? Sınıf başına id → özellik
_FEATURE_INDEX = {c: {f["id"]: f for f in d["features"]} for c, d in CLASSES.items()}

# Seviye seçimleri: (sınıf, seviye) → [(tür, adet)]
_LEVEL_CHOICES = {
    ("Warrior", 1): [("fighting_style", 1)], ("Warrior", 10): [("fighting_style", 1)],
    ("Rogue", 1): [("expertise", 2)], ("Rogue", 6): [("expertise", 2)],
    ("Paladin", 2): [("fighting_style", 1)],
    ("Ranger", 1): [("favored_enemy", 1), ("favored_terrain", 1)],
    ("Ranger", 2): [("fighting_style", 1)],
    ("Ranger", 6): [("favored_enemy", 1), ("favored_terrain", 1)],
    ("Ranger", 7): [("defensive_tactics", 1)],
    ("Ranger", 10): [("favored_terrain", 1)],
}
ASI_LEVELS = {"Warrior": {4, 6, 8}, "Rogue": {4, 8, 10}}
DEFAULT_ASI_LEVELS = {4, 8}

FIGHTING_STYLE_OPTIONS = {"Warrior": ("archery", "defense", "dueling", "great_weapon"),
                          "Paladin": ("defense", "dueling", "great_weapon"),
                          "Ranger": ("archery", "defense", "dueling")}

# Büyü bilgisi
CANTRIPS_KNOWN = {"Wizard": {1: 3, 4: 4, 10: 5}, "Cleric": {1: 3, 4: 4, 10: 5}}
RANGER_SPELLS_KNOWN = {1: 0, 2: 2, 3: 3, 4: 3, 5: 4, 6: 4, 7: 5, 8: 5, 9: 6, 10: 6}
WIZARD_START_SPELLS = 6
WIZARD_SPELLS_PER_LEVEL = 2


def info(char_class: str) -> dict:
    return CLASSES.get(char_class, CLASSES["Warrior"])


def class_name_tr(char_class: str) -> str:
    return info(char_class)["name"]


def proficiency(level: int) -> int:
    return PROFICIENCY_BONUS.get(max(1, min(20, level)), 2)


def mod(score: int) -> int:
    return (int(score) - 10) // 2


def features_for(char_class: str, level: int) -> list[dict]:
    return [dict(f) for f in info(char_class)["features"] if f["level"] <= level]


def feature_def(char_class: str, fid: str):
    return _FEATURE_INDEX.get(char_class, {}).get(fid)


def has_feature(char: dict, fid: str) -> bool:
    f = feature_def(char.get("class", ""), fid)
    return bool(f) and f["level"] <= char.get("level", 1)


def spell_stat(char_class: str):
    return info(char_class)["spell_stat"]


def caster_type(char_class: str):
    return info(char_class)["caster"]


def max_spell_level(char_class: str, level: int) -> int:
    ct = caster_type(char_class)
    if ct == "full":
        return min(9, (level + 1) // 2)
    if ct == "half":
        return 0 if level < 2 else min(5, (level - 1) // 4 + 1)
    return 0


def mana_max(char_class: str, level: int, stats: dict) -> int:
    ct = caster_type(char_class)
    if not ct:
        return 0
    m = max(0, mod((stats or {}).get(spell_stat(char_class), 10)))
    if ct == "full":
        return MANA_TABLE[max(1, min(20, level))] + m
    if level < 2:
        return 0
    return MANA_TABLE[math.ceil(level / 2)] + m


def asi_levels(char_class: str) -> set:
    return ASI_LEVELS.get(char_class, DEFAULT_ASI_LEVELS)


def cantrips_known(char_class: str, level: int) -> int:
    table = CANTRIPS_KNOWN.get(char_class)
    if not table:
        return 0
    return max(v for k, v in table.items() if k <= level)


def prepared_count(char_class: str, level: int, stats: dict) -> int:
    if char_class == "Cleric":
        return max(1, mod(stats.get("WIS", 10)) + level)
    if char_class == "Paladin":
        return 0 if level < 2 else max(1, mod(stats.get("CHA", 10)) + level // 2)
    return 0


def resources_max(char: dict) -> dict:
    """Dinlenme başına kullanım sayıları (ve El ile Şifa havuzu)."""
    c, lvl = char.get("class", ""), char.get("level", 1)
    stats = char.get("stats") or {}
    out = {}
    if c == "Warrior":
        out["second_wind"] = 1
        if lvl >= 2:
            out["action_surge"] = 1
        if lvl >= 9:
            out["indomitable"] = 1
    elif c == "Paladin":
        out["divine_sense"] = 1 + max(0, mod(stats.get("CHA", 10)))
        out["lay_on_hands"] = 5 * lvl
        if lvl >= 3:
            out["channel_divinity"] = 1
    elif c == "Cleric":
        if lvl >= 2:
            out["channel_divinity"] = 2 if lvl >= 6 else 1
        if lvl >= 10:
            out["divine_intervention"] = 1
    elif c == "Wizard":
        out["arcane_recovery"] = 1
    return out


RESOURCE_TR = {"second_wind": "İkinci Soluk", "action_surge": "Aksiyon Patlaması", "indomitable": "Boyun Eğmez",
               "divine_sense": "İlahi Algı", "lay_on_hands": "El ile Şifa havuzu", "channel_divinity": "Kanal Gücü",
               "divine_intervention": "İlahi Müdahale", "arcane_recovery": "Gizemli Toparlanma"}


def level_choice_kinds(char_class: str, level: int) -> list[tuple[str, int]]:
    out = list(_LEVEL_CHOICES.get((char_class, level), []))
    if level in asi_levels(char_class):
        out.append(("asi", 1))
    return out


def sneak_attack_dice(level: int) -> int:
    return (level + 1) // 2


def skill_proficiencies(char_class: str) -> tuple:
    return info(char_class)["skills"]
