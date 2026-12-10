"""
D&D Oyun Motoru — CLI

Çalıştırmak için:
    python cli/main_cli.py

Özellikler:
- Karakter oluşturma wizard'ı (isim, ırk, sınıf, stat zar / manuel)
- Kampanya seçimi (3 hazır şablon)
- Oyun döngüsü: aksiyon gir → DM anlatısı → HP/state güncelle
- Zar her zaman kod tarafında atılır, LLM asla zar atmaz
- Ollama yoksa mock DM fallback
- SQLite DB'ye kayıt
- Renkli terminal çıktısı (rich)
"""
import sys
import asyncio
import random
import uuid
from pathlib import Path

# Proje kök dizinini path'e ekle
ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.prompt import Prompt, IntPrompt, Confirm
from rich import print as rprint
from rich.text import Text
from rich.rule import Rule
from rich.progress import Progress, SpinnerColumn, TextColumn

from database.session import init_db, db_session
from database.models import Character, Campaign, CharacterFlag
from engine.dice import DiceRoller
from engine.combat import CombatEngine, detect_combat_trigger, detect_flee_attempt
from engine.memory_service import MemoryService
from engine import llm as llm_engine
from engine import mock_dm
from engine.state_manager import (
    ORIGINS, CLASS_SKILLS,
    CLASS_INITIAL_WEAPONS, CLASS_INITIAL_ARMORS,
    StateManager,
)
from engine.progression import (
    XP_THRESHOLDS, get_level_for_xp, get_skills_for_level,
    CLASS_SKILL_TREE,
)

console = Console()
dice = DiceRoller()
combat_engine = CombatEngine()


# ──────────────────────────────────────────────────────────────
#  Yardımcı Görsel Fonksiyonlar
# ──────────────────────────────────────────────────────────────
BANNER = r"""
  ██████╗     ██╗  ██╗    ██████╗
  ██╔══██╗    ╚██╗██╔╝    ██╔══██╗
  ██████╔╝     ╚███╔╝     ██████╔╝
  ██╔══██╗     ██╔██╗     ██╔═══╝
  ██║  ██║    ██╔╝ ██╗    ██║
  ╚═╝  ╚═╝    ╚═╝  ╚═╝    ╚═╝

  [bold red]DUNGEON MASTER AI[/bold red] — [dim]LLM Destekli D&D Oyun Motoru[/dim]
  [dim]CLI · Ollama/Gemma3[/dim]
"""

RACE_BONUSES: dict[str, dict[str, int]] = {
    "İnsan":    {"STR": 1, "DEX": 1, "CON": 1, "INT": 1, "WIS": 1, "CHA": 1},
    "Elf":      {"DEX": 2, "INT": 1},
    "Cüce":     {"CON": 2, "STR": 1},
    "Ork":      {"STR": 2, "CON": 1},
    "Yarım Boy":{"DEX": 2, "CHA": 1},
    "Tiefling": {"CHA": 2, "INT": 1},
}

CLASS_HP_DIE: dict[str, int] = {
    "Savaşçı": 10, "Paladin": 10, "İzci": 8,
    "Hırsız": 8, "Rahip": 8, "Büyücü": 6,
}

CLASS_MAP: dict[str, str] = {
    "Savaşçı": "Warrior", "Paladin": "Paladin", "İzci": "Ranger",
    "Hırsız": "Rogue", "Rahip": "Cleric", "Büyücü": "Wizard",
}


def _calc_mod(val: int) -> int:
    return (val - 10) // 2


def _mod_str(val: int) -> str:
    return f"+{val}" if val >= 0 else str(val)


def print_separator():
    console.print(Rule(style="dim red"))


def print_stat_table(stats: dict[str, int]):
    table = Table(show_header=True, header_style="bold magenta", box=None, padding=(0, 2))
    for stat in ["STR", "DEX", "CON", "INT", "WIS", "CHA"]:
        table.add_column(stat, justify="center", style="cyan")
    table.add_row(*[f"{stats[s]} ({_mod_str(_calc_mod(stats[s]))})" for s in ["STR","DEX","CON","INT","WIS","CHA"]])
    console.print(table)


