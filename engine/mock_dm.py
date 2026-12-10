"""
Mock DM — template tabanlı (şablon) DM yanıtları.
Ollama/LLM entegrasyonu eklenene kadar kullanılır.
LLM kullanılamadığında get_dm_response() yanıt üretir.
"""
import random
from datetime import datetime

# ------------------------------------------------------------------ #
#  Aksiyon Kategorileri                                                #
# ------------------------------------------------------------------ #
ACTION_KEYWORDS: dict[str, list[str]] = {
    "combat":  ["saldır", "vur", "kıl", "kılıç", "savaş", "dövüş", "yumruk",
                "bıçakla", "ok at", "hasar", "öldür", "yakala", "vuruş"],
    "social":  ["konuş", "sor", "ikna", "söyle", "pazarlık", "yalan", "selam",
                "merhaba", "dedikodu", "anlat", "diyalog", "tehdit", "yaker"],
    "explore": ["keşfet", "bak", "ara", "incele", "gözlemle", "araştır",
                "kontrol", "dinle", "kokla", "dokunuş", "teftiş"],
    "stealth": ["saklan", "gizlen", "sessiz", "sinsi", "takip", "gözetleme",
                "hırsızlık", "cep", "fark ettirme", "sezdir"],
    "magic":   ["büyü", "sihir", "dua", "cast", "kutsal", "lanet", "iyileş",
                "aura", "rün", "enchant", "detect"],
    "move":    ["git", "gir", "çık", "koş", "yürü", "geç", "kaç", "tırman",
                "atla", "üstünden atla", "kapıdan gir", "merdivenle"],
    "rest":    ["dinlen", "uyu", "bekle", "otur", "yemek", "yiye", "iç",
                "kamp", "mola", "nefes al", "iyileş", "bandaj"],
}

STAT_MAP: dict[str, str] = {
    "combat":  "STR",
    "social":  "CHA",
    "explore": "WIS",
    "stealth": "DEX",
    "magic":   "INT",
    "move":    "DEX",
    "rest":    "CON",
    "default": "DEX",
}

DC_MAP: dict[str, int] = {
    "combat":  14,
    "social":  12,
    "explore": 12,
    "stealth": 14,
    "magic":   13,
    "move":    10,
    "rest":    8,
    "default": 13,
}

