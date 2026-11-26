import base64
import io
import os
from typing import Optional, Tuple

from PIL import Image, UnidentifiedImageError
from fastapi import HTTPException
from reportlab.graphics.barcode import qr

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_CSV_BYTES = 2 * 1024 * 1024

_CSV_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Optional[str]) -> Optional[str]:
    """Protege contra CSV/Formula Injection em exportações ou re-exibições."""
    if value is None:
        return None
    text = str(value).strip()
    if text and text[0] in _CSV_FORMULA_PREFIXES:
        return f"'{text}"
    return text


def validate_and_reencode_image(content: bytes, ext: str) -> bytes:
    """Valida assinatura real da imagem via Pillow e re-codifica removendo EXIF/payloads."""
    try:
        with Image.open(io.BytesIO(content)) as img:
            img.verify()
        with Image.open(io.BytesIO(content)) as img:
            fmt_map = {
                ".png": "PNG",
                ".jpg": "JPEG",
                ".jpeg": "JPEG",
                ".webp": "WEBP",
            }
            target_fmt = fmt_map.get(ext.lower())
            if not target_fmt:
                raise HTTPException(status_code=400, detail="Formato de imagem não suportado.")
            if target_fmt == "JPEG" and img.mode in ("RGBA", "P", "LA"):
                img = img.convert("RGB")
            elif img.mode not in ("RGB", "RGBA", "L"):
                img = img.convert("RGB")
            out = io.BytesIO()
            img.save(out, format=target_fmt)
            return out.getvalue()
    except HTTPException:
        raise
    except (UnidentifiedImageError, Exception):
        raise HTTPException(status_code=400, detail="O arquivo enviado não é uma imagem válida ou está corrompido.")


def validate_pdf_bytes(content: bytes) -> None:
    """Garante que o arquivo enviado possui cabeçalho PDF real."""
    head = content.lstrip()[:16]
    if not head.startswith(b"%PDF-"):
        raise HTTPException(status_code=400, detail="O arquivo enviado não possui assinatura PDF válida.")


def generate_qr_base64_png(data: str, scale: int = 6) -> Optional[str]:
    """Gera QR Code PNG em Base64 localmente (sem envio de dados PIX a servidores terceiros)."""
    if not data:
        return None
    try:
        widget = qr.QrCodeWidget(data)
        widget.qr.make()
        matrix = widget.qr.modules
        size = len(matrix)
        border = 4
        img_size = (size + border * 2) * scale
        img = Image.new("RGB", (img_size, img_size), "white")
        pixels = img.load()
        for r, row in enumerate(matrix):
            for c, val in enumerate(row):
                if val:
                    x0 = (c + border) * scale
                    y0 = (r + border) * scale
                    for dy in range(scale):
                        for dx in range(scale):
                            pixels[x0 + dx, y0 + dy] = (0, 0, 0)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None