def print_character_sheet(char_data: dict):
    """Karakter özetini renkli panel olarak gösterir."""
    hp = char_data.get("hp", {"current": 0, "max": 0})
    stats = char_data.get("stats", {})
    lines = [
        f"[bold]{char_data.get('name', '?')}[/bold]  "
        f"[dim]{char_data.get('race','?')} {char_data.get('class','?')}[/dim]",
        f"Seviye [yellow]{char_data.get('level', 1)}[/yellow]  |  "
        f"XP: [green]{char_data.get('experience', 0)}[/green]",
        f"Can: [red]{hp['current']}/{hp['max']}[/red]  |  "
        f"ZS: [blue]{char_data.get('ac', 10)}[/blue]  |  "
        f"Altın: [yellow]{char_data.get('gold', 0)}[/yellow]",
    ]
    stat_str = "  ".join(
        f"[cyan]{s}[/cyan]:{stats.get(s,10)}([dim]{_mod_str(_calc_mod(stats.get(s,10)))}[/dim])"
        for s in ["STR","DEX","CON","INT","WIS","CHA"]
    )
    lines.append(stat_str)
    console.print(Panel("\n".join(lines), border_style="red", title="[bold]Karakter[/bold]"))


def print_dm_response(response):
    """DM anlatısını panelde göster, seçenekleri listele."""
    narration = response.narration if hasattr(response, "narration") else str(response)
    console.print(Panel(
        f"[italic]{narration}[/italic]",
        border_style="dim yellow",
        title="[bold yellow]⚔ Dungeon Master[/bold yellow]",
        padding=(1, 2),
    ))

    if hasattr(response, "options") and response.options:
        console.print("\n[bold]Seçeneklerin:[/bold]")
        for i, opt in enumerate(response.options, 1):
            console.print(f"  [cyan]{i}.[/cyan] {opt}")
        console.print()


def print_dice_roll(die: str, raw: int, mod: int, total: int, label: str = ""):
    mod_str = _mod_str(mod)
    crit = ""
    if die == "d20":
        if raw == 20:
            crit = " [bold green]🎯 KRİTİK![/bold green]"
        elif raw == 1:
            crit = " [bold red]💀 FELAKET![/bold red]"
    console.print(
        f"  [dim]🎲 {label or 'Zar'}: {die.upper()} → [white]{raw}[/white] "
        f"({mod_str}) = [bold]{total}[/bold]{crit}[/dim]"
    )


