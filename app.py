import csv
import hashlib
import io
import json
import time
from datetime import datetime
from pathlib import Path

import streamlit as st

from extract import extract_invoice
from rules import PO_LINES, REFERENCE, evaluate_invoice

HISTORY = Path(__file__).with_name("history.json")

st.set_page_config(page_title="Zamp PS-1 Invoice Copilot", page_icon="🧾", layout="wide")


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
    skip = ("rule_rows", "raw_snippet", "line_items", "pipeline_steps")
    flat = [
        {
            k: (" | ".join(v) if k in ("audit_notes", "extraction_errors") and isinstance(v, list) else v)
            for k, v in r.items()
            if k not in skip
        }
        for r in records
    ]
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


def summary_reason(record):
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    if not failed:
        return f"All {len(record.get('rule_rows', []))} checks passed."
    first = failed[0]
    more = f" (+{len(failed) - 1} more)" if len(failed) > 1 else ""
    return f"{first['rule']}: {first['detail']}{more}"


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


def build_pipeline_steps(invoice, decision):
    by_rule = {r["rule"]: r for r in decision["rule_rows"]}
    method = invoice.get("extraction_method") or "none"
    return [
        f"1. Extracting PDF / Image text — `{method}` (status: {invoice['extraction_status']})",
        f"2. Schema & Field Validation — confidence {invoice['confidence_pct']}%, "
        f"{len(invoice.get('line_items') or [])} line item(s)",
        f"3. Approved Vendor & GSTIN Check — {by_rule['Approved vendor']['status']}",
        f"4. PO Match & GST Regime Check — "
        f"PO: {by_rule['PO match']['status']}, GST: {by_rule['GST regime']['status']}",
        f"5. Totals, Discount & Round-off Math Verification — "
        f"Math: {by_rule['Subtotal + tax = total']['status']}, "
        f"Words: {by_rule['Amount in words']['status']}",
        f"6. Duplicate, Line-Item & Split-PO Cap Check — "
        f"Dup: {by_rule['Duplicate invoice']['status']}, "
        f"Lines: {by_rule['Line items (rate/qty/GST)']['status']}, "
        f"PO cap: {by_rule['PO cap (split billing)']['status']}",
        f"7. Final Decision & Audit Notes Generation — "
        f"Verdict: **{decision['verdict']}** ({len(decision['audit_notes'])} note(s))",
    ]


st.title("Zamp PS-1 Invoice Copilot")
st.caption("Automated Indian GST invoice extraction, PO line-item verification, duplicate detection, and audit export.")

st.session_state.setdefault("results", {})
st.session_state.setdefault("upload_key", 0)
history = load_history()

# Top-level Dashboard KPI Cards (always visible across tabs)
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

tab_process, tab_history, tab_ref = st.tabs([
    "Process Invoice",
    "History & Export",
    "Reference Data & Rules",
])

