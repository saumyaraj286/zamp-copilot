"""Invoice text extraction. extract_invoice() never raises."""
import io
import os
import re

GSTIN_RE = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]\b")
KEY_FIELDS = ("vendor_name", "gstin", "invoice_no", "po_number", "subtotal", "tax_amount", "total")

# Signed amount token: allows leading -/+ directly attached to digits (so "CGST - 100" stays positive)
# or parenthesized negatives like "(0.40)".
_AMOUNT_TOKEN = r"(?<![A-Za-z0-9/])([−\-+]?\d[\d,]*(?:\.\d+)?|\(\s*\d[\d,]*(?:\.\d+)?\s*\))"
_AMOUNT_RE = re.compile(_AMOUNT_TOKEN)
_ONLY_AMOUNT_RE = re.compile(
    r"^\s*(?:INR|Rs\.?|₹)?\s*([−\-+]?\d[\d,]*(?:\.\d+)?|\(\s*\d[\d,]*(?:\.\d+)?\s*\))\s*(?:Cr|Dr)?\s*$",
    re.I,
)
_DATE_RE = re.compile(r"\b\d{1,2}[-/]\d{1,2}[-/]\d{2,4}\b")


def _extract_with_pymupdf(data):
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    with fitz.open(stream=data, filetype="pdf") as doc:
        return "\n".join(page.get_text("text") or "" for page in doc)


def _extract_with_pdfplumber(data):
    import pdfplumber
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        return "\n".join(page.extract_text() or "" for page in pdf.pages)


def _extract_with_pypdf(data):
    from pypdf import PdfReader
    return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages)


def _ocr_pdf(data):
    try:
        import pymupdf as fitz
    except ImportError:
        import fitz
    from PIL import Image
    import pytesseract
    pages = []
    with fitz.open(stream=data, filetype="pdf") as doc:
        for page in doc:
            pix = page.get_pixmap(dpi=200)
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            pages.append(pytesseract.image_to_string(img, timeout=30) or "")
    return "\n".join(pages)


def _gemini_vision_extract(data, mime_type="application/pdf"):
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY / GOOGLE_API_KEY not set")
    from google import genai
    from google.genai import types
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    client = genai.Client(api_key=api_key)
    response = client.models.generate_content(
        model=model,
        contents=[
            types.Part.from_bytes(data=data, mime_type=mime_type),
            "Transcribe all text from this invoice verbatim, preserving lines and numbers exactly. Do not add commentary.",
        ],
    )
    return response.text or ""


def _pdf_text(data):
    """Return (text, method, text_errors, fallback_errors, any_text_ok)."""
    text_errors = []
    fallback_errors = []
    any_text_ok = False

    for method, fn in (
        ("pymupdf", _extract_with_pymupdf),
        ("pdfplumber", _extract_with_pdfplumber),
        ("pypdf", _extract_with_pypdf),
    ):
        try:
            text = fn(data)
            any_text_ok = True
            if text and text.strip():
                return text, method, text_errors, fallback_errors, any_text_ok
        except Exception as exc:
            text_errors.append(f"{method}: {type(exc).__name__}: {exc}")

    # Fall back to OCR / Gemini Vision only when selectable text is truly empty.
    for method, fn in (
        ("ocr", _ocr_pdf),
        ("gemini_vision", lambda b: _gemini_vision_extract(b, "application/pdf")),
    ):
        try:
            text = fn(data)
            if text and text.strip():
                return text, method, text_errors, fallback_errors, any_text_ok
        except Exception as exc:
            fallback_errors.append(f"{method}: {type(exc).__name__}: {exc}")

    return "", None, text_errors, fallback_errors, any_text_ok


def _parse_number(token):
    t = token.strip().replace("\u2212", "-").replace(",", "")
    if t.startswith("(") and t.endswith(")"):
        return -float(t[1:-1].strip())
    return float(t)