# ------------------------------------------------------------------ #
#  Yanıt Şablonları                                                    #
# ------------------------------------------------------------------ #
RESPONSES: dict[str, dict[str, list[str]]] = {
    "combat": {
        "crit": [
            "Muhteşem bir hamle! 🎯 Kılıcın rakibine şimşek hızıyla işliyor — savunması yerle bir oluyor. Çevredekiler nefesini tuttu.",
            "İnanılmaz! Düşmanın açığını tam anında yakaladın. Kritik vuruş derinden hissettiriyor — zafer gülümsüyor sana.",
            "Efsanevi zamanlama. Rakip bu vuruşu hiç beklemiyordu — ağır hasar, anın kahramanısın.",
        ],
        "success": [
            "Saldırın hedefe ulaşıyor. Düşman sarsılıyor, geri adım atmak zorunda kalıyor — ama mücadele bitmedi.",
            "İyi hamle! Kılıcın zırhı aşıyor. Düşman yaralı ama gözleri hâlâ vahşi ve kararlı.",
            "Vuruşun iniyor. Rakip acıyla irkildi ama savaşa devam etmekte ısrarcı.",
        ],
        "fail": [
            "Hamlen savuşturuldu. Düşman kaçıp karşılık veriyor — tehlikeli pozisyondayken!",
            "Bu sefer olmadı. Rakip zamanında reaksiyon göstererek saldırını boşa düşürdü.",
            "Hız yetmedi. Düşman hamleni okuyup kaçındı — karşı hamle geliyor!",
        ],
        "crit_fail": [
            "💀 Felaket! Ayağın kaydı ve tam hamle anında dengen bozuldu. Kılıcın tutarsız bir yöne sapıyor, düşman için ideal an!",
            "Kritik hata! Tutunamadın — hata açık ve büyük. Düşman bu fırsatı kullanıyor!",
            "Yere kapaklandın! Bu anlarda kahramanlar da insana dönüyor. Rakip acımasızca üstüne geliyor.",
        ],
    },
    "social": {
        "crit": [
            "Kelimelerini ustalıkla seçiyorsun ve karşındaki tamamen ikna oluyor. Gözlerindeki şüphe sıcak bir güvene dönüşüyor. 'Evet, seninle konuşabilirim...' diyor.",
            "Büyüleyici bir konuşma. Karşındaki kişi etkilendi — istediğin bilgiyi ya da yardımı sağlamaya hazır.",
            "Mükemmel karizmayla konuştun. Herkes dinledi — sırlar dökülmek üzere.",
        ],
        "success": [
            "Konuşman etkisini gösteriyor. Karşındaki kişi kapıyı kapatmıyor ve seni dinliyor.",
            "Doğru kelimeleri buldun. Karşındaki biraz gevşeyerek bazı bilgileri paylaşıyor.",
            "Mesajın yerine ulaştı. Konuşma olumlu bir yöne doğru ilerliyor.",
        ],
        "fail": [
            "Karşındaki ikna olmadı. Gözleri kapandı, artık dinlemek istemiyor gibi davranıyor.",
            "Sözlerin şüphe yarattı. Geri çekildi ve konuyu kapatmak istiyor.",
            "Bu sefer çalışmadı. Belki farklı bir yaklaşım denemelisin.",
        ],
        "crit_fail": [
            "💀 Berbat! Yanlış şeyi, tam yanlış anda söyledin. Karşındaki gerçekten kızdı ve hızla uzaklaşıyor.",
            "Kritik hata! Sözlerin tam tersine etki yaptı. Artık sana güvenmiyor — bu belli oluyor.",
            "Dil sürçmesi felakete dönüştü. Karşındaki kişi ayağa kalktı — bu konuşma bitti.",
        ],
    },
    "explore": {
        "crit": [
            "Algıların keskinleşiyor. Normal gözden kaçacak ufak bir detayı yakalıyorsun — bu önemli bir ipucu olabilir!",
            "Dikkatin tam çalışıyor. Etrafı tararken başkalarının görmediği bir şeyi keşfediyorsun.",
            "Mükemmel gözlem! Bu ayrıntı seni kritik bir bilgiye götürüyor.",
        ],
        "success": [
            "Dikkatli bir tarama yapıyorsun. Bazı ilginç şeyler dikkat çekiyor ama tam resmi henüz göremiyorsun.",
            "Çevreyi incelerken bir şeyler yanlış hissettiriyor — daha derinden bakman gerekebilir.",
            "Yararlı bir gözlem. İpuçları birikmeye başlıyor.",
        ],
        "fail": [
            "Bu sefer dikkatin dağıktı. Aradığını bulamıyorsun — belki yeniden dener ya da farklı bir yaklaşım benimsersin.",
            "Çevreyi taradın ama hiçbir şey dikkatini çekmedi. Burada gerçekten bir şey olmayabilir.",
            "İnceleme sonuçsuz kaldı. Umutsuzluğa gerek yok — başka bir yol var mutlaka.",
        ],
        "crit_fail": [
            "💀 Dikkatini toplarken tam tersi oldu — kazara bir şeyi devirdin ve çevrendekiler duydu. Dikkatler sende!",
            "Arama sırasında yanlış bir şeye dokundun ve gürültü çıkardı. Hoş olmayan bir ilgi toplanıyor.",
            "Araştırırken bir tuzağa bastın! Neyse ki büyük hasar almadın ama dikkatli olmak gerekiyor.",
        ],
    },
    "stealth": {
        "crit": [
            "Gölgelerle bütünleşiyorsun. Hiç kimse fark etmedi — adeta orada değilmişsin gibi.",
            "Sessizce süzüldün, kimse farkında bile değil. İdeal pozisyon!",
            "Mükemmel gizlilik! Hedeflerin gözleri bir an bile sana takılmadı.",
        ],
        "success": [
            "Başardın — gizlice geçtin. Biri belki hissetti ama emin olamadı, işine döndü.",
            "Sessizce ilerliyorsun. Yakındaki biri başını kaldırıp baktı ama şüpheye kapılmadan dönüyor.",
            "Gizlice geçmeyi başardın. Nefesini güçlükle tutmak zorunda kaldın ama geçti.",
        ],
        "fail": [
            "Adımın çıkardığı ses fark edildi. Biri başını kaldırıp dikkatle bakıyor.",
            "Gölgede kalmak yetmedi — biri seni görür gibi oldu.",
            "Tam ilerleme anında ayakkabın taşa çarptı. Dikkatler sana yöneldi.",
        ],
        "crit_fail": [
            "💀 Felaket! Büyük bir gürültüyle bir şeyi devirdin — herkes seni görüyor!",
            "Tamamen deşifre oldun. Üstelik kötü bir anda. Bütün gözler sende.",
        ],
    },
    "magic": {
        "crit": [
            "Büyün inanılmaz güçle şekil alıyor. Sihir tam istediğin gibi çalışıyor — dahası bile!",
            "Mükemmel odaklanma. Arcane enerji akıyor ve büyü mükemmel şekilde gerçekleşiyor.",
        ],
        "success": [
            "Büyün işe yarıyor. Sihir istediğin gibi çalışıyor.",
            "Odaklanmayı başardın. Büyü gerçekleşiyor.",
        ],
        "fail": [
            "Konsantrasyonun dağıldı. Büyü istediğin gibi çalışmadı.",
            "Sihirsel enerji elinden kaçtı. Bu sefer olmadı.",
        ],
        "crit_fail": [
            "💀 Büyü geri tepti! Arcane enerji kontrol dışı akıyor — tehlikeli an!",
            "Kritik büyü hatası! Yanlış çıkar söylendi. Enerji sana zarar veriyor!",
        ],
    },
    "move": {
        "crit": [
            "Alanı hızla ve ustalıkla geçiyorsun. Engeller seninle uğraşamıyor.",
            "Harika hamle! Tam istediğin yere ulaştın.",
        ],
        "success": [
            "Başarıyla hareket ediyorsun. Hedefine ulaştın.",
            "İlerliyorsun, engeller aşıldı.",
        ],
        "fail": [
            "Hareket sırasında zorlandın. İstediğin yere ulaşmak bu sefer mümkün olmadı.",
            "Yol düşündüğünden daha zordu. Geri çekilmek zorunda kaldın.",
        ],
        "crit_fail": [
            "💀 Tam hareket sırasında sürçtün! Yere düştün ve aldığın hasar fena sayılmaz.",
        ],
    },
    "rest": {
        "crit": [
            "Tam anlamıyla dinlendin. Hem beden hem ruh yenilendi — enerji doldu.",
        ],
        "success": [
            "Biraz dinlendin. Kısmen kendini topladın.",
            "Mola iyi geldi. Devam etmeye hazırsın.",
        ],
        "fail": [
            "Dinlenmeye çalışıyorsun ama kafan dağılmıyor. Çok az etkili oldu.",
        ],
        "crit_fail": [
            "💀 Uyurken bir kabusla uyandın — ya da daha kötüsü, biri odaya girdi!",
        ],
    },
    "default": {
        "crit": [
            "İnanılmaz! Tam istediğin gibi oldu ve dahası. Harika sonuç!",
        ],
        "success": [
            "Başardın. Eylem istediğin gibi gerçekleşti.",
            "İyi iş! Hamlen işe yaradı.",
        ],
        "fail": [
            "Bu sefer olmadı. Farklı bir yol deneyebilirsin.",
            "İstediğini elde edemeden geri döndün.",
        ],
        "crit_fail": [
            "💀 Beklenmedik bir terslik! Durum kontrol dışına çıktı.",
        ],
    },
}

