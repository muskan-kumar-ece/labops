"""CSV formula neutralization (CWE-1236) & stdlib CSV/PDF/ZIP archive writers."""

from __future__ import annotations

import csv
import io
import json
import re
import zipfile
from typing import Any

_FORMULA_PREFIXES: tuple[str, ...] = ("=", "+", "-", "@", "\t", "\r", "\n")
_WS_RE = re.compile(r"[\r\n\t]+")


def sanitize_csv_cell(value: Any) -> str:
    """Neutralize spreadsheet formula triggers on exported CSV cells (CWE-1236)."""
    if value is None:
        return ""
    raw = str(value)
    if not raw:
        return ""
    stripped = raw.lstrip()
    if (
        raw[0] in _FORMULA_PREFIXES
        or stripped[:1] in _FORMULA_PREFIXES
        or any(line.lstrip()[:1] in _FORMULA_PREFIXES for line in raw.splitlines()[1:])
    ):
        return f"'{raw}"
    return raw


def render_csv_bytes(headers: list[str], rows: list[list[Any]]) -> bytes:
    """Serialize sanitized UTF-8 CSV rows without unsafe spreadsheet formulas."""
    buf = io.StringIO()
    writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL)
    writer.writerow([sanitize_csv_cell(h) for h in headers])
    for row in rows:
        writer.writerow([sanitize_csv_cell(col) for col in row])
    return buf.getvalue().encode("utf-8")


def _escape_pdf_text(text: str) -> str:
    normalized = _WS_RE.sub(" ", text).replace("\u20b9", "INR ")
    win_ansi = normalized.encode("cp1252", errors="replace").decode("cp1252")
    return win_ansi.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def render_summary_pdf_bytes(*, title: str, lines: list[str]) -> bytes:
    """Render stdlib multi-page %PDF-1.4 summary report with WinAnsiEncoding safely."""
    lines_per_page = 34
    all_lines = list(lines) or ["No records matched export criteria."]
    chunks = [
        all_lines[idx : idx + lines_per_page]
        for idx in range(0, len(all_lines), lines_per_page)
    ]
    total_pages = len(chunks)
    page_obj_ids = [4 + 2 * i for i in range(total_pages)]
    kids_ref = " ".join(f"{pid} 0 R" for pid in page_obj_ids)

    objects: list[bytes] = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        (
            f"2 0 obj\n<< /Type /Pages /Kids [{kids_ref}] /Count {total_pages} >>\n"
            "endobj\n"
        ).encode("ascii"),
        (
            b"3 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica "
            b"/Encoding /WinAnsiEncoding >>\nendobj\n"
        ),
    ]

    for page_idx, page_lines in enumerate(chunks):
        page_num = page_idx + 1
        page_id = page_obj_ids[page_idx]
        content_id = page_id + 1
        header = (
            title if total_pages == 1 else f"{title} (Page {page_num}/{total_pages})"
        )
        render_rows = [header, "-" * 64, *page_lines]
        commands = ["BT", "/F1 10 Tf", "50 760 Td", "16 TL"]
        for row_idx, row in enumerate(render_rows):
            esc = _escape_pdf_text(row)
            commands.append(f"({esc}) Tj" if row_idx == 0 else f"T* ({esc}) Tj")
        commands.append("ET")
        stream_bytes = ("\n".join(commands) + "\n").encode("cp1252", errors="replace")

        objects.append(
            (
                f"{page_id} 0 obj\n<< /Type /Page /Parent 2 0 R "
                f"/MediaBox [0 0 612 792] /Resources << /Font << /F1 3 0 R >> >> "
                f"/Contents {content_id} 0 R >>\nendobj\n"
            ).encode("ascii")
        )
        objects.append(
            f"{content_id} 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode(
                "ascii"
            )
            + stream_bytes
            + b"endstream\nendobj\n"
        )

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


def render_zip_json_archive(datasets: dict[str, Any]) -> bytes:
    """Bundle multiple sanitized JSON datasets inside a compressed ZIP archive."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, payload in datasets.items():
            clean_name = name.strip("/").replace("..", "")
            encoded = json.dumps(payload, indent=2, default=str).encode("utf-8")
            zf.writestr(f"{clean_name}.json", encoded)
    return out.getvalue()