# ──────────────────────────────────────────────────────────────
#  1. Karakter Oluşturma
# ──────────────────────────────────────────────────────────────
def create_character_wizard() -> dict:
    """Adım adım karakter oluşturma sihirbazı. dict döndürür."""
    console.print(Panel(
        "[bold]Yeni Karakter Oluşturuyorsun[/bold]\n"
        "[dim]Adım adım ilerleyeceğiz. Her adımda geri dönebilirsin.[/dim]",
        border_style="cyan",
    ))

    # İSİM
    print_separator()
    name = Prompt.ask("[cyan]Karakterinin adı[/cyan]").strip()
    if not name:
        name = "Kahraman"

    # IRK
    print_separator()
    console.print("[bold]Irk seç:[/bold]")
    races = list(RACE_BONUSES.keys())
    for i, r in enumerate(races, 1):
        bonuses = RACE_BONUSES[r]
        bonus_str = ", ".join(f"{k}+{v}" for k, v in bonuses.items())
        console.print(f"  [cyan]{i}.[/cyan] {r:10} [dim]({bonus_str})[/dim]")
    race_idx = IntPrompt.ask("Seçim", default=1)
    race = races[min(max(race_idx - 1, 0), len(races) - 1)]

    # SINIF
    print_separator()
    console.print("[bold]Sınıf seç:[/bold]")
    classes = list(CLASS_MAP.keys())
    class_descs = {
        "Savaşçı": "Güçlü, dayanıklı, yakın dövüş ustası",
        "Paladin":  "Kutsal savaşçı, iyileştirme yeteneği",
        "İzci":     "Hız ve doğa bilgisi, uzak mesafe",
        "Hırsız":   "Gizlilik, hile, kritik vuruş",
        "Rahip":    "İlahi büyü, iyileştirme, ölümsüzlere karşı",
        "Büyücü":   "Güçlü büyüler, düşük can, yüksek hasar",
    }
    for i, c in enumerate(classes, 1):
        console.print(f"  [cyan]{i}.[/cyan] {c:10} [dim]{class_descs.get(c,'')}, Zar: d{CLASS_HP_DIE.get(c,8)}[/dim]")
    class_idx = IntPrompt.ask("Seçim", default=1)
    char_class_tr = classes[min(max(class_idx - 1, 0), len(classes) - 1)]
    char_class = CLASS_MAP[char_class_tr]

    # KÖKENç
    print_separator()
    console.print("[bold]Köken hikayeni seç:[/bold]")
    origin_keys = list(ORIGINS.keys())
    origin_names = {"exile": "Sürgün", "wanderer": "Gezgin", "avenger": "İntikamcı"}
    for i, ok in enumerate(origin_keys, 1):
        console.print(
            f"  [cyan]{i}.[/cyan] {origin_names.get(ok, ok):12} "
            f"[dim]{ORIGINS[ok]['quest'][:60]}...[/dim]"
        )
    origin_idx = IntPrompt.ask("Seçim", default=2)
    origin_key = origin_keys[min(max(origin_idx - 1, 0), len(origin_keys) - 1)]

    # STATLAR
    print_separator()
    console.print("[bold]Stat belirleme:[/bold]")
    stat_method = Prompt.ask(
        "Nasıl belirleyeceksin?",
        choices=["zar", "standart", "manuel"],
        default="zar",
    )

    if stat_method == "zar":
        console.print("[dim]4d6 atılıyor, en düşük çıkarılıyor...[/dim]")
        base_stats = dice.roll_stat_block()
        # Irk bonusu ekle
        bonuses = RACE_BONUSES.get(race, {})
        stats = {k: min(20, base_stats[k] + bonuses.get(k, 0)) for k in base_stats}
        console.print("[dim]Taban stat'lar:[/dim]")
        print_stat_table(base_stats)
        if bonuses:
            console.print(f"[dim]{race} ırk bonusu eklendi:[/dim]")
        console.print("[green]Final stat'lar:[/green]")
        print_stat_table(stats)

    elif stat_method == "standart":
        # D&D 5e standart dizi: 15,14,13,12,10,8
        standard = [15, 14, 13, 12, 10, 8]
        stat_names = ["STR", "DEX", "CON", "INT", "WIS", "CHA"]
        console.print("[dim]Standart dizi: 15, 14, 13, 12, 10, 8[/dim]")
        console.print("Her stat'a bir değer ata (1-6 arası sıra numarası gir):")
        stats = {}
        available = list(standard)
        for stat in stat_names:
            for j, val in enumerate(available):
                console.print(f"  [cyan]{j+1}.[/cyan] {val}", end="  ")
            console.print()
            choice = IntPrompt.ask(f"{stat} için seçim", default=1)
            idx = min(max(choice - 1, 0), len(available) - 1)
            stats[stat] = available.pop(idx)
        bonuses = RACE_BONUSES.get(race, {})
        stats = {k: min(20, stats[k] + bonuses.get(k, 0)) for k in stats}

    else:  # manuel
        stat_names = ["STR", "DEX", "CON", "INT", "WIS", "CHA"]
        stats = {}
        for stat in stat_names:
            val = IntPrompt.ask(f"{stat} değeri (3-20)", default=10)
            stats[stat] = min(20, max(3, val))

    # Hesaplamalar
    mods = {k: _calc_mod(v) for k, v in stats.items()}
    hp_die = CLASS_HP_DIE.get(char_class_tr, 8)
    max_hp = hp_die + mods.get("CON", 0)
    max_hp = max(max_hp, 1)
    max_mana = 10 + mods.get("INT", 0) * 2

    start_weapon = CLASS_INITIAL_WEAPONS.get(char_class, CLASS_INITIAL_WEAPONS["Warrior"])
    start_armor  = CLASS_INITIAL_ARMORS.get(char_class, CLASS_INITIAL_ARMORS["Warrior"])

    # AC hesapla
    base_ac = start_armor.get("base_ac", 10)
    armor_type = start_armor.get("armor_type", "light")
    if armor_type == "heavy":
        ac = base_ac
    elif armor_type == "medium":
        ac = base_ac + min(mods.get("DEX", 0), 2)
    else:
        ac = base_ac + mods.get("DEX", 0)

    origin = ORIGINS.get(origin_key, ORIGINS["wanderer"])
    level_1_skills = CLASS_SKILL_TREE.get(char_class, {}).get(1, [])

    char_data = {
        "name":           name,
        "race":           race,
        "class":          char_class,
        "class_tr":       char_class_tr,
        "level":          1,
        "experience":     0,
        "proficiency":    2,
        "hp":             {"current": max_hp, "max": max_hp},
        "mana":           {"current": max_mana, "max": max_mana},
        "stats":          stats,
        "modifiers":      mods,
        "ac":             ac,
        "equipment":      {"weapon": start_weapon, "armor": start_armor},
        "skills":         CLASS_SKILLS.get(char_class, []),
        "skills_learned": [dict(s) for s in level_1_skills],
        "inventory":      list(origin.get("items", [])),
        "gold":           50,
        "status_effects": [],
        "origin":         origin_key,
        "active_quest":   origin.get("quest", "Bilinmeyeni keşfet"),
    }

    # Özet göster
    print_separator()
    console.print("\n[bold green]✓ Karakter Hazır![/bold green]\n")
    print_character_sheet(char_data)
    console.print(f"\n[dim]Görev: {char_data['active_quest']}[/dim]")

    if not Confirm.ask("\nBu karakterle devam et?", default=True):
        return create_character_wizard()  # Yeniden başla

    return char_data


