"""Hibrit LLM yönlendirici + Claude sağlayıcısı — ağ çağrısı YOK.

Sahte bir `anthropic` istemcisi ve sahte yerel sağlayıcı kullanılır; gerçek Ollama'ya ya da
Anthropic API'sine hiç gidilmez. Geçici DB ve geçici ayar klasörü kullanır (gerçek kayda,
config/secrets.json'a dokunmaz).
Çalıştırma: python tests/test_llm_router.py
"""
import asyncio
import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
TMP = Path(tempfile.mkdtemp(prefix="dnd_llmr_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(TMP / 'r.db').as_posix()}"   # gerçek kayda dokunma
os.environ["DND_USER_CONFIG_DIR"] = str(TMP / "cfg")                  # gerçek ayarlara dokunma
os.environ.pop("DND_LLM_DISABLED", None)
os.environ.pop("DND_LLM_MODE", None)
os.environ.pop("ANTHROPIC_API_KEY", None)
sys.path.insert(0, str(ROOT))

from engine import llm_router as LR          # noqa: E402
from engine.llm_cloud import CloudLLMError  # noqa: E402

FAKE_KEY = "sk-ant-test-0123456789-SECRETPART-wxyz"
CHUNKS = ['{"narr', 'ation": "Karanlık ', 'koridorda bir ', 'fener sallanıyor."', ', "options": ["İlerle", "Dinle"], ',
          '"dice_check": null}']


# ── Sahte anthropic istemcisi ─────────────────────────────────────────────
class FakeStream:
    def __init__(self, owner, params):
        self.owner, self.params = owner, params

    async def __aenter__(self):
        if self.owner.fail_on_start:
            raise CloudLLMError("Bağlantı yok (internet?)")
        return self

    async def __aexit__(self, *a):
        return False

    @property
    def text_stream(self):
        async def gen():
            for i, ch in enumerate(self.owner.chunks):
                if self.owner.fail_after is not None and i == self.owner.fail_after:
                    raise CloudLLMError("Zaman aşımı")
                yield ch
        return gen()

    async def get_final_message(self):
        return SimpleNamespace(stop_reason="end_turn",
                               usage=SimpleNamespace(input_tokens=1200, output_tokens=80,
                                                     cache_creation_input_tokens=0, cache_read_input_tokens=0))


class FakeAnthropic:
    def __init__(self, key):
        self.key = key
        self.calls = []
        self.chunks = CHUNKS
        self.fail_on_start = False
        self.fail_after = None
        self.bad_key = False
        outer = self

        class _Messages:
            def stream(self_inner, **params):
                outer.calls.append(params)
                return FakeStream(outer, params)

            async def create(self_inner, **params):
                outer.calls.append(params)
                return SimpleNamespace(content=[SimpleNamespace(type="text", text='{"npc_memories": []}')],
                                       usage=SimpleNamespace(input_tokens=300, output_tokens=20))

        class _Models:
            async def retrieve(self_inner, model):
                if outer.bad_key:
                    raise CloudLLMError("API anahtarı geçersiz")
                return SimpleNamespace(id=model)

        self.messages = _Messages()
        self.models = _Models()

    def with_options(self, **_):
        return self


class FakeLocal:
    name, label, model = "ollama", "Yerel (Gemma)", "gemma3:12b"

    def __init__(self, alive=True):
        self.alive = alive
        self.calls = 0

    async def health(self):
        return {"alive": self.alive, "model_ready": self.alive}

    async def chat_stream(self, messages, temperature=None):
        self.calls += 1
        for ch in ['{"narration": "Yerel ', 'anlatım."', ', "options": ["A"]}']:
            yield ch


def make_router(local=None):
    clients = []

    def factory(key):
        c = FakeAnthropic(key)
        clients.append(c)
        return c
    r = LR.LLMRouter(local=local or FakeLocal(), cloud_client_factory=factory)
    return r, clients


async def collect(r, msgs=None):
    msgs = msgs or [{"role": "system", "content": "SİSTEM " + LR.llm_engine.LENGTH_RULES["short"]},
                    {"role": "user", "content": "Kapıyı aç"}]
    return [ev async for ev in r.narrate(msgs)]


def reset_cfg():
    shutil.rmtree(TMP / "cfg", ignore_errors=True)


async def run():
    # 1) Akış → token sırası, JSON → NarrationExtractor, parametre dönüşümü, maliyet
    reset_cfg()
    r, clients = make_router()
    r.save_key(FAKE_KEY)
    evs = await collect(r)
    toks = "".join(e["text"] for e in evs if e["type"] == "token")
    res = evs[-1]
    assert toks == "Karanlık koridorda bir fener sallanıyor.", toks
    assert res["type"] == "_result" and res["provider"] == "claude" and res["options"] == ["İlerle", "Dinle"], res
    p = clients[-1].calls[-1]
    assert p["system"].startswith("SİSTEM") and [m["role"] for m in p["messages"]] == ["user"], p
    assert p["model"] == "claude-haiku-5-5" and "temperature" not in p, p
    assert p["thinking"] == {"type": "disabled"} and p["output_config"]["format"]["type"] == "json_schema", p
    u = r.usage.summary()
    assert u["session"]["input_tokens"] == 1200 and u["month"]["requests"] == 1 and u["month"]["usd"] > 0, u
    print(f"OK: Claude akışı → anlatım + seçenekler, system ayrı, temperature yok, maliyet ${u['month']['usd']}")

    # 1b) Bulutta uzun anlatım ayarı sistem mesajındaki UZUNLUK kuralını değiştirir
    cfg = json.loads((ROOT / "config" / "config.json").read_text(encoding="utf-8"))["llm"]
    r.settings = lambda: {**LR.DEFAULTS, **{k: v for k, v in cfg.items() if k in LR.DEFAULTS},
                          "narration_length": "long"}
    await collect(r)
    assert LR.llm_engine.LENGTH_RULES["long"] in clients[-1].calls[-1]["system"]
    del r.settings
    print("OK: narration_length=long bulut prompt'una uygulanıyor")

    # 2) Bulut hatası (token gelmeden) → auto modda yerele düşer + notice
    clients[-1].fail_on_start = True
    local = r.local
    evs = await collect(r)
    assert any(e["type"] == "notice" and "Yerel" in e["text"] for e in evs), evs
    assert evs[-1]["provider"] == "ollama" and local.calls == 1, evs[-1]
    # Hata önbelleğe alındı: sonraki tur buluta hiç gitmez
    n = len(clients[-1].calls)
    evs = await collect(r)
    assert evs[-1]["provider"] == "ollama" and len(clients[-1].calls) == n
    print("OK: bulut hatası → yerel + uyarı; sonraki tur bulutu boşuna denemiyor")

    # 3) Akış ortasında hata → yazılan kısım korunur (başka sağlayıcıyla tekrar yazılmaz)
    reset_cfg()
    r, clients = make_router()
    r.save_key(FAKE_KEY)
    await r.health("claude")
    clients[-1].fail_after = 3
    evs = await collect(r)
    assert evs[-1]["provider"] == "claude" and evs[-1]["partial"] and r.local.calls == 0, evs[-1]
    print("OK: akış ortasında hata → kısmi anlatım korunur, yerel model çağrılmaz")

    # 4) Anahtar yok → auto yerele; yerel de kapalı → şablon
    reset_cfg()
    r, _ = make_router()
    evs = await collect(r)
    assert evs[-1]["provider"] == "ollama", evs
    r, _ = make_router(FakeLocal(alive=False))
    evs = await collect(r)
    assert evs[-1]["provider"] == "template" and not any(e["type"] == "token" for e in evs), evs
    print("OK: anahtar yok → yerel; Ollama da kapalı → şablon")

    # 5) Modlar: cloud (anahtarsız) → şablon + uyarı; local → bulut hiç denenmez; template → LLM yok
    r, clients = make_router()
    r.set_mode("cloud")
    evs = await collect(r)
    assert evs[-1]["provider"] == "template" and any(e["type"] == "notice" for e in evs), evs
    r.save_key(FAKE_KEY)
    r.set_mode("local")
    evs = await collect(r)
    assert evs[-1]["provider"] == "ollama" and not any(c.calls for c in clients)
    r.set_mode("template")
    evs = await collect(r)
    assert evs[-1]["provider"] == "template"
    assert json.loads((TMP / "cfg" / "llm_settings.json").read_text(encoding="utf-8"))["mode"] == "template"
    assert LR.LLMRouter().mode == "template", "mod dosyadan hatırlanmalı"
    print("OK: cloud/local/template modları; mod dosyaya yazılıp yeni örnekte hatırlanıyor")

    # 6) Aylık bütçe aşıldı → auto bulutu atlar (yerele düşer) ve bildirir
    reset_cfg()
    r, clients = make_router()
    r.save_key(FAKE_KEY)
    base = r.settings
    r.settings = lambda: {**base(), "monthly_budget_usd": 0.0001}
    r.usage._settings = r.settings
    r.usage.add(1000, 1000)
    evs = await collect(r)
    assert evs[-1]["provider"] == "ollama" and any("bütçe" in e.get("text", "") for e in evs), evs
    print("OK: bütçe aşılınca auto → yerel + uyarı")

    # 7) DND_LLM_DISABLED=1 → bulut dahil hiçbir LLM
    os.environ["DND_LLM_DISABLED"] = "1"
    r, clients = make_router()
    evs = await collect(r)
    assert evs[-1]["provider"] == "template" and not any(c.calls for c in clients)
    os.environ.pop("DND_LLM_DISABLED")
    print("OK: DND_LLM_DISABLED=1 → şablon (bulut dahil)")

    # 8) Özet sağlayıcısı son anlatımla aynı
    reset_cfg()
    r, clients = make_router()
    r.save_key(FAKE_KEY)
    await collect(r)
    sp = r.summary_provider()
    assert sp is r.cloud
    out = await sp.summarize([{"role": "system", "content": "Özetle"}, {"role": "user", "content": "x"}])
    assert out.startswith("{") and "output_config" not in clients[-1].calls[-1] or \
        "format" not in clients[-1].calls[-1].get("output_config", {})
    print("OK: bulut anlatımında hafıza özeti de bulutta")


def run_api():
    """/llm/status, /llm/mode, /llm/key ve /action'daki llm_provider; anahtar yanıtta/logda yok."""
    reset_cfg()
    from fastapi.testclient import TestClient
    from api import routes as R
    router = LR.get_router()
    router.local = FakeLocal(alive=False)                 # gerçek Ollama'ya gitme
    clients = []
    router.cloud._factory = lambda k: (clients.append(FakeAnthropic(k)) or clients[-1])
    log = io.StringIO()
    with contextlib.redirect_stdout(log), TestClient(R.app) as c:
        st = c.get("/llm/status").json()
        assert st["mode"] == "auto" and not st["cloud"]["configured"] and st["active_provider"] == "template", st
        assert "alive" in st and "model_ready" in st and "model" in st   # eski istemci uyumu

        assert c.post("/llm/mode", json={"mode": "yanlis"}).status_code == 422
        st = c.post("/llm/mode", json={"mode": "cloud"}).json()
        assert st["mode"] == "cloud"

        bad = FakeAnthropic
        router.cloud._factory = lambda k: (setattr(f := bad(k), "bad_key", True) or f)
        res = c.post("/llm/key", json={"api_key": "sk-ant-yanlis-anahtar-1234"})
        assert res.json()["ok"] is False and not router.api_key()
        router.cloud._factory = lambda k: (clients.append(FakeAnthropic(k)) or clients[-1])
        res = c.post("/llm/key", json={"api_key": FAKE_KEY})
        body = res.text
        assert res.json()["ok"] and res.json()["status"]["cloud"]["configured"], body
        assert FAKE_KEY not in body and "SECRETPART" not in body, "anahtar yanıtta olmamalı"
        assert res.json()["status"]["cloud"]["key_masked"].endswith("wxyz")
        st_txt = c.get("/llm/status").text
        assert FAKE_KEY not in st_txt and "SECRETPART" not in st_txt

        camp = c.get("/campaigns").json()["campaigns"][0]
        assert c.post("/character/create", json={
            "name": "Mira", "race": "Human", "class": "Warrior",
            "stats": {"STR": 15, "DEX": 12, "CON": 14, "INT": 10, "WIS": 10, "CHA": 10},
            "campaign_id": camp["id"]}).json()["success"]

        def sse(path, body):
            with c.stream("POST", path, json=body) as resp:
                assert resp.status_code == 200, resp.status_code
                return [json.loads(line[6:]) for line in resp.iter_lines() if line.startswith("data: ")]
        evs = sse("/action/intro/stream", {})
        assert evs[-1]["llm_provider"] == "claude" and evs[-1]["llm_used"], evs[-1]
        evs = sse("/action", {"action": "Etrafı incele"})
        toks = "".join(e.get("text", "") for e in evs if e["type"] == "token")
        assert evs[-1]["llm_provider"] == "claude" and "fener" in toks, (evs[-1].get("llm_provider"), toks)

        # Bulut hatası, cloud modu → o tur şablon + hata olayı, oyun durmaz
        clients[-1].fail_on_start = True
        evs = sse("/action", {"action": "Bekle"})
        assert evs[-1]["llm_provider"] == "template" and not evs[-1]["llm_used"]
        assert any(e["type"] == "error" for e in evs)

        # Anahtarı sil → auto modda şablon (Ollama da kapalı)
        c.post("/llm/mode", json={"mode": "auto"})
        assert c.post("/llm/key", json={"api_key": ""}).json()["removed"]
        assert not router.api_key()
        evs = sse("/action", {"action": "Bekle"})
        assert evs[-1]["llm_provider"] == "template"
    assert FAKE_KEY not in log.getvalue() and "SECRETPART" not in log.getvalue(), "anahtar logda olmamalı"
    secrets = (TMP / "cfg" / "secrets.json").read_text(encoding="utf-8")
    assert FAKE_KEY not in secrets
    print("OK: /llm/status, /llm/mode, /llm/key (anahtar yanıtta/logda yok), done.llm_provider, "
          "bulut hatası → şablon")


if __name__ == "__main__":
    try:
        asyncio.run(run())
        run_api()
        print("\n>>> LLM yönlendirici testi BASARILI!")
    finally:
        shutil.rmtree(TMP, ignore_errors=True)
