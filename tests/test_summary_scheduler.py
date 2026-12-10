"""Arka plan hafıza özeti zamanlayıcısı (api/routes.py): iptal, bekleyen tekrar, koruma.

Gerçek LLM yok; `_summarize_recent` sahte bir bekleme ile değiştirilir.
Çalıştırma: python tests/test_summary_scheduler.py
"""
import asyncio
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_TMP = Path(tempfile.mkdtemp(prefix="dnd_sched_"))
os.environ["DND_DB_URL"] = f"sqlite:///{(_TMP / 's.db').as_posix()}"   # gerçek kayda dokunma
os.environ["DND_USER_STORIES_DIR"] = str(_TMP / "stories")
sys.path.insert(0, str(ROOT))

from api import routes as R  # noqa: E402

FINISHED: list[int] = []


async def fake_summary(save_id, char_id, campaign_id, turn, provider=None):
    await asyncio.sleep(0.2)
    FINISHED.append(turn)


async def run():
    R._summarize_recent = fake_summary

    # 1) Yeni anlatım başlayınca süren özet iptal edilir ve bekleyen olarak işaretlenir
    R._schedule_summary(1, 1, 1, turn=5)
    await asyncio.sleep(0)
    R._cancel_summaries()
    await asyncio.sleep(0.01)
    assert 1 in R._summary_pending and R._summary_cancels[1] == 1 and not FINISHED

    # 2) İkinci iptal
    R._schedule_summary(1, 1, 1, turn=6)
    await asyncio.sleep(0)
    R._cancel_summaries()
    assert R._summary_cancels[1] == 2

    # 3) Üçüncü deneme korunur: iptal edilmez, tamamlanır, sayaç sıfırlanır
    R._schedule_summary(1, 1, 1, turn=7)
    await asyncio.sleep(0)
    R._cancel_summaries()
    assert 1 in R._summary_tasks, "korunan özet iptal edilmemeli"
    R._schedule_summary(1, 1, 1, turn=8)   # sürerken yenisi başlatılmaz
    await asyncio.sleep(0.3)
    assert FINISHED == [7], FINISHED
    assert 1 not in R._summary_cancels and 1 not in R._summary_pending

    # 4) Başka kaydın anlatımı da (GPU tek) korunmayan özeti iptal eder
    R._schedule_summary(2, 2, 1, turn=5)
    await asyncio.sleep(0)
    R._cancel_summaries()
    assert 2 in R._summary_pending

    # 5) Buluttaki özet GPU kullanmaz → yerel anlatım başlasa da iptal edilmez
    class _Cloud:
        name = "claude"
    R._schedule_summary(3, 3, 1, turn=5, provider=_Cloud())
    await asyncio.sleep(0)
    R._cancel_summaries()
    assert 3 in R._summary_tasks and 3 not in R._summary_pending, "bulut özeti iptal edilmemeli"
    await asyncio.sleep(0.3)
    print("OK: iptal → bekleyen, 2 iptalden sonra koruma, tamamlanınca sayaç sıfır, kayıtlar arası iptal, "
          "bulut özeti korunur")


if __name__ == "__main__":
    asyncio.run(run())
    print("\n>>> Özet zamanlayıcı testi BASARILI!")