# ──────────────────────────────────────────────────────────────
#  2. Kampanya Seçimi
# ──────────────────────────────────────────────────────────────
def select_campaign(db) -> Campaign:
    """DB'deki kampanya şablonlarını listeler ve seçtirير."""
    from database.models import Campaign
    campaigns = db.query(Campaign).filter(Campaign.is_template == True).all()

    print_separator()
    console.print("[bold]Kampanya Seç:[/bold]")

    if not campaigns:
        console.print("[red]Kampanya şablonu bulunamadı! DB seed çalıştırılmadı mı?[/red]")
        raise SystemExit(1)

    theme_icons = {
        "dark_fantasy": "🏰",
        "necromancy":   "💀",
        "nature_horror": "🌲",
        "cursed_port":  "⚓",
    }

    for i, c in enumerate(campaigns, 1):
        icon = theme_icons.get(c.theme, "⚔")
        console.print(f"  [cyan]{i}.[/cyan] {icon} [bold]{c.title}[/bold]")
        console.print(f"      [dim]{c.main_quest_summary[:100]}...[/dim]")
        console.print()

    choice = IntPrompt.ask("Seçim", default=1)
    return campaigns[min(max(choice - 1, 0), len(campaigns) - 1)]


# ──────────────────────────────────────────────────────────────
#  3. DB'ye Karakter Kaydetme
# ──────────────────────────────────────────────────────────────
def save_character_to_db(db, char_data: dict, campaign: Campaign) -> Character:
    """Karakter verisini DB'ye yazar ve Character ORM nesnesi döndürür."""
    char = Character(
        session_id=str(uuid.uuid4()),
        name=char_data["name"],
        race=char_data["race"],
        char_class=char_data["class"],
        level=char_data["level"],
        xp=char_data["experience"],
        proficiency=char_data["proficiency"],
        stats=char_data["stats"],
        modifiers=char_data["modifiers"],
        hp_current=char_data["hp"]["current"],
        hp_max=char_data["hp"]["max"],
        mana_current=char_data["mana"]["current"],
        mana_max=char_data["mana"]["max"],
        ac=char_data["ac"],
        equipment=char_data["equipment"],
        inventory=char_data["inventory"],
        skills_learned=char_data["skills_learned"],
        status_effects=char_data["status_effects"],
        gold=char_data["gold"],
        origin=char_data["origin"],
        campaign_id=campaign.id,
    )
    db.add(char)
    db.flush()  # ID al
    return char