with tab_process:
    left_col, right_col = st.columns([1, 1.5])
    record = None

    with left_col:
        upload = st.file_uploader(
            "Upload invoice (PDF, PNG or JPG)",
            type=["pdf", "png", "jpg", "jpeg"],
            key=f"upload-{st.session_state.upload_key}",
        )
        if upload:
            data = upload.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            # Process each file once, so Streamlit reruns don't create false duplicates.
            if digest not in st.session_state.results:
                with st.status("Processing invoice...", expanded=True) as status:
                    st.write("1. Extracting PDF / Image text...")
                    invoice = extract_invoice(data, upload.name)
                    decision = evaluate_invoice(invoice, history)
                    steps = build_pipeline_steps(invoice, decision)
                    st.write(steps[0].replace("1. Extracting PDF / Image text — ", "   ↳ "))
                    time.sleep(0.4)
                    for step_text in steps[1:]:
                        st.write(step_text)
                        time.sleep(0.4)
                    record = {
                        "processed_at": datetime.now().isoformat(timespec="seconds"),
                        "filename": upload.name,
                        "pipeline_steps": steps,
                        **invoice,
                        **decision,
                    }
                    history.append(record)
                    save_history(history)
                    status.update(label="Processing complete", state="complete", expanded=True)
                st.session_state.results[digest] = record
                st.rerun()
            else:
                record = st.session_state.results[digest]
                with st.status("Processing complete", state="complete", expanded=True):
                    for step_text in record.get("pipeline_steps", []):
                        st.write(step_text)

    with right_col:
        if record:
            banner = {
                "AUTO_APPROVE": st.success,
                "HOLD_FOR_REVIEW": st.warning,
                "ESCALATE_REJECT": st.error,
            }[record["verdict"]]
            banner(f"Verdict: {record['verdict']} — {summary_reason(record)}")

            mcols = st.columns(4)
            mcols[0].metric("Total", money(record["total"]))
            mcols[1].metric("Tax", money(record["tax_amount"]))
            mcols[2].metric("Confidence", f"{record['confidence_pct']}%")
            mcols[3].metric(
                "Checks passed",
                f"{sum(r['status'] == 'PASS' for r in record['rule_rows'])}/{len(record['rule_rows'])}",
            )

            st.write(
                f"**{record['vendor_name'] or 'Unknown vendor'}**, invoice "
                f"`{record['invoice_no'] or 'not found'}`, PO `{record['po_number'] or 'not found'}`, "
                f"GSTIN `{record['gstin'] or 'not found'}`"
            )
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

            with st.expander("Audit notes & Extracted text", expanded=False):
                st.markdown("**Audit notes**")
                for note in record["audit_notes"]:
                    st.markdown(f"- {note}")
                ext_errors = record.get("extraction_errors") or []
                if ext_errors:
                    st.warning("Extraction errors:\n" + "\n".join(f"- {e}" for e in ext_errors))
                st.markdown("**Extracted text**")
                st.text(record["raw_snippet"] or "No text extracted.")

            downloads([record], record, "invoice_result")
        else:
            st.info("Upload an invoice on the left to run automated extraction and validation.")

with tab_history:
    st.subheader("Processed Invoices")
    if history:
        st.dataframe(
            [
                {
                    k: h.get(k)
                    for k in ("processed_at", "filename", "invoice_no", "po_number", "total", "verdict")
                }
                for h in history
            ],
            use_container_width=True,
        )
        downloads(history, history, "history")
        if st.button("Clear history"):
            save_history([])
            st.session_state.results = {}
            st.session_state.upload_key += 1
            st.rerun()
    else:
        st.info("No invoices processed yet. Upload one in the **Process Invoice** tab.")

with tab_ref:
    st.subheader("Assumptions & Validation Rules")
    st.markdown(
        "- Buyer is Demo Office Pvt Ltd in Karnataka (29, GSTIN `29FFFFF6666F1Z6`). Vendor state comes from the first GSTIN on the invoice.\n"
        "- Amounts are in INR, with ₹1 rounding tolerance.\n"
        "- Duplicate detection normalizes invoice numbers (stripping slashes, dashes, spaces, and leading zeros inside numeric segments so `GOM-2026-187` matches `GOM/2026/0187`).\n"
        "- PO caps include prior billing (`history.csv`) and earlier approved invoices in the session.\n"
        "- Line-item rate, cumulative quantity, and GST rate are verified against `data/purchase_orders.csv`.\n"
        "- Amount in words is parsed in Indian numbering (`lakh`, `crore`, `thousand`, `hundred`) and compared against the numeric total.\n"
        "- Confidence is the share of key header fields found (reduced for OCR), not a measure of accuracy."
    )
    st.subheader("Approved Vendors & PO Caps")
    st.dataframe(REFERENCE, use_container_width=True)
    with st.expander(f"PO Line Items ({sum(len(v) for v in PO_LINES.values())} rows loaded)"):
        rows = [
            {"po_number": po, **vals}
            for po, items in sorted(PO_LINES.items())
            for vals in items.values()
        ]
        st.dataframe(rows, use_container_width=True)
