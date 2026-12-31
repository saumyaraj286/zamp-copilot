import csv
import hashlib
import io
import json
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from extract import extract_invoice
from rules import REFERENCE, evaluate_invoice

HISTORY = Path(__file__).with_name("history.json")

st.set_page_config(page_title="Zamp PS-1 · Invoice Copilot", page_icon="🧾", layout="wide")


def load_history():
    try:
        data = json.loads(HISTORY.read_text(encoding="utf-8"))
        return [h for h in data if isinstance(h, dict)] if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except (OSError, ValueError):
        st.warning("history.json is unreadable. It was set aside as history.bad.json.")
        try:
            HISTORY.replace(HISTORY.with_name("history.bad.json"))
        except OSError:
            pass
        return []


def save_history(items):
    try:
        tmp = HISTORY.with_suffix(".tmp")
        tmp.write_text(json.dumps(items, indent=2), encoding="utf-8")
        tmp.replace(HISTORY)
    except OSError as exc:
        st.error(f"Could not save history: {exc}")


def to_csv(records):
    flat = [{k: (" | ".join(v) if k in ("audit_notes", "extraction_errors") and isinstance(v, list) else v)
             for k, v in r.items() if k not in ("rule_rows", "raw_snippet")} for r in records]
    buf = io.StringIO()
    if flat:
        writer = csv.DictWriter(buf, fieldnames=list(flat[0]), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(flat)
    return buf.getvalue()


def downloads(records, payload, stem):
    left, right = st.columns(2)
    left.download_button("Download JSON", json.dumps(payload, indent=2), f"{stem}.json",
                         "application/json", key=f"{stem}-json")
    right.download_button("Download CSV", to_csv(records), f"{stem}.csv",
                          "text/csv", key=f"{stem}-csv")


def money(value):
    return "Not found" if value is None else f"₹{value:,.2f}"


def draft_followup_email(record):
    """Build a concise follow-up email for held or rejected invoices."""
    vendor = record.get("vendor_name") or "Vendor Team"
    invoice_no = record.get("invoice_no") or "Not found"
    po_number = record.get("po_number") or "Not found"
    status_label = "on hold for review" if record.get("verdict") == "HOLD_FOR_REVIEW" else "unable to be approved"
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    issues = "\n".join(f"- {r['rule']}: {r['detail']}" for r in failed) or "- Manual verification required."
    return (
        f"Subject: Action Required — Invoice {invoice_no} (PO: {po_number})\n\n"
        f"Dear {vendor},\n\n"
        f"Thank you for submitting invoice {invoice_no} (PO: {po_number}, Total: {money(record.get('total'))}). "
        f"Our automated review has placed this invoice {status_label} due to the following issue(s):\n\n"
        f"{issues}\n\n"
        f"Please review and share a corrected invoice or supporting clarification so we can proceed with processing.\n\n"
        f"Best regards,\n"
        f"Accounts Payable\n"
        f"Demo Office Pvt Ltd"
    )


st.title("Zamp PS-1 · Invoice Copilot")
st.caption("Upload an invoice to check it against approved vendors, POs and GST rules.")

st.session_state.setdefault("results", {})
st.session_state.setdefault("upload_key", 0)
history = load_history()

upload = st.file_uploader("Invoice (PDF, PNG or JPG)", type=["pdf", "png", "jpg", "jpeg"],
                          key=f"upload-{st.session_state.upload_key}")

if upload:
    data = upload.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    # Process each file once, so Streamlit reruns don't create false duplicates.
    if digest not in st.session_state.results:
        with st.status("Processing invoice...", expanded=True) as status:
            st.write("1. Extracting PDF / Image text...")
            invoice = extract_invoice(data, upload.name)
            method = invoice.get("extraction_method") or "none"
            st.write(f"   ↳ Extracted via `{method}` (status: {invoice['extraction_status']})")
            time.sleep(0.25)

            st.write(f"2. Schema & Field Validation — confidence {invoice['confidence_pct']}%")
            time.sleep(0.25)

            decision = evaluate_invoice(invoice, history)
            by_rule = {r["rule"]: r for r in decision["rule_rows"]}

            st.write(f"3. Approved Vendor & GSTIN Check — {by_rule['Approved vendor']['status']}")
            time.sleep(0.25)

            st.write(
                f"4. PO Match & GST Regime Check — "
                f"PO: {by_rule['PO match']['status']}, GST: {by_rule['GST regime']['status']}"
            )
            time.sleep(0.25)

            st.write(
                f"5. Totals, Discount & Round-off Math Verification — "
                f"{by_rule['Subtotal + tax = total']['status']}"
            )
            time.sleep(0.25)

            st.write(
                f"6. Duplicate & Split-PO Cap Check — "
                f"Duplicate: {by_rule['Duplicate invoice']['status']}, "
                f"PO cap: {by_rule['PO cap (split billing)']['status']}"
            )
            time.sleep(0.25)

            st.write(
                f"7. Final Decision & Audit Notes Generation — "
                f"Verdict: **{decision['verdict']}** ({len(decision['audit_notes'])} note(s))"
            )
            record = {"processed_at": datetime.now().isoformat(timespec="seconds"),
                      "filename": upload.name, **invoice, **decision}
            history.append(record)
            save_history(history)
            status.update(label="Processing complete", state="complete")
        st.session_state.results[digest] = record

    record = st.session_state.results[digest]
    banner = {"AUTO_APPROVE": st.success, "HOLD_FOR_REVIEW": st.warning,
              "ESCALATE_REJECT": st.error}[record["verdict"]]
    banner(f"Verdict: {record['verdict']}")

    cols = st.columns(4)
    cols[0].metric("Total", money(record["total"]))
    cols[1].metric("Tax", money(record["tax_amount"]))
    cols[2].metric("Confidence", f"{record['confidence_pct']}%")
    cols[3].metric("Checks passed",
                   f"{sum(r['status'] == 'PASS' for r in record['rule_rows'])}/{len(record['rule_rows'])}")
    st.write(f"**{record['vendor_name'] or 'Unknown vendor'}**, invoice "
             f"{record['invoice_no'] or 'not found'}, PO {record['po_number'] or 'not found'}, "
             f"GSTIN {record['gstin'] or 'not found'}")
    breakdown = [
        f"{label}: {money(record.get(key))}"
        for label, key in (
            ("Gross", "gross_total"),
            ("Discount", "discount"),
            ("Taxable", "subtotal"),
            ("CGST", "cgst"),
            ("SGST", "sgst"),
            ("IGST", "igst"),
            ("Round off", "round_off"),
        )
        if record.get(key) is not None
    ]
    if breakdown:
        st.caption(" · ".join(breakdown))

    st.subheader("Rule checks")
    st.table(record["rule_rows"])
    if record["verdict"] in ("HOLD_FOR_REVIEW", "ESCALATE_REJECT", "REJECTED"):
        st.subheader("Vendor follow-up email draft")
        st.code(draft_followup_email(record), language="text")
    st.subheader("Audit notes")
    for note in record["audit_notes"]:
        st.markdown(f"- {note}")
    with st.expander("Extracted text"):
        ext_errors = record.get("extraction_errors") or []
        if ext_errors:
            st.warning("Extraction errors:\n" + "\n".join(f"- {e}" for e in ext_errors))
        st.text(record["raw_snippet"] or "No text extracted.")
    downloads([record], record, "invoice_result")

with st.expander("Assumptions"):
    st.markdown(
        "- Buyer is Demo Office Pvt Ltd in Karnataka (29, GSTIN 29FFFFF6666F1Z6). Vendor state comes from the first GSTIN on the invoice.\n"
        "- Amounts are in INR, with ₹1 rounding tolerance.\n"
        "- A duplicate means the same GSTIN and invoice number was already approved or billed.\n"
        "- PO caps include prior billing and earlier approvals.\n"
        "- Confidence is the share of key fields found (reduced for OCR), not a measure of accuracy.\n"
        "- The reference data below is made up for demonstration."
    )
    st.dataframe(REFERENCE)

total_processed = len(history)
approved_count = sum(h.get("verdict") in ("AUTO_APPROVE", "APPROVED") for h in history)
hold_count = sum(h.get("verdict") == "HOLD_FOR_REVIEW" for h in history)
rejected_count = sum(h.get("verdict") in ("ESCALATE_REJECT", "REJECTED") for h in history)
total_value = sum((h.get("total") or 0) for h in history)

kpi_cols = st.columns(5)
kpi_cols[0].metric("Total Processed", total_processed)
kpi_cols[1].metric("Approved", approved_count)
kpi_cols[2].metric("Hold for Review", hold_count)
kpi_cols[3].metric("Rejected", rejected_count)
kpi_cols[4].metric("Total Value (₹)", f"₹{total_value:,.2f}")

st.subheader("History")
if history:
    st.dataframe([{k: h.get(k) for k in ("processed_at", "filename", "invoice_no",
                                         "po_number", "total", "verdict")} for h in history])
    downloads(history, history, "history")
    if st.button("Clear history"):
        save_history([])
        st.session_state.results = {}
        st.session_state.upload_key += 1
        st.rerun()
else:
    st.info("No invoices processed yet. Upload one above.")