# ──────────────────────────────────────────────────────────────
#  4. Oyun Döngüsü
# ──────────────────────────────────────────────────────────────
async def game_loop(char_data: dict, db, character: Character, campaign: Campaign):
    """Ana oyun döngüsü."""
    memory_service = MemoryService(db)

    world = {
        "current_location": campaign.starting_location,
        "time_of_day": "akşam",
        "weather": "bulutlu",
        "active_quest": char_data["active_quest"],
    }

    combat_state = {
        "in_combat": False, "round": 0, "current_turn_index": 0,
        "initiative_order": [], "enemies": [],
    }

    turn = 0
    scene_transcript = ""

    # LLM Durum Kontrolü
    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        transient=True,
    ) as progress:
        progress.add_task("Ollama bağlantısı kontrol ediliyor...", total=None)
        llm_status = await llm_engine.ollama.health()

    if llm_status.get("alive") and llm_status.get("model_ready"):
        console.print(f"[green]✓ Ollama bağlı — Model: {llm_engine.MAIN_MODEL}[/green]")
        use_llm = True
    else:
        model_info = llm_status.get("models", [])
        if llm_status.get("alive") and not llm_status.get("model_ready"):
            available = ", ".join(model_info[:5]) or "yok"
            console.print(
                f"[yellow]⚠ Ollama açık ama model yüklü değil. "
                f"Mevcut: [{available}]. Mock DM kullanılıyor.[/yellow]"
            )
        else:
            console.print("[yellow]⚠ Ollama bulunamadı — Mock DM kullanılıyor.[/yellow]")
        use_llm = False

    # Giriş Sahnesi
    print_separator()
    console.print(f"\n[bold cyan]📍 {world['current_location']}[/bold cyan]")
    console.print(f"[dim]🗺 Kampanya: {campaign.title}[/dim]\n")

    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), transient=True) as progress:
        progress.add_task("DM sahne yazıyor...", total=None)
        if use_llm:
            intro_resp = await llm_engine.ollama.generate_intro(
                char_data, world, campaign.main_quest_summary
            )
        else:
            intro_text = mock_dm.get_intro_scene(world["current_location"], char_data)
            from engine.llm import DMResponse
            intro_resp = DMResponse(narration=intro_text, options=["İlerle", "Etrafı incele"])

    print_dm_response(intro_resp)
    scene_transcript += f"\nGiriş: {intro_resp.narration}\n"

    # Ana Döngü
    while True:
        turn += 1
        print_separator()
        print_character_sheet(char_data)

        # Komut İstemi
        if combat_state["in_combat"]:
            alive_enemies = [e for e in combat_state["enemies"] if e.get("alive")]
            if alive_enemies:
                enemy_names = ", ".join(e["name"] for e in alive_enemies)
                console.print(f"\n[bold red]⚔ SAVAŞ TURU {combat_state['round']}[/bold red] — Düşmanlar: {enemy_names}")
            console.print("[dim]Komutlar: saldır, büyü, kaç, [yetenek adı][/dim]")
        else:
            console.print(f"\n[dim]📍 {world['current_location']} | Tur {turn}[/dim]")
            console.print("[dim]Ne yapıyorsun? ('durum' için karakter bilgisi, 'çıkış' için oyundan çık)[/dim]")

        action = Prompt.ask("\n[bold]>[/bold]").strip()

        if not action:
            continue

        # Özel Komutlar
        if action.lower() in ("çıkış", "exit", "quit", "q"):
            if Confirm.ask("Oyundan çıkmak istiyor musun?", default=False):
                # DB'ye son durumu kaydet
                character.hp_current = char_data["hp"]["current"]
                character.xp = char_data["experience"]
                character.gold = char_data["gold"]
                db.flush()
                console.print("[dim]Oyun kaydedildi. Görüşürüz, kahraman.[/dim]")
                break
            continue

        if action.lower() in ("durum", "status"):
            print_character_sheet(char_data)
            continue

        if action.lower() in ("envanter", "inventory", "i"):
            inv = char_data.get("inventory", [])
            if inv:
                console.print("\n[bold]Envanter:[/bold]")
                for item in inv:
                    console.print(f"  • {item.get('name', '?')} — {item.get('description', '')}")
            else:
                console.print("[dim]Envanter boş.[/dim]")
            continue

        # ── SAVAŞ MODU ───────────────────────────────────────────────────
        if combat_state["in_combat"]:
            dm_resp, char_data, combat_state = await _handle_combat_action(
                action, char_data, world, combat_state, use_llm
            )
            print_dm_response(dm_resp)
            scene_transcript += f"\nSavaş turu: {dm_resp.narration}\n"

            # Savaş sonu kontrolü
            status = combat_engine.check_combat_end(combat_state, char_data)
            if status == "victory":
                rewards = combat_engine.resolve_combat_end(combat_state, char_data)
                char_data["experience"] = char_data.get("experience", 0) + rewards["xp_gained"]
                char_data["gold"] = char_data.get("gold", 0) + rewards["gold_gained"]
                combat_state = combat_engine.end_combat(combat_state)
                console.print(Panel(
                    f"[bold green]🏆 ZAFER![/bold green]\n"
                    f"XP kazandın: [yellow]+{rewards['xp_gained']}[/yellow]\n"
                    f"Altın kazandın: [yellow]+{rewards['gold_gained']}[/yellow]",
                    border_style="green",
                ))
                # Seviye kontrol
                _check_level_up(char_data)
                character.hp_current = char_data["hp"]["current"]
                character.xp = char_data["experience"]
                db.flush()

            elif status == "defeat":
                console.print(Panel(
                    "[bold red]💀 DÜŞTÜN![/bold red]\n"
                    "[dim]Karanlık seni yuttu... Ama belki bir gün yeniden uyanırsın.[/dim]",
                    border_style="red",
                ))
                break

        # ── NORMAL AKSIYON MODU ──────────────────────────────────────────
        else:
            # Savaş tetikleyicisi kontrolü
            if detect_combat_trigger(action):
                console.print("[bold red]⚔ SAVAŞ BAŞLIYOR![/bold red]")
                env_tags = campaign.environment_tags or ["forest", "dungeon"]
                monster = memory_service.select_monster_for_location(env_tags)

                if monster:
                    count = random.randint(1, 3)
                    combat_state = combat_engine.start_combat(
                        enemy_type=monster.monster_key,
                        count=count,
                        character=char_data,
                    )
                    console.print(
                        f"[red]Karşına çıkan: {count}x {monster.name_tr}[/red]\n"
                        f"[dim]{monster.flavor_prompt_hint[:80]}...[/dim]"
                    )
                    # Düşman şablonunu combat engine formatına dönüştür
                    _inject_monster_into_combat(combat_state, monster)
                else:
                    # DB'de canavar yoksa fallback
                    combat_state = combat_engine.start_combat("goblin", 2, char_data)

                # Initiative göster
                order = combat_state.get("initiative_order", [])
                initiative_text = " → ".join(
                    f"[{'cyan' if o['type']=='player' else 'red'}]{o['name']}[/] ({o['initiative']})"
                    for o in order
                )
                console.print(f"[bold]Initiative sırası:[/bold] {initiative_text}")
                continue

            # Normal aksiyon — stat check
            stat, dc = _determine_check(action, char_data)
            result, success = dice.determine_check(stat, char_data["modifiers"], dc)
            print_dice_roll(result.die, result.raw, result.modifier, result.total, label=stat)
            console.print(f"  [dim]DC: {dc} → {'[green]BAŞARILI[/green]' if success else '[red]BAŞARISIZ[/red]'}[/dim]\n")

            # LLM veya Mock DM
            with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), transient=True) as progress:
                progress.add_task("DM anlatıyor...", total=None)
                memory_ctx = memory_service.get_scene_context(
                    character_id=character.id,
                    location=world["current_location"],
                    campaign_id=campaign.id,
                    current_turn=turn,
                )
                if use_llm:
                    messages = llm_engine.build_action_messages(
                        character=char_data,
                        world=world,
                        action=action,
                        dice_result=result,
                        stat=stat,
                        dc=dc,
                        success=success,
                        memory_context=memory_ctx,
                    )
                    dm_resp = await llm_engine.ollama.chat_structured(messages)
                else:
                    text = mock_dm.generate_response(action, char_data, world, result, success, turn)
                    from engine.llm import DMResponse
                    dm_resp = DMResponse(narration=text, options=["Devam et", "Dinlen"])

            print_dm_response(dm_resp)
            scene_transcript += f"\nTur {turn}: {action} → {dm_resp.narration}\n"

            # DB güncelle
            character.hp_current = char_data["hp"]["current"]
            db.flush()

    # Sahne Özeti (oyun bitince)
    if use_llm and len(scene_transcript) > 100:
        console.print("[dim]Sahne kaydediliyor...[/dim]")
        try:
            counts = await memory_service.record_scene_outcome(
                scene_transcript=scene_transcript,
                character_id=character.id,
                campaign_id=campaign.id,
                current_turn=turn,
                ollama_client=llm_engine.ollama,
            )
            if any(v > 0 for v in counts.values()):
                console.print(
                    f"[dim]📝 Kaydedildi: {counts['memories_added']} hafıza, "
                    f"{counts['events_added']} olay, {counts['flags_added']} karar.[/dim]"
                )
        except Exception:
            pass


