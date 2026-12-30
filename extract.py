"""Invoice text extraction. extract_invoice() never raises."""
import io
import re

GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
KEY_FIELDS = ("vendor_name", "gstin", "invoice_no", "po_number", "subtotal", "tax_amount", "total")


def _pdf_text(data):
    try:
        from pypdf import PdfReader
        text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)
        if text.strip():
            return text
    except Exception:
        pass
    try:
        import pdfplumber
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            return "\n".join(p.extract_text() or "" for p in pdf.pages)
    except Exception:
        return ""


def _amount(text, label, exclude=None):
    """Last number on the last line matching label (percentages ignored)."""
    found = None
    for line in text.splitlines():
        if not re.search(label, line, re.I) or (exclude and re.search(exclude, line, re.I)):
            continue
        nums = re.findall(r"\d[\d,]*(?:\.\d+)?", re.sub(r"\d+(?:\.\d+)?\s*%", "", line))
        if nums:
            found = float(nums[-1].replace(",", ""))
    return found


def _ref(text, pattern):
    for m in re.finditer(pattern, text, re.I):
        value = m.group(1).rstrip(".,;")
        if any(c.isdigit() for c in value):
            return value.upper()
    return None


def _vendor(text):
    m = re.search(r"(?:vendor|supplier|seller)(?: name)?\s*[:\-]\s*(.+)", text, re.I)
    if m:
        return m.group(1).strip()
    for line in text.splitlines():
        if line.strip() and not re.search(r"invoice|gstin|bill to", line, re.I):
            return line.strip()
    return None


def extract_invoice(file_bytes, filename):
    result = dict.fromkeys(KEY_FIELDS)
    result.update(cgst=None, sgst=None, igst=None, confidence_pct=0,
                  extraction_status="ERROR", raw_snippet="")
    try:
        name = (filename or "").lower()
        is_image = name.endswith((".png", ".jpg", ".jpeg"))
        if name.endswith(".pdf"):
            text = _pdf_text(file_bytes)
        elif is_image:
            try:
                from PIL import Image
                import pytesseract
                text = pytesseract.image_to_string(Image.open(io.BytesIO(file_bytes)), timeout=30)
            except Exception as exc:
                result.update(extraction_status="OCR_UNAVAILABLE", raw_snippet=str(exc)[:300])
                return result
        else:
            result["extraction_status"] = "UNSUPPORTED"
            return result

        if not text.strip():
            result["extraction_status"] = "NO_TEXT"
            return result

        gstin = GSTIN_RE.search(text.upper())
        taxes = {k: _amount(text, rf"\b{k}\b") for k in ("cgst", "sgst", "igst")}
        parts = [v for v in taxes.values() if v is not None]
        result.update(
            taxes,
            vendor_name=_vendor(text),
            gstin=gstin.group() if gstin else None,
            invoice_no=_ref(text, r"\binvoice\s*(?:no\b\.?|number|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]*)"),
            po_number=_ref(text, r"\b(?:P\.?O\.?|purchase order)(?![A-Z\-/])\s*(?:no\b\.?|number|#)?\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]*)")
            or _ref(text, r"\b(PO[\-/]\d+)\b"),
            subtotal=_amount(text, r"sub[\s\-]*total|taxable (?:value|amount)"),
            tax_amount=round(sum(parts), 2) if parts else _amount(text, r"(?:total tax|tax amount|gst amount)"),
            total=_amount(text, r"grand total|invoice total|total amount|amount payable|^\s*total\b",
                          exclude=r"sub[\s\-]*total|total (?:tax|gst)|(?:tax|gst) total"),
            raw_snippet=text[:600],
        )
        found = sum(result[k] is not None for k in KEY_FIELDS)
        result["confidence_pct"] = round(100 * found / len(KEY_FIELDS) * (0.9 if is_image else 1))
        result["extraction_status"] = "OK" if found == len(KEY_FIELDS) else "PARTIAL"
    except Exception as exc:
        result["raw_snippet"] = f"Extraction error: {exc}"[:300]
    return result
