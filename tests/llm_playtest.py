"""
Gerçek LLM ile oyun testi (Ollama + model gerekir; otomatik test değildir).

Geçici veritabanıyla gerçek bir uvicorn sunucusu başlatır (TestClient SSE'yi tamponladığı için
süreler ancak böyle doğru ölçülür) ve e2e botunu (`test_campaigns_e2e.play`) ona karşı oynatır.
Her hamlede: ilk anlatım token'ına ve toplam yanıta kadar geçen süre, ham JSON, eksik `options`,
şablon DM'e düşme, İngilizce kelime. Anlatımlar JSONL dosyasına yazılır (elle kural ihlali aramak için).
Sonunda NPC hafızası / karakter bayrağı / dünya olayı tablolarını özetler.

Çalıştırma (proje kökünde):
    python tests/llm_playtest.py --turns 15 --out playtest.jsonl
    python tests/llm_playtest.py --campaigns 0 --turns 5 --model gemma3:4b
    python tests/llm_playtest.py --provider claude --turns 15 --out playtest_claude.jsonl
      (Claude: ANTHROPIC_API_KEY ya da config/secrets.json gerekir; gerçek API çağrısı yapar, ücretlidir —
       sadece kullanıcı isteyince çalıştır)
"""
import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_campaigns_e2e as e2e  # noqa: E402  (geçici DB yolunu kurar, bot mantığı)

ENGLISH = re.compile(r"\b(the|and|you|your|with|from|this|that|are|was|is|of)\b", re.I)
RECORDS: list[dict] = []
CURRENT: dict = {}
PORT = 8017


def _record(kind_payload: dict, events: list[dict], first, total) -> dict:
    tokens = "".join(e["text"] for e in events if e["type"] == "token")
    done = events[-1]
    types = [e["type"] for e in events]
    st = done["state"]
    rec = {
        **CURRENT,
        "payload": kind_payload,
        "kind": done.get("kind") or ("intro" if "resumed" in done else None),
        "location": st["location"]["name"],
        "stage": st["campaign"]["stage"],
        "llm_used": done.get("llm_used"),
        "llm_provider": done.get("llm_provider"),
        "first_token_s": round(first, 2) if first is not None else None,
        "total_s": round(total, 2),
        "words": len(tokens.split()),
        "raw_json": tokens.lstrip().startswith("{") or '"narration"' in tokens,
        "has_options": "options" in types,
        "options": next((e["options"] for e in events if e["type"] == "options"), []),
        "in_combat": st["combat"].get("in_combat", False),
        "status": st["status"],
        "english_hits": sorted(set(m.lower() for m in ENGLISH.findall(tokens))),
        "errors": [e["msg"] for e in events if e["type"] == "error"],
        "system_events": [t for t in types if t not in ("token", "meta", "done", "options")],
        "narration": tokens,
    }
    RECORDS.append(rec)
    flag = "" if rec["llm_used"] else "  [ŞABLON]"
    print(f"  {rec['kind'] or '?':<8} ilk={rec['first_token_s']}s toplam={rec['total_s']}s "
          f"{rec['words']} kelime @{rec['location']}{flag}", flush=True)
    return rec


def _sse(c: httpx.Client, path: str, payload: dict):
    t0 = time.perf_counter()
    first = None
    events = []
    with c.stream("POST", path, json=payload) as r:
        if r.status_code != 200:
            r.read()
            raise RuntimeError(f"{payload} → {r.status_code} {r.text}")
        for line in r.iter_lines():
            if not line.startswith("data: "):
                continue
            ev = json.loads(line[6:])
            if ev["type"] == "token" and first is None:
                first = time.perf_counter() - t0
            events.append(ev)
    assert events and events[-1]["type"] == "done", events[-3:]
    return events, first, time.perf_counter() - t0


def timed_act(c, payload: dict) -> list[dict]:
    events, first, total = _sse(c, "/action", payload)
    _record({k: v for k, v in payload.items() if v not in ("", None)}, events, first, total)
    return events


class _Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


def summarize(out: Path) -> None:
    with out.open("w", encoding="utf-8") as f:
        for r in RECORDS:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    llm = [r for r in RECORDS if r["llm_used"]]
    turns = [r for r in llm if r["kind"] != "intro"]
    provs: dict = {}
    for r in RECORDS:
        k = r.get("llm_provider") or "?"
        provs[k] = provs.get(k, 0) + 1
    print(f"\n=== {len(RECORDS)} anlatım, {len(llm)} tanesi LLM ile — sağlayıcılar: {provs} ===")
    for label, rows in (("Açılış", [r for r in llm if r["kind"] == "intro"]), ("Tur", turns)):
        ft = [r["first_token_s"] for r in rows if r["first_token_s"] is not None]
        tt = [r["total_s"] for r in rows]
        if tt:
            print(f"{label:<7} ilk token ort {statistics.mean(ft):.1f}s / maks {max(ft):.1f}s | "
                  f"toplam ort {statistics.mean(tt):.1f}s / medyan {statistics.median(tt):.1f}s / maks {max(tt):.1f}s"
                  f" | ort {statistics.mean(r['words'] for r in rows):.0f} kelime")
    if turns:
        print(f">10s süren tur: {sum(r['total_s'] > 10 for r in turns)}/{len(turns)}")
    print(f"Şablona düşen: {len(RECORDS) - len(llm)} | Ham JSON: {sum(r['raw_json'] for r in RECORDS)}"
          f" | Hata olayı: {sum(bool(r['errors']) for r in RECORDS)}")
    no_opt = [r for r in llm if not r["has_options"] and not r["in_combat"] and r["status"] == "active"]
    print(f"Savaş dışı options'suz LLM anlatımı: {len(no_opt)}")
    print(f"İngilizce şüphesi (≥2 kelime): {sum(len(r['english_hits']) >= 2 for r in llm)}")
    print(f"Kayıt: {out}")