# ──────────────────────────────────────────────────────────────
#  Yardımcı Oyun Fonksiyonları
# ──────────────────────────────────────────────────────────────
def _determine_check(action: str, char_data: dict) -> tuple[str, int]:
    """Aksiyon metnine göre hangi stat'ın kontrol edileceğini belirler."""
    lower = action.lower()
    if any(w in lower for w in ["kır", "it", "çek", "tırman", "atla", "zıpla"]):
        return "STR", 14
    if any(w in lower for w in ["sinsi", "gizlen", "sessiz", "kaç", "sıvış"]):
        return "DEX", 13
    if any(w in lower for w in ["dirken", "zehir", "dayan", "koş", "maraton"]):
        return "CON", 12
    if any(w in lower for w in ["incele", "araştır", "oku", "bul", "analiz"]):
        return "INT", 14
    if any(w in lower for w in ["fark et", "duy", "hisset", "sez", "izle"]):
        return "WIS", 13
    if any(w in lower for w in ["ikna", "kandır", "konuş", "yalanla", "şarm"]):
        return "CHA", 14
    # Varsayılan: STR DC 12
    return "STR", 12


def _inject_monster_into_combat(combat_state: dict, monster) -> None:
    """DB'den gelen Monster nesnesini combat_state enemies formatına dönüştürür."""
    stats = monster.base_stats or {}
    for enemy in combat_state["enemies"]:
        enemy["hp"]["current"] = stats.get("hp", enemy["hp"]["current"])
        enemy["hp"]["max"]     = stats.get("hp", enemy["hp"]["max"])
        enemy["ac"]            = stats.get("ac", enemy["ac"])
        enemy["atk_bonus"]     = stats.get("atk_bonus", enemy["atk_bonus"])
        enemy["damage"]        = stats.get("damage_dice", enemy.get("damage", "1d6"))
        enemy["xp"]            = stats.get("xp", enemy["xp"])


