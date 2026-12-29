# ruff: noqa: RUF001, RUF002
"""Справка об исполнении поручений: a period report of issued поручения and how they ended.

DOCX and PDF exports share the same report text and table.
"""

from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Lock
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import LongTable, Paragraph, SimpleDocTemplate, Spacer, TableStyle
from sqlalchemy.orm import Session

from . import approvals, ledger

KIND = "poruchenie"
DONE = "done"
OPEN = ledger.OPEN_STATUSES[KIND]
_PDF_FONT = "SaidkeepDejaVuSans"
_PDF_LOCK = Lock()
pdfmetrics.registerFont(TTFont(_PDF_FONT, str(Path(__file__).with_name("fonts") / "DejaVuSans.ttf")))

TEXT = {
    "en": {
        "title": "Execution report",
        "semiannual": "Semi-annual execution report",
        "draft": approvals.DRAFT_LABEL,
        "period": "Period",
        "summary": "Issued: {total}. Done: {done}. Open: {open}. Overdue: {overdue}. Execution rate: {rate}%.",
        "head": ("№", "Instruction", "Owner", "Due", "Status"),
        "none": "unassigned",
        "status": {
            "open": "Open",
            "in_progress": "In progress",
            "blocked": "Blocked",
            "done": "Done",
            "cancelled": "Cancelled",
        },
    },
    "ru": {
        "title": "Справка об исполнении поручений",
        "semiannual": "Полугодовая справка об исполнении поручений",
        "draft": "Подготовлено ИИ. Не утверждено. Проверьте перед использованием.",
        "period": "Период",
        "summary": "Выдано: {total}. Исполнено: {done}. В работе: {open}. Просрочено: {overdue}. Исполнение: {rate}%.",
        "head": ("№", "Поручение", "Ответственный", "Срок", "Статус"),
        "none": "не назначен",
        "status": {
            "open": "Открыто",
            "in_progress": "В работе",
            "blocked": "Заблокировано",
            "done": "Исполнено",
            "cancelled": "Отменено",
        },
    },
    "kk": {
        "title": "Тапсырмалардың орындалуы туралы анықтама",
        "semiannual": "Тапсырмалардың орындалуы туралы жартыжылдық анықтама",
        "draft": "ЖИ көмегімен әзірленген. Бекітілмеген. Қолданар алдында тексеріңіз.",
        "period": "Кезең",
        "summary": "Берілді: {total}. Орындалды: {done}. Орындалуда: {open}. Мерзімі өтті: {overdue}. Орындалу: {rate}%.",
        "head": ("№", "Тапсырма", "Жауапты", "Мерзімі", "Күйі"),
        "none": "тағайындалмаған",
        "status": {
            "open": "Ашық",
            "in_progress": "Орындалуда",
            "blocked": "Бұғатталған",
            "done": "Орындалды",
            "cancelled": "Күші жойылды",
        },
    },
}


@dataclass(frozen=True)
class ExecutionReport:
    start: datetime
    end: datetime
    rows: tuple[ledger.RecordView, ...]
    semiannual: bool = False

    @property
    def done(self) -> int:
        return sum(r.status == DONE for r in self.rows)

    @property
    def overdue(self) -> int:
        return sum(r.overdue for r in self.rows)

    @property
    def open(self) -> int:
        return sum(r.status in OPEN for r in self.rows)

    @property
    def rate(self) -> int:
        # done / everything issued or due in the period, as of now (not at period end)
        return round(100 * self.done / len(self.rows)) if self.rows else 0


def _in_period(value: str | None, start: datetime, end: datetime) -> bool:
    if not value:
        return False
    parsed = datetime.fromisoformat(value)
    parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return start <= parsed < end


def build_report(
    db: Session, org_id: str, start: datetime, end: datetime, *, meeting_id: str | None = None
) -> ExecutionReport:
    """Поручения created or falling due in [start, end). Always an AI draft: no report approval flow exists yet."""
    if end <= start:
        raise ledger.LedgerError("The report period must end after it starts")
    # shortcut: the ledger cap applies before period filtering, push the date window into the ledger query for larger organizations.
    records = ledger.list_records(db, org_id, kinds=(KIND,), meeting_id=meeting_id, limit=ledger.MAX_LIMIT)
    if len(records) >= ledger.MAX_LIMIT:
        raise ledger.LedgerError("Too many records to report on reliably; narrow the report to one meeting")
    rows = tuple(r for r in records if _in_period(r.created_at, start, end) or _in_period(r.due_date, start, end))
    ordered = tuple(sorted(rows, key=lambda r: (r.due_date or "9999", r.created_at or "")))
    return ExecutionReport(start, end, ordered)


