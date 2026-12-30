import csv
import hashlib
import io
import json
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
    flat = [{k: (" | ".join(v) if k == "audit_notes" else v)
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
        with st.status("Processing invoice", expanded=True) as status:
            st.write("1. File received")
            invoice = extract_invoice(data, upload.name)
            st.write(f"2. Text extraction: {invoice['extraction_status']}")
            decision = evaluate_invoice(invoice, history)
            st.write(f"3. Ran {len(decision['rule_rows'])} checks")
            st.write(f"4. Verdict: {decision['verdict']}")
            record = {"processed_at": datetime.now().isoformat(timespec="seconds"),
                      "filename": upload.name, **invoice, **decision}
            history.append(record)
            save_history(history)
            st.write("5. Recorded in history")
            status.update(label="Processing finished", state="complete")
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

    st.subheader("Rule checks")
    st.table(record["rule_rows"])
    st.subheader("Audit notes")
    for note in record["audit_notes"]:
        st.markdown(f"- {note}")
    with st.expander("Extracted text"):
        st.text(record["raw_snippet"] or "No text extracted.")
    downloads([record], record, "invoice_result")

with st.expander("Assumptions"):
    st.markdown(
        "- Buyer is in Maharashtra (27). Vendor state comes from the first GSTIN on the invoice.\n"
        "- Amounts are in INR, with ₹1 rounding tolerance.\n"
        "- A duplicate means the same GSTIN and invoice number was already approved or billed.\n"
        "- PO caps include prior billing and earlier approvals.\n"
        "- Confidence is the share of key fields found (reduced for OCR), not a measure of accuracy.\n"
        "- The reference data below is made up for demonstration."
    )
    st.dataframe(REFERENCE)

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
