"""Pure-Python stdlib PDF-1.4 invoice generator (zero external/native deps)."""

from __future__ import annotations

import re
from datetime import date

_PDF_CTRL_RE = re.compile(r"[\r\n\t]+")


def _escape_pdf_text(text: str) -> str:
    cleaned = _PDF_CTRL_RE.sub(" ", str(text or "")).replace("₹", "INR ")
    winansi_safe = cleaned.encode("cp1252", errors="replace").decode("cp1252")
    return winansi_safe.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _fmt_inr(paise: int) -> str:
    rupees = paise // 100
    rem = abs(paise) % 100
    return f"INR {rupees:,}.{rem:02d}"


def build_invoice_pdf_bytes(
    *,
    invoice_number: str,
    institution_name: str,
    institution_legal_name: str,
    institution_gstin: str,
    plan_name: str,
    sac_code: str,
    tax_inclusive: bool,
    gst_rate_bps: int,
    subtotal_paise: int,
    cgst_paise: int,
    sgst_paise: int,
    igst_paise: int,
    total_paise: int,
    due_date: date,
    status: str,
) -> bytes:
    """Render a deterministic, valid %PDF-1.4 invoice summary document."""
    gst_pct = gst_rate_bps / 100.0
    tax_mode = "Tax-Inclusive" if tax_inclusive else "Tax-Exclusive (GST Additional)"
    sac_display = sac_code or "PENDING CA REVIEW"
    lines = [
        f"LabOps Institutional Tax Invoice: {invoice_number}",
        f"Status: {status} | Plan: {plan_name} (All 3 Modules Bundled)",
        f"Billed Institution: {institution_name}",
        f"Legal Name: {institution_legal_name}",
        f"Institution GSTIN: {institution_gstin or 'Not Registered / Unprovided'}",
        f"SAC Code: {sac_display} | Pricing Display: {tax_mode}",
        f"Due Date: {due_date.isoformat()}",
        "---------------------------------------------------------------",
        f"Taxable Subtotal: {_fmt_inr(subtotal_paise)}",
        f"CGST ({gst_pct / 2:.2f}%): {_fmt_inr(cgst_paise)}",
        f"SGST ({gst_pct / 2:.2f}%): {_fmt_inr(sgst_paise)}",
        f"IGST ({gst_pct:.2f}%): {_fmt_inr(igst_paise)}",
        f"Total Payable: {_fmt_inr(total_paise)}",
        "---------------------------------------------------------------",
        "Note: Generated electronically by LabOps SaaS Billing Service.",
    ]

    content_commands = ["BT", "/F1 11 Tf", "50 760 Td", "18 TL"]
    for idx, line in enumerate(lines):
        escaped = _escape_pdf_text(line)
        if idx == 0:
            content_commands.append(f"({escaped}) Tj")
        else:
            content_commands.append(f"T* ({escaped}) Tj")
    content_commands.append("ET")
    stream_bytes = ("\n".join(content_commands) + "\n").encode("cp1252")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        (
            b"3 0 obj\n<< /Type /Page /Parent 2 0 R "
            b"/MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 4 0 R >> >> "
            b"/Contents 5 0 R >>\nendobj\n"
        ),
        (
            b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>\nendobj\n"
        ),
        (
            f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii")
            + stream_bytes
            + b"endstream\nendobj\n"
        ),
    ]

    pdf = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets: list[int] = [0]
    for obj in objects:
        offsets.append(len(pdf))
        pdf.extend(obj)

    xref_pos = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        pdf.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_pos}\n%%EOF\n"
        ).encode("ascii")
    )
    return bytes(pdf)