async def _handle_combat_action(
    action: str,
    char_data: dict,
    world: dict,
    combat_state: dict,
    use_llm: bool,
) -> tuple:
    """Savaş aksiyonunu işler, DM yanıtı, güncel char_data ve combat_state döndürür."""
    from engine.llm import DMResponse

    # Kaçma
    if detect_flee_attempt(action):
        flee_result = combat_engine.flee_attempt(char_data)
        print_dice_roll("d20", flee_result["roll_raw"], flee_result["modifier"], flee_result["total"], "DEX (Kaçış)")
        if flee_result["success"]:
            combat_state = combat_engine.end_combat(combat_state)
            return DMResponse(
                narration="Nefes nefese, adımlarını hızlandırıyorsun — karanlık koridorlar geride kalıyor. Kaçmayı başardın.",
                options=["Nefes al", "İlerle"]
            ), char_data, combat_state
        else:
            dm = DMResponse(
                narration="Kaçmaya çalışıyorsun ama düşman önünü kesiyor. Savaşmak zorundasın!",
                options=["Saldır", "Yeniden kaçmayı dene"]
            )
            return dm, char_data, combat_state

    # Oyuncu saldırısı
    atk_data = combat_engine.apply_player_attack(char_data, combat_state)
    atk_result = atk_data["atk_result"]
    print_dice_roll("d20", atk_result.raw, atk_result.modifier, atk_result.total, "ATK")

    if atk_data["hit"] and atk_data["damage"] > 0:
        console.print(f"  [green]VURUŞ! → {atk_data['damage']} hasar[/green]")
    elif not atk_data["hit"]:
        console.print("  [dim]ISKALADIK...[/dim]")

    # Düşman saldırıları
    enemy_actions, total_dmg = combat_engine.apply_enemy_attacks(char_data, combat_state)
    char_data["hp"]["current"] = max(0, char_data["hp"]["current"] - total_dmg)
    if total_dmg > 0:
        console.print(f"  [red]Düşmanlardan {total_dmg} hasar aldın → Can: {char_data['hp']['current']}/{char_data['hp']['max']}[/red]")

    combat_engine.advance_round(combat_state)

    # LLM veya Mock
    if use_llm:
        messages = llm_engine.build_combat_messages(
            character=char_data,
            world=world,
            action=action,
            combat_state=combat_state,
            atk_result=atk_result,
            hit=atk_data["hit"],
            damage=atk_data["damage"],
            enemy_actions=enemy_actions,
        )
        dm_resp = await llm_engine.ollama.chat_structured(messages)
    else:
        enemies = combat_state.get("enemies", [])
        alive = [e for e in enemies if e.get("alive")]
        if alive:
            text = f"Savaş kızışıyor! {'Vuruşun isabet etti.' if atk_data['hit'] else 'Saldırın ıskaladı.'} {total_dmg} hasar aldın."
        else:
            text = "Son düşman da yere yıkıldı!"
        dm_resp = DMResponse(narration=text, options=["Devam et"])

    return dm_resp, char_data, combat_state


