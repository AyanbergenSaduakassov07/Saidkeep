# ruff: noqa: RUF001
"""Signed minutes PDF export with a dedicated signature information page."""

from __future__ import annotations

import io
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..database import Approval, ApprovalSignature
from .execution_report import _PDF_FONT, _PDF_LOCK, _XML_BAD

TEXT = {
    "en": {
        "minutes_title": "Approved Minutes",
        "sig_heading": "Signature Information",
        "field_state": "Document state",
        "field_approval_id": "Approval ID",
        "field_approver": "Approver",
        "field_approved_at": "Approved date",
        "field_signer": "Signer name",
        "field_iin": "IIN",
        "field_bin": "BIN",
        "field_serial": "Certificate serial",
        "field_valid_until": "Certificate valid until",
        "field_signed_at": "Signed at",
        "field_sha256": "Content SHA-256",
        "note": (
            "Verification note: this PDF has no embedded signature. The detached .cms file covers the raw "
            "approved UTF-8 text, so verifying .cms against this PDF will fail. The CMS digest matches "
            "SHA-256 of the approved UTF-8 text and the signer certificate RSA signature was verified within "
            "its validity window. Root CA chain to НУЦ РК, OCSP/CRL revocation, and GOST keys are not yet "
            "checked automatically; verify the detached .cms file against the approved text before using "
            "this document as legal evidence."
        ),
        "none": "—",
    },
    "ru": {
        "minutes_title": "Утверждённый протокол",
        "sig_heading": "Сведения об электронной подписи",
        "field_state": "Статус документа",
        "field_approval_id": "ID утверждения",
        "field_approver": "Утвердил(а)",
        "field_approved_at": "Дата утверждения",
        "field_signer": "ФИО подписанта",
        "field_iin": "ИИН",
        "field_bin": "БИН",
        "field_serial": "Серийный номер сертификата",
        "field_valid_until": "Сертификат действителен до",
        "field_signed_at": "Дата и время подписания",
        "field_sha256": "SHA-256 содержимого",
        "note": (
            "Примечание о проверке: в этот PDF подпись не встроена. Откреплённый файл .cms подписывает "
            "исходный утверждённый текст в UTF-8, поэтому проверка .cms по этому PDF не пройдёт. Хеш CMS "
            "совпадает с SHA-256 утверждённого текста в UTF-8, а подпись RSA проверена в пределах срока "
            "действия сертификата. Цепочка доверия к корневому УЦ НУЦ РК, проверка отзыва (OCSP/CRL) и "
            "ключи ГОСТ пока не выполняются автоматически; проверяйте откреплённый файл .cms по "
            "утверждённому тексту перед использованием документа как юридического доказательства."
        ),
        "none": "—",
    },
    "kk": {
        "minutes_title": "Бекітілген хаттама",
        "sig_heading": "Электрондық қолтаңба туралы мәлімет",
        "field_state": "Құжат күйі",
        "field_approval_id": "Бекіту ID",
        "field_approver": "Бекіткен",
        "field_approved_at": "Бекітілген күні",
        "field_signer": "Қол қоюшының аты-жөні",
        "field_iin": "ЖСН",
        "field_bin": "БСН",
        "field_serial": "Сертификаттың сериялық нөмірі",
        "field_valid_until": "Сертификаттың жарамдылық мерзімі",
        "field_signed_at": "Қол қойылған уақыты",
        "field_sha256": "Мазмұнның SHA-256",
        "note": (
            "Тексеру туралы ескерту: бұл PDF файлында ендірілген қолтаңба жоқ. Бөлек .cms файлы "
            "бекітілген бастапқы UTF-8 мәтінін қамтиды, сондықтан .cms файлын осы PDF арқылы тексеру "
            "сәтсіз аяқталады. CMS хэші бекітілген UTF-8 мәтінінің SHA-256 мәніне сәйкес келеді, "
            "ал RSA қолтаңбасы сертификаттың жарамдылық мерзімі ішінде тексерілді. ҚР ҰКО түбірлік "
            "сертификат тізбегі, OCSP/CRL кері қайтаруын тексеру және ГОСТ кілттері әзірге автоматты "
            "түрде тексерілмейді; заңды дәлел ретінде қолданар алдында .cms файлын бекітілген мәтінмен "
            "тексеріңіз."
        ),
        "none": "—",
    },
}


def _clean(value: str) -> str:
    return escape(_XML_BAD.sub(" ", value))


def _fmt_dt(value: datetime | None, empty: str) -> str:
    return value.isoformat(sep=" ", timespec="seconds") if value else empty


def _fmt_date(value: datetime | None, empty: str) -> str:
    return value.date().isoformat() if value else empty


def render_signed_pdf(approval: Approval, signature: ApprovalSignature, language: str = "en") -> bytes:
    """Render approved minutes followed by a dedicated Signature Information Page."""
    t = TEXT.get(language, TEXT["en"])
    empty = t["none"]

    body = ParagraphStyle("SigningBody", fontName=_PDF_FONT, fontSize=9.5, leading=14, spaceAfter=6)
    title = ParagraphStyle("SigningTitle", parent=body, fontSize=15, leading=20, spaceAfter=12)
    cell_label = ParagraphStyle("SigningLabel", fontName=_PDF_FONT, fontSize=8.5, leading=12, textColor=colors.dimgrey)
    cell_value = ParagraphStyle("SigningValue", fontName=_PDF_FONT, fontSize=8.5, leading=12)
    note_style = ParagraphStyle("SigningNote", parent=body, fontSize=8.5, leading=12.5, textColor=colors.dimgrey)

    story: list = [Paragraph(_clean(t["minutes_title"]), title)]
    for para in (approval.text or "").splitlines():
        stripped = para.strip()
        if stripped:
            story.append(Paragraph(_clean(stripped), body))
        else:
            story.append(Spacer(1, 4))

    story.append(PageBreak())
    story.append(Paragraph(_clean(t["sig_heading"]), title))

    rows = [
        (t["field_state"], approval.state or empty),
        (t["field_approval_id"], approval.id),
        (t["field_approver"], approval.approver_name or empty),
        (t["field_approved_at"], _fmt_date(approval.approved_at, empty)),
        (t["field_signer"], signature.signer_name or empty),
        (t["field_iin"], signature.signer_iin or empty),
        (t["field_bin"], signature.signer_bin or empty),
        (t["field_serial"], signature.cert_serial or empty),
        (t["field_valid_until"], _fmt_date(signature.cert_not_after, empty)),
        (t["field_signed_at"], _fmt_dt(signature.signed_at, empty)),
        (t["field_sha256"], signature.content_sha256 or empty),
    ]
    data = [[Paragraph(_clean(label), cell_label), Paragraph(_clean(value), cell_value)] for label, value in rows]
    table = Table(data, colWidths=(155, 368))
    table.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
            ]
        )
    )
    story.append(table)
    story.append(Spacer(1, 14))
    story.append(Paragraph(_clean(t["note"]), note_style))

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=36,
        bottomMargin=36,
        title=t["minutes_title"],
    )
    # The registered TrueType font maintains per-document subset state during rendering.
    with _PDF_LOCK:
        doc.build(story)
    return buffer.getvalue()
