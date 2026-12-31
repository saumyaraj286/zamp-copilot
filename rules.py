"""Validation rules. Buyer is Demo Office Pvt Ltd in Karnataka (GST state code 29)."""
import re

BUYER_STATE_CODE = "29"
TOLERANCE = 1.0  # rupees, for rounding


def _normalize_invoice_no(value):
    """Strip separators and leading zeros inside numeric segments (e.g. GOM-2026-187 == GOM/2026/0187)."""
    if not value:
        return ""
    parts = re.findall(r"[A-Z]+|\d+", str(value).upper())
    return "".join(str(int(p)) if p.isdigit() else p for p in parts)

# The single reference table: approved vendors, their POs and prior billing.
REFERENCE = [
    {"case": "1. Clean match (PO-3001)", "vendor_name": "Greenleaf Office Mart Pvt. Ltd.",
     "gstin": "29EEEEE5555E1Z5", "po_number": "PO-3001", "po_cap": 98674.20,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "GOM/2026/0187", "sample_subtotal": 86373.00, "sample_tax": 12301.20, "sample_total": 98674.00},
    {"case": "2. Rate mismatch (PO-3002)", "vendor_name": "TechNova Supplies",
     "gstin": "29AAAAA1111A1Z1", "po_number": "PO-3002", "po_cap": 382851.00,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "TN/2026/0460", "sample_subtotal": 324450.00, "sample_tax": 58401.00, "sample_total": 382851.00},
    {"case": "3. Partial / split PO (PO-3003)", "vendor_name": "Sharma Furniture Works",
     "gstin": "29BBBBB2222B1Z2", "po_number": "PO-3003", "po_cap": 902169.00,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "SFW-101", "sample_subtotal": 462780.00, "sample_tax": 83300.40, "sample_total": 546080.00},
    {"case": "4. Scanned candidate (PO-3004)", "vendor_name": "TechNova Supplies",
     "gstin": "29AAAAA1111A1Z1", "po_number": "PO-3004", "po_cap": 467492.40,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "", "sample_subtotal": 396180.00, "sample_tax": 71312.40, "sample_total": 467492.40},
    {"case": "5. Scanned candidate (PO-3005)", "vendor_name": "TechNova Supplies",
     "gstin": "29AAAAA1111A1Z1", "po_number": "PO-3005", "po_cap": 514241.64,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "", "sample_subtotal": 435798.00, "sample_tax": 78443.64, "sample_total": 514241.64},
    {"case": "6. Missing invoice number (PO-3007)", "vendor_name": "Greenleaf Office Mart Pvt. Ltd.",
     "gstin": "29EEEEE5555E1Z5", "po_number": "PO-3007", "po_cap": 98674.20,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "", "sample_subtotal": 86373.00, "sample_tax": 12301.20, "sample_total": 98674.00},
    {"case": "7. Bundled / prior billed (PO-3008)", "vendor_name": "Greenleaf Office Mart Pvt. Ltd.",
     "gstin": "29EEEEE5555E1Z5", "po_number": "PO-3008", "po_cap": 98674.20,
     "po_scan_on_file": True, "already_billed": 2160.00, "billed_invoices": ["GOM/2026/0150"],
     "sample_invoice": "GOM/2026/0199", "sample_subtotal": 84213.00, "sample_tax": 15158.34, "sample_total": 99371.00},
    {"case": "8. Wrong GST / words (PO-3009)", "vendor_name": "Greenleaf Office Mart Pvt. Ltd.",
     "gstin": "29EEEEE5555E1Z5", "po_number": "PO-3009", "po_cap": 98674.20,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "GOM/2026/0203", "sample_subtotal": 86373.00, "sample_tax": 12792.60, "sample_total": 99166.00},
]