def _amount(text, label, exclude=None):
    """Last amount matching label (same line or next line). Percentages ignored; signs preserved."""
    lines = text.splitlines()
    found = None
    for i, line in enumerate(lines):
        if not re.search(label, line, re.I) or (exclude and re.search(exclude, line, re.I)):
            continue
        cleaned = re.sub(r"\d+(?:\.\d+)?\s*%", "", line)
        nums = _AMOUNT_RE.findall(cleaned)
        if nums:
            found = _parse_number(nums[-1])
            continue
        # Handle layouts (like PyMuPDF default reading order) where the value is on the next line.
        for j in range(i + 1, min(i + 3, len(lines))):
            nxt = lines[j].strip()
            if not nxt:
                continue
            m = _ONLY_AMOUNT_RE.match(nxt)
            if m:
                found = _parse_number(m.group(1))
            break
    return found


def _round_off(text):
    """Extract round-off amount preserving sign (including 'Less round off 0.40')."""
    lines = text.splitlines()
    found = None
    label = r"round[\s\-]*off|rounding"
    for i, line in enumerate(lines):
        if not re.search(label, line, re.I):
            continue
        val = None
        cleaned = re.sub(r"\d+(?:\.\d+)?\s*%", "", line)
        nums = _AMOUNT_RE.findall(cleaned)
        if nums:
            val = _parse_number(nums[-1])
        else:
            for j in range(i + 1, min(i + 3, len(lines))):
                nxt = lines[j].strip()
                if not nxt:
                    continue
                m = _ONLY_AMOUNT_RE.match(nxt)
                if m:
                    val = _parse_number(m.group(1))
                break
        if val is not None:
            if val > 0 and re.search(r"\bless\b", line, re.I):
                val = -val
            found = val
    return found


def _ref(text, pattern):
    for m in re.finditer(pattern, text, re.I):
        value = m.group(1).rstrip(".,;")
        if any(c.isdigit() for c in value):
            return value.upper()
    return None