def build_semiannual_report(
    db: Session, org_id: str, year: int, half: int, *, meeting_id: str | None = None
) -> ExecutionReport:
    """Build a UTC calendar half-year, with an exclusive upper bound."""
    if not 1 <= year <= 9998 or half not in (1, 2):
        raise ledger.LedgerError("Supply a year from 1 to 9998 and a half of 1 or 2")
    start = datetime(year, 1 if half == 1 else 7, 1, tzinfo=UTC)
    end = datetime(year, 7, 1, tzinfo=UTC) if half == 1 else datetime(year + 1, 1, 1, tzinfo=UTC)
    return replace(build_report(db, org_id, start, end, meeting_id=meeting_id), semiannual=True)


def _lines(report: ExecutionReport, language: str) -> tuple[list[str], list[tuple[str, ...]]]:
    t = TEXT[language]
    # shortcut: all generated reports are drafts, use versioned report approvals before issuing an approved copy.
    head = [
        t["semiannual"] if report.semiannual else t["title"],
        t["draft"] if report.semiannual else approvals.DRAFT_LABEL,
        f"{t['period']}: {report.start.date().isoformat()} – {(report.end - timedelta(days=1)).date().isoformat()}",
        t["summary"].format(
            total=len(report.rows),
            done=report.done,
            open=report.open,
            overdue=report.overdue,
            rate=report.rate,
        ),
    ]
    table = [t["head"]]
    for i, r in enumerate(report.rows, 1):
        status = t["status"].get(r.status, r.status) if report.semiannual else r.status
        table.append((str(i), r.text, r.owner_name or t["none"], (r.due_date or "")[:10], status))
    return [h for h in head if h], table


def render_markdown(report: ExecutionReport, language: str = "en") -> str:
    head, table = _lines(report, language)
    out = [f"# {head[0]}", "", *[f"{h}\n" for h in head[1:]]]
    out.append("| " + " | ".join(table[0]) + " |")
    out.append("|" + "---|" * len(table[0]))
    out.extend("| " + " | ".join(c.replace("|", "\\|").replace("\n", " ") for c in row) + " |" for row in table[1:])
    return "\n".join(out) + "\n"


_XML_BAD = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _para(text: str, bold: bool = False) -> str:
    run = f'<w:r>{"<w:rPr><w:b/></w:rPr>" if bold else ""}<w:t xml:space="preserve">{escape(_XML_BAD.sub(" ", text))}</w:t></w:r>'
    return f"<w:p>{run}</w:p>"


def _row(cells: tuple[str, ...], bold: bool = False) -> str:
    return "<w:tr>" + "".join(f"<w:tc>{_para(c, bold)}</w:tc>" for c in cells) + "</w:tr>"


def render_docx(report: ExecutionReport, language: str = "en") -> bytes:
    head, table = _lines(report, language)
    body = _para(head[0], bold=True) + "".join(_para(h) for h in head[1:])
    borders = "".join(
        f'<w:{s} w:val="single" w:sz="4"/>' for s in ("top", "left", "bottom", "right", "insideH", "insideV")
    )
    body += f"<w:tbl><w:tblPr><w:tblBorders>{borders}</w:tblBorders></w:tblPr>"
    body += "<w:tblGrid>" + '<w:gridCol w:w="1800"/>' * len(table[0]) + "</w:tblGrid>"
    body += _row(table[0], True) + "".join(_row(r) for r in table[1:]) + "</w:tbl>"
    ns = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    document = (
        f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document {ns}><w:body>{body}</w:body></w:document>'
    )
    types = (
        '<?xml version="1.0" encoding="UTF-8"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>'
        "</Types>"
    )
    rels = (
        '<?xml version="1.0" encoding="UTF-8"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document)
    return buffer.getvalue()


def render_pdf(report: ExecutionReport, language: str = "en") -> bytes:
    head, table = _lines(report, language)
    body = ParagraphStyle("ReportBody", fontName=_PDF_FONT, fontSize=9, leading=13)
    title = ParagraphStyle("ReportTitle", parent=body, fontSize=15, leading=20, spaceAfter=8)
    cells = [[Paragraph(escape(_XML_BAD.sub(" ", cell)), body) for cell in row] for row in table]
    layout = LongTable(cells, colWidths=(34, 204, 110, 75, 88), repeatRows=1, splitInRow=1)
    layout.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("BACKGROUND", (0, 0), (-1, 0), colors.whitesmoke),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.lightgrey),
            ]
        )
    )
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=36, rightMargin=36, topMargin=36, bottomMargin=36, title=head[0]
    )
    story = [
        Paragraph(escape(head[0]), title),
        *(Paragraph(escape(line), body) for line in head[1:]),
        Spacer(1, 10),
        layout,
    ]
    # The registered TrueType font maintains per-document subset state during rendering.
    with _PDF_LOCK:
        doc.build(story)
    return buffer.getvalue()