def evaluate_invoice(invoice, history=None):
    rows, severities = [], []

    def check(rule, ok, detail, severity="HOLD_FOR_REVIEW"):
        rows.append({"rule": rule, "status": "PASS" if ok else "FAIL", "detail": detail})
        if not ok:
            severities.append(severity)

    gstin, po = invoice.get("gstin"), invoice.get("po_number")
    number = invoice.get("invoice_no")
    sub, tax, total = (invoice.get(k) for k in ("subtotal", "tax_amount", "total"))

    vendor = next((r for r in REFERENCE if r["gstin"] == gstin), None)
    check("Approved vendor", vendor is not None,
          vendor["vendor_name"] if vendor else f"GSTIN {gstin or 'not found'} is not on the approved list",
          "ESCALATE_REJECT" if gstin else "HOLD_FOR_REVIEW")

    record = next((r for r in REFERENCE if r["po_number"] == po), None)
    if record is None:
        check("PO match", False, f"PO {po or 'not found'} is not in the reference table")
    elif record["gstin"] != gstin:
        check("PO match", False, f"{po} belongs to another vendor",
              "ESCALATE_REJECT" if gstin else "HOLD_FOR_REVIEW")
    else:
        check("PO match", record["po_scan_on_file"],
              f"{po} matched" if record["po_scan_on_file"] else f"{po} exists but its scan is missing")

    round_off = invoice.get("round_off") or 0.0
    if None in (sub, tax, total):
        check("Subtotal + tax = total", False, "One or more amounts could not be read")
    else:
        diff = round(total - (sub + tax + round_off), 2)
        detail = f"Difference: ₹{diff:,.2f}"
        if invoice.get("round_off") is not None:
            detail += f" (incl. round-off ₹{round_off:,.2f})"
        check("Subtotal + tax = total", abs(diff) <= TOLERANCE, detail)

    cgst, sgst, igst = (invoice.get(k) for k in ("cgst", "sgst", "igst"))
    if not gstin:
        check("GST regime", False, "Vendor state unknown (no GSTIN)")
    elif gstin[:2] == BUYER_STATE_CODE:
        ok = bool(cgst and sgst and not igst and abs(cgst - sgst) <= TOLERANCE)
        check("GST regime", ok, "Intra-state: expects equal CGST + SGST and no IGST")
    else:
        check("GST regime", bool(igst and not cgst and not sgst), "Inter-state: expects IGST only")

    approved = [h for h in (history or []) if h.get("verdict") == "AUTO_APPROVE"]
    norm_no = _normalize_invoice_no(number)
    approved_match = next(
        (h for h in approved
         if h.get("gstin") == gstin and _normalize_invoice_no(h.get("invoice_no")) == norm_no),
        None,
    )
    ref_match = next(
        (b for b in (vendor["billed_invoices"] if vendor else [])
         if _normalize_invoice_no(b) == norm_no),
        None,
    )
    duplicate = bool(norm_no) and (approved_match is not None or ref_match is not None)
    if duplicate:
        matched_ref = approved_match.get("invoice_no") if approved_match else ref_match
        dup_detail = (
            f"Already billed (matches {matched_ref})"
            if matched_ref and matched_ref != number
            else "Already billed"
        )
    else:
        dup_detail = number or "Invoice number not found"
    check("Duplicate invoice", bool(norm_no) and not duplicate, dup_detail,
          "ESCALATE_REJECT" if duplicate else "HOLD_FOR_REVIEW")

    if record and total is not None:
        billed = record["already_billed"] + sum(
            h.get("total") or 0 for h in approved if h.get("po_number") == po)
        running = billed + total
        overage = round(running - record["po_cap"], 2)
        detail = f"₹{running:,.2f} billed against a cap of ₹{record['po_cap']:,.2f}"
        if overage > TOLERANCE:
            detail += f" (exceeds cap by ₹{overage:,.2f})"
        check("PO cap (split billing)", running <= record["po_cap"] + TOLERANCE,
              detail, "HOLD_FOR_REVIEW")
    else:
        check("PO cap (split billing)", False, "Cannot check without a known PO and total")

    confidence = invoice.get("confidence_pct", 0)
    check("Extraction confidence", confidence >= 80, f"{confidence}% (minimum 80%)")

    if "ESCALATE_REJECT" in severities:
        verdict = "ESCALATE_REJECT"
    else:
        verdict = "HOLD_FOR_REVIEW" if severities else "AUTO_APPROVE"
    notes = [f"{r['rule']}: {r['detail']}" for r in rows if r["status"] == "FAIL"] or ["All checks passed."]
    ext_errors = invoice.get("extraction_errors") or []
    if invoice.get("extraction_status") not in ("OK", "PARTIAL"):
        notes.insert(0, f"Extraction status: {invoice.get('extraction_status')}. Review the file manually.")
    for err in ext_errors:
        notes.append(f"Extraction error: {err}")
    return {"verdict": verdict, "rule_rows": rows, "audit_notes": notes}