# Ortam rengi — zaman zaman eklenir, çoğunlukla boş
LOCATION_AMBIENT: dict[str, list[str]] = {
    "Shadowveil Tavernası": [
        "\n\nKöşedeki kapüşonlu yabancı seni izliyor.",
        "\n\nBarmen Rowan göz ucuyla bakıp bardağı silmeye devam ediyor.",
        "\n\nDışarıdan şiddetli bir yağmur sesi geliyor.",
        "\n\nBir köşede zar oynayan seyyahlar kahkaha atıyor.",
        "\n\nUd çalanın melodisi değişiyor — melankoli yoğunlaşıyor.",
        "", "", "", "", "",  # Çoğunlukla ambient yok
    ],
    "default": [
        "\n\nEtraf bir an sessizleşiyor.",
        "\n\nRüzgar ürkütücü bir sesle esiyor.",
        "", "", "", "",
    ],
}

OPENING_SCENES: dict[str, str] = {
    "Shadowveil Tavernası": (
        "Shadowveil Tavernası'nın ağır meşe kapısından içeri adım atıyorsun.\n\n"
        "Sıcak hava ve balmumu kokusu seni karşılıyor. Tavanı süsleyen demir "
        "şamdanlardan sarı bir ışık dökülüyor; tahta zemin yıllar içinde kazınmış, "
        "köhnemiş ama sağlam.\n\n"
        "**Barmen Rowan** — iri yarı, elleri nasırlı, yüzünde yorgun bir ifade — "
        "sana göz ucuyla bakıyor. Boş bir kadeh siliyor durmadan.\n\n"
        "Sol köşede kapüşonunu asla indirmeyen yabancı biri tek başına oturuyor. "
        "Kıpırdamıyor gibi görünse de seni takip ettiğini hissediyorsun.\n\n"
        "Sağdan iki şehir muhafızının sesi geliyor. Seni görünce susuyor ve "
        "bakışları sende kilitleniyor.\n\n"
        "Barın üzerindeki tahta panoda birkaç paralık ilanlar, kayıp duyuruları "
        "ve yırtık bir harita parçası asılı.\n\n"
        "*Ne yapmak istiyorsun?*"
    ),
}