def memory_report() -> None:
    from database.session import SessionLocal
    from database import models as m
    db = SessionLocal()
    try:
        print("\n=== Hafıza tabloları ===")
        for name in ("NpcMemory", "CharacterFlag", "WorldEvent"):
            model = getattr(m, name)
            rows = db.query(model).all()
            print(f"{name}: {len(rows)} satır")
            for row in rows[:15]:
                cols = {c.name: getattr(row, c.name) for c in model.__table__.columns
                        if c.name not in ("id", "created_at", "updated_at")}
                print("   ", json.dumps(cols, ensure_ascii=False, default=str)[:240])
    finally:
        db.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--turns", type=int, default=15)
    ap.add_argument("--classes", default="Warrior")
    ap.add_argument("--campaigns", default="0,1,2")
    ap.add_argument("--model", default="")
    ap.add_argument("--provider", choices=["ollama", "claude"], default="ollama",
                    help="ollama → local mod; claude → cloud mod (gerçek API, ücretli)")
    ap.add_argument("--out", default="playtest.jsonl")
    a = ap.parse_args()

    env = {**os.environ, "PYTHONUNBUFFERED": "1"}
    env.pop("DND_LLM_DISABLED", None)
    if a.model:
        env["DND_LLM_MODEL"] = a.model
    env["DND_LLM_MODE"] = "cloud" if a.provider == "claude" else "local"   # kullanıcının seçili modunu değiştirmez
    log = open(Path(a.out).with_suffix(".server.log"), "w", encoding="utf-8")
    srv = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.routes:app", "--port", str(PORT)],
                           cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
    try:
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=300) as c:
            for _ in range(60):
                try:
                    c.get("/health")
                    break
                except httpx.HTTPError:
                    time.sleep(1)
            st = c.get("/llm/status", params={"refresh": True}).json()
            if a.provider == "claude":
                cl = st.get("cloud", {})
                print(f"Claude: {cl.get('model')} | anahtar: {cl.get('configured')} | erişim: {cl.get('alive')}")
                if not (cl.get("configured") and cl.get("alive")):
                    sys.exit(f"Claude hazır değil ({cl.get('error')}); bu test gerçek API ister.")
            else:
                print(f"Model: {st['model']} | hazır: {st['model_ready']}")
                if not st["model_ready"]:
                    sys.exit("Model hazır değil; bu test gerçek LLM ister.")

            e2e.act = timed_act
            orig_get = c.get

            def get(url, *args, **kw):   # play() intro'yu GET ile ister; akışlı uç noktadan ölç
                if url == "/action/intro":
                    events, first, total = _sse(c, "/action/intro/stream", {})
                    rec = _record({"intro": True}, events, first, total)
                    return _Resp({"dm_response": rec["narration"]})
                return orig_get(url, *args, **kw)
            c.get = get

            campaigns = orig_get("/campaigns").json()["campaigns"]
            for idx in (int(i) for i in a.campaigns.split(",")):
                camp = campaigns[idx]
                for cls in a.classes.split(","):
                    CURRENT.clear()
                    CURRENT.update(campaign=camp["title"], cls=cls)
                    print(f"\n### {camp['title']} — {cls}", flush=True)
                    t0 = time.perf_counter()
                    res = e2e.play(c, camp, cls, max_turns=a.turns)
                    print(f"  → {res['status']} aşamalar={res['stages']} ölüm={res['deaths']} "
                          f"süre={time.perf_counter() - t0:.0f}s", flush=True)
            time.sleep(45 if a.provider == "ollama" else 10)   # arka plandaki hafıza özetleri bitsin
            if a.provider == "claude":
                u = orig_get("/llm/status").json().get("usage", {}).get("session", {})
                print(f"\nClaude kullanımı (bu test): {u.get('requests')} istek, {u.get('input_tokens')} giriş / "
                      f"{u.get('output_tokens')} çıkış token, ~${u.get('usd')}")
    finally:
        srv.terminate()
        srv.wait(10)
        log.close()
    summarize(Path(a.out))
    memory_report()


if __name__ == "__main__":
    main()