def _check_level_up(char_data: dict) -> None:
    """XP'ye göre seviye atlama kontrolü yapar."""
    current_lvl = char_data.get("level", 1)
    current_xp = char_data.get("experience", 0)
    new_lvl = get_level_for_xp(current_xp)

    if new_lvl > current_lvl:
        char_data["level"] = new_lvl
        # HP artışı (basitleştirilmiş)
        hp_die = CLASS_HP_DIE.get(char_data.get("class_tr", "Savaşçı"), 8)
        con_mod = _calc_mod(char_data["stats"].get("CON", 10))
        hp_gain = max(1, (hp_die // 2 + 1) + con_mod)
        char_data["hp"]["max"] += hp_gain
        char_data["hp"]["current"] += hp_gain

        new_skills = []
        for lvl in range(current_lvl + 1, new_lvl + 1):
            skills = get_skills_for_level(char_data.get("class", "Warrior"), lvl)
            new_skills.extend(s["name_tr"] for s in skills)

        console.print(Panel(
            f"[bold yellow]⬆ SEVİYE ATLADIN! {current_lvl} → {new_lvl}[/bold yellow]\n"
            f"Can arttı: +{hp_gain} (Toplam: {char_data['hp']['max']})\n"
            + (f"Yeni yetenekler: {', '.join(new_skills)}" if new_skills else ""),
            border_style="yellow",
        ))


# ──────────────────────────────────────────────────────────────
#  Ana Giriş Noktası
# ──────────────────────────────────────────────────────────────
async def main():
    console.print(Panel(BANNER, border_style="red", expand=False))

    # DB başlat
    console.print("[dim]Veritabanı başlatılıyor...[/dim]")
    init_db(seed=True)
    console.print("[green]✓ Veritabanı hazır[/green]")

    with db_session() as db:
        # Kampanya seç
        campaign = select_campaign(db)

        # Karakter oluştur
        print_separator()
        char_data = create_character_wizard()

        # DB'ye kaydet
        character = save_character_to_db(db, char_data, campaign)
        db.flush()
        console.print(f"[dim]Karakter kaydedildi (ID: {character.id})[/dim]")

        print_separator()
        console.print(f"\n[bold green]Macera başlıyor! Kampanya: {campaign.title}[/bold green]\n")
        console.print("[dim]İpucu: 'durum', 'envanter', 'çıkış' komutlarını kullanabilirsin.[/dim]\n")

        # Oyun döngüsü
        await game_loop(char_data, db, character, campaign)

    console.print("\n[bold red]Macera sona erdi. Görüşürüz, kahraman.[/bold red]")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        console.print("\n[dim]Oyun kesildi.[/dim]")
    except Exception as e:
        console.print(f"\n[red]Beklenmedik hata: {e}[/red]")
        raise