# ------------------------------------------------------------------ #
#  Yardımcı Fonksiyonlar                                               #
# ------------------------------------------------------------------ #
def categorize_action(action: str) -> str:
    """Oyuncu aksiyonunu kategorize eder."""
    action_lower = action.lower()
    for cat, keywords in ACTION_KEYWORDS.items():
        if any(kw in action_lower for kw in keywords):
            return cat
    return "default"


def get_response_key(dice_result, success: bool) -> str:
    if dice_result.is_critical_hit:
        return "crit"
    if dice_result.is_critical_fail:
        return "crit_fail"
    return "success" if success else "fail"


def generate_response(
    action: str,
    character: dict,
    world: dict,
    dice_result,
    success: bool,
    turn: int,
) -> str:
    """Template tabanlı DM yanıtı üretir."""
    category  = categorize_action(action)
    rkey      = get_response_key(dice_result, success)
    templates = RESPONSES.get(category, RESPONSES["default"]).get(rkey, ["..."])
    response  = random.choice(templates)

    # Kişiselleştirme
    response = response.replace("{name}", character.get("name", "Kahraman"))
    response = response.replace("{action}", action[:30])

    # Ortam detayı (rastgele, çoğunlukla boş)
    location    = world.get("current_location", "default")
    ambient_list = LOCATION_AMBIENT.get(location, LOCATION_AMBIENT["default"])
    ambient     = random.choice(ambient_list)
    response   += ambient

    return response


def get_intro_scene(location: str, character: dict) -> str:
    """Konuma özgü açılış sahnesini döndürür."""
    template = OPENING_SCENES.get(location, None)
    if template:
        return template.replace("{name}", character.get("name", "Kahraman"))

    # Genel açılış
    return (
        f"'{location}' içindesin.\n\n"
        f"Etraf sessiz ama gergin. Her köşede bir hikaye var — "
        f"henüz keşfetmediğin bir hikaye.\n\n"
        f"Ne yapmak istiyorsun, {character.get('name','Kahraman')}?"
    )
