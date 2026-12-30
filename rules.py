"""Validation rules. Buyer is in Maharashtra (GST state code 27)."""
BUYER_STATE_CODE = "27"
TOLERANCE = 1.0  # rupees, for rounding

# The single reference table: approved vendors, their POs and prior billing.
REFERENCE = [
    {"case": "1. Clean match", "vendor_name": "Sahyadri Office Supplies Pvt Ltd",
     "gstin": "27AABCS1234F1Z5", "po_number": "PO-1001", "po_cap": 118000,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "SOS/001", "sample_subtotal": 100000, "sample_tax": 18000, "sample_total": 118000},
    {"case": "2. Missing PO scan", "vendor_name": "Deccan Lab Instruments LLP",
     "gstin": "27AAFFD5678K1Z2", "po_number": "PO-1002", "po_cap": 59000,
     "po_scan_on_file": False, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "DLI/014", "sample_subtotal": 50000, "sample_tax": 9000, "sample_total": 59000},
    {"case": "3. Tax/total mismatch", "vendor_name": "Cauvery Tech Services",
     "gstin": "29AACCC9012M1Z8", "po_number": "PO-1003", "po_cap": 250000,
     "po_scan_on_file": True, "already_billed": 0, "billed_invoices": [],
     "sample_invoice": "CTS/207", "sample_subtotal": 200000, "sample_tax": 36000, "sample_total": 246000},
    {"case": "4. Duplicate / split PO", "vendor_name": "Konkan Packaging Co",
     "gstin": "27AAGCK3456P1Z9", "po_number": "PO-1004", "po_cap": 100000,
     "po_scan_on_file": True, "already_billed": 70800, "billed_invoices": ["KPC/088"],
     "sample_invoice": "KPC/089", "sample_subtotal": 50000, "sample_tax": 9000, "sample_total": 59000},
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

    if None in (sub, tax, total):
        check("Subtotal + tax = total", False, "One or more amounts could not be read")
    else:
        diff = round(total - sub - tax, 2)
        check("Subtotal + tax = total", abs(diff) <= TOLERANCE, f"Difference: ₹{diff:,.2f}")

    cgst, sgst, igst = (invoice.get(k) for k in ("cgst", "sgst", "igst"))
    if not gstin:
        check("GST regime", False, "Vendor state unknown (no GSTIN)")
    elif gstin[:2] == BUYER_STATE_CODE:
        ok = bool(cgst and sgst and not igst and abs(cgst - sgst) <= TOLERANCE)
        check("GST regime", ok, "Intra-state: expects equal CGST + SGST and no IGST")
    else:
        check("GST regime", bool(igst and not cgst and not sgst), "Inter-state: expects IGST only")

    approved = [h for h in (history or []) if h.get("verdict") == "AUTO_APPROVE"]
    duplicate = bool(number) and (
        any(h.get("gstin") == gstin and h.get("invoice_no") == number for h in approved)
        or bool(vendor and number in vendor["billed_invoices"]))
    check("Duplicate invoice", bool(number) and not duplicate,
          "Already billed" if duplicate else (number or "Invoice number not found"),
          "ESCALATE_REJECT" if duplicate else "HOLD_FOR_REVIEW")

    if record and total is not None:
        billed = record["already_billed"] + sum(
            h.get("total") or 0 for h in approved if h.get("po_number") == po)
        running = billed + total
        check("PO cap (split billing)", running <= record["po_cap"] + TOLERANCE,
              f"₹{running:,.2f} billed against a cap of ₹{record['po_cap']:,.2f}", "ESCALATE_REJECT")
    else:
        check("PO cap (split billing)", False, "Cannot check without a known PO and total")

    confidence = invoice.get("confidence_pct", 0)
    check("Extraction confidence", confidence >= 80, f"{confidence}% (minimum 80%)")

    if "ESCALATE_REJECT" in severities:
        verdict = "ESCALATE_REJECT"
    else:
        verdict = "HOLD_FOR_REVIEW" if severities else "AUTO_APPROVE"
    notes = [f"{r['rule']}: {r['detail']}" for r in rows if r["status"] == "FAIL"] or ["All checks passed."]
    if invoice.get("extraction_status") not in ("OK", "PARTIAL"):
        notes.insert(0, f"Extraction status: {invoice.get('extraction_status')}. Review the file manually.")
    return {"verdict": verdict, "rule_rows": rows, "audit_notes": notes}
