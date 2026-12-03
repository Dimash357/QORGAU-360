import io

import qrcode
from qrcode.constants import ERROR_CORRECT_M

from .models import QRCode


def render_qr_png(qr: QRCode, box_size: int = 12) -> bytes:
    image = qrcode.make(qr.public_url, error_correction=ERROR_CORRECT_M, box_size=box_size, border=3)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