def _invoice_no(text):
    found = _ref(text, r"\binvoice\s*(?:no\b\.?|number|#)\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]*)")
    if found:
        return found
    # Handle column-aligned headers like:
    # "Bill To Place of Supply Invoice No Dated"
    # "Demo Office Pvt Ltd Karnataka (29) SFW-101 05-12-2026"
    lines = text.splitlines()
    for i, line in enumerate(lines[:-1]):
        if re.search(r"\binvoice\s*(?:no\b\.?|number|#)\b", line, re.I):
            nxt = lines[i + 1]
            m = re.search(r"([A-Z0-9][A-Z0-9/\-]*)\s+" + _DATE_RE.pattern, nxt, re.I)
            if m and any(c.isdigit() for c in m.group(1)):
                return m.group(1).upper().rstrip(".,;")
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
    result.update(
        cgst=None,
        sgst=None,
        igst=None,
        gross_total=None,
        discount=None,
        round_off=None,
        confidence_pct=0,
        extraction_status="ERROR",
        extraction_method=None,
        extraction_errors=[],
        raw_snippet="",
    )
    try:
        name = (filename or "").lower()
        is_image = name.endswith((".png", ".jpg", ".jpeg"))
        is_ocr = is_image
        if name.endswith(".pdf"):
            text, method, text_errors, fallback_errors, any_text_ok = _pdf_text(file_bytes)
            result["extraction_method"] = method
            result["extraction_errors"] = text_errors + fallback_errors
            is_ocr = method in ("ocr", "gemini_vision")
            if not text.strip():
                if not any_text_ok:
                    result["extraction_status"] = "ERROR"
                    result["raw_snippet"] = "PDF extraction errors:\n" + "\n".join(result["extraction_errors"])
                else:
                    result["extraction_status"] = "NO_TEXT"
                    msg = "No selectable text found in PDF."
                    if result["extraction_errors"]:
                        msg += "\nExtraction/fallback errors:\n" + "\n".join(result["extraction_errors"])
                    result["raw_snippet"] = msg
                return result
        elif is_image:
            text = ""
            errors = []
            try:
                from PIL import Image
                import pytesseract
                text = pytesseract.image_to_string(Image.open(io.BytesIO(file_bytes)), timeout=30)
                result["extraction_method"] = "ocr"
            except Exception as exc:
                errors.append(f"ocr: {type(exc).__name__}: {exc}")
                try:
                    mime = "image/png" if name.endswith(".png") else "image/jpeg"
                    text = _gemini_vision_extract(file_bytes, mime_type=mime)
                    result["extraction_method"] = "gemini_vision"
                except Exception as vexc:
                    errors.append(f"gemini_vision: {type(vexc).__name__}: {vexc}")
                    result["extraction_errors"] = errors
                    result["extraction_status"] = "OCR_UNAVAILABLE"
                    result["raw_snippet"] = "\n".join(errors)[:1000]
                    return result
            result["extraction_errors"] = errors
        else:
            result["extraction_status"] = "UNSUPPORTED"
            return result

        if not text.strip():
            result["extraction_status"] = "NO_TEXT"
            result["raw_snippet"] = "\n".join(result["extraction_errors"])[:1000]
            return result

        gstin = GSTIN_RE.search(text.upper())
        taxes = {
            k: _amount(
                text,
                rf"\b{k}\b",
                exclude=r"cgst\s*\+\s*sgst|sgst\s*\+\s*cgst|igst\s*\+",
            )
            for k in ("cgst", "sgst", "igst")
        }
        parts = [v for v in taxes.values() if v is not None]

        gross_total = _amount(text, r"\bgross\s*total\b")
        raw_discount = _amount(text, r"\b(?:less\s*)?discount\b", exclude=r"after\s*discount")
        discount = abs(raw_discount) if raw_discount is not None else None
        subtotal = _amount(text, r"\btaxable\s*(?:value|amount)\b|\bsub[\s\-]*total\b")
        if subtotal is None and gross_total is not None:
            subtotal = round(gross_total - (discount or 0.0), 2)
        round_off = _round_off(text)
        total = _amount(
            text,
            r"\bgrand\s*total\b|\binvoice\s*total\b|\btotal\s*amount\b|\bamount\s*payable\b|"
            r"\bnet\s*(?:total|payable|amount)\b|^\s*total(?:\s*\([^)]*\))?(?:\s*inr|\s*rs\.?)?\s*[:\-]?",
            exclude=r"sub[\s\-]*total|gross\s*total|total\s*(?:tax|gst)|(?:tax|gst)\s*total|"
            r"before\s*tax|total\s*(?:qty|quantity|items)",
        )

        result.update(
            taxes,
            vendor_name=_vendor(text),
            gstin=gstin.group() if gstin else None,
            invoice_no=_invoice_no(text),
            po_number=_ref(
                text,
                r"\b(?:P\.?O\.?|purchase order)(?![A-Z\-/])\s*(?:no\b\.?|number|#)?\s*[:#\-]?\s*([A-Z0-9][A-Z0-9/\-]*)",
            )
            or _ref(text, r"\b(PO[\-/]\d+)\b"),
            gross_total=gross_total,
            discount=discount,
            subtotal=subtotal,
            tax_amount=round(sum(parts), 2)
            if parts
            else _amount(text, r"(?:total\s*tax|tax\s*amount|gst\s*amount)"),
            round_off=round_off,
            total=total,
            raw_snippet=text[:4000],
        )
        found = sum(result[k] is not None for k in KEY_FIELDS)
        result["confidence_pct"] = round(100 * found / len(KEY_FIELDS) * (0.9 if is_ocr else 1))
        result["extraction_status"] = "OK" if found == len(KEY_FIELDS) else "PARTIAL"
    except Exception as exc:
        err = f"Extraction error: {type(exc).__name__}: {exc}"
        result["extraction_errors"].append(err)
        result["raw_snippet"] = err[:1000]
    return result
