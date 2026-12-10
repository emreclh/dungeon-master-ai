"""Dosya seçme ve kaydetme (hikâye ve harita dosyaları)."""
from pathlib import Path
from typing import Optional

import flet as ft


async def pick_text_file(title: str, max_bytes: int) -> Optional[tuple]:
    """Dosya seçtirir → (ad, metin) ya da vazgeçilirse None. Web modunda yol yoktur; içerik tarayıcıdan gelir."""
    files = await ft.FilePicker().pick_files(
        dialog_title=title, file_type=ft.FilePickerFileType.CUSTOM,
        allowed_extensions=["json", "txt"], with_data=True)
    if not files:
        return None
    f = files[0]
    raw = None if (f.size or 0) > max_bytes else f.bytes if f.bytes is not None else Path(f.path).read_bytes()
    if raw is None or len(raw) > max_bytes:
        limit = f"{max_bytes // 1024 ** 2} MB" if max_bytes >= 1024 ** 2 else f"{max_bytes // 1024} KB"
        raise ValueError(f"Dosya çok büyük; en fazla {limit} olabilir.")
    try:
        return f.name, bytes(raw).decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("Dosya UTF-8 değil. Metin düzenleyicide \"UTF-8\" olarak yeniden kaydet.")


async def save_json_file(title: str, file_name: str, text: str) -> Optional[str]:
    """Kaydetme diyaloğu → yazılan yol ya da vazgeçilirse None (web modunda tarayıcı indirir, yol dönmez)."""
    return await ft.FilePicker().save_file(
        dialog_title=title, file_name=file_name, file_type=ft.FilePickerFileType.CUSTOM,
        allowed_extensions=["json"], src_bytes=text.encode("utf-8"))
