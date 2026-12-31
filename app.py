import csv
import hashlib
import io
import json
from datetime import datetime
from pathlib import Path

import streamlit as st

from extract import extract_invoice
from rules import PO_LINES, REFERENCE, evaluate_invoice, inr

HISTORY = Path(__file__).with_name("history.json")

st.set_page_config(page_title="Invoice Copilot", layout="wide")

st.markdown("<style>.block-container{max-width:1100px;padding-top:2.5rem}.st-key-topnav button{min-height:3.2rem}.st-key-topnav button p{font-size:1.1rem;font-weight:600}</style>", unsafe_allow_html=True)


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
    left.download_button("Export JSON", json.dumps(payload, indent=2), f"{stem}.json",
                         "application/json", key=f"{stem}-json")
    right.download_button("Export CSV", to_csv(records), f"{stem}.csv",
                          "text/csv", key=f"{stem}-csv")


def money(value):
    return "—" if value is None else inr(value)


def summary_reason(record):
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    if not failed:
        return f"All {len(record.get('rule_rows', []))} checks passed with no exceptions."
    failed.sort(key=lambda r: r["rule"] != "Duplicate invoice")
    first = failed[0]
    more = f" (+{len(failed) - 1} additional issue{'s' if len(failed) - 1 > 1 else ''})" if len(failed) > 1 else ""
    return f"{first['rule']}: {first['detail']}{more}."


def verdict_meta(verdict):
    if verdict == "AUTO_APPROVE":
        return "approve", "APPROVED"
    if verdict == "HOLD_FOR_REVIEW":
        return "hold", "HOLD"
    return "reject", "REJECTED"


def draft_followup_email(record):
    """Vendor email, or None when every failure is an internal matter."""
    vendor = record.get("vendor_name") or "Accounts Team"
    invoice_no = record.get("invoice_no") or "(number not found)"
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    if any(r["rule"] == "Duplicate invoice" and r["detail"].startswith("Already billed") for r in failed):
        body = (f"We have already received and recorded invoice {invoice_no}. "
                "Please do not resubmit it. If this is a separate supply, reply with supporting documents.")
    else:
        internal = ("scan is missing", "Cannot ", "could not be read")
        issues = [f"- {r['rule']}: {r['detail']}" for r in failed
                  if r["rule"] != "Extraction confidence" and not any(t in r["detail"] for t in internal)]
        if not issues:
            return None
        body = ("We couldn't approve this invoice for the following reasons:\n\n" + "\n".join(issues)
                + "\n\nPlease share a corrected invoice or a clarification.")
    return (f"Subject: Invoice {invoice_no} (PO: {record.get('po_number') or 'not found'})\n\n"
            f"Dear {vendor},\n\n{body}\n\nRegards,\nAccounts Payable\nDemo Office Pvt Ltd")


@st.dialog("Check this file?")
def confirm_upload(name, digest):
    st.write(f"You selected **{name}**. It will be checked and saved to the audit log.")
    yes, no = st.columns(2)
    if yes.button("Yes, check it", type="primary"):
        st.session_state.confirmed = digest
        st.rerun()
    if no.button("No, remove it"):
        st.session_state.upload_key += 1
        st.rerun()


def build_pipeline_steps(invoice, decision):
    by_rule = {r["rule"]: r for r in decision["rule_rows"]}
    method = invoice.get("extraction_method") or "none"
    _, tag = verdict_meta(decision["verdict"])
    return [
        f"Read document — {invoice['extraction_status']} ({method})",
        f"Extract fields — {invoice['confidence_pct']}% fields found, "
        f"{len(invoice.get('line_items') or [])} line item(s)",
        f"Check vendor — {by_rule['Approved vendor']['status']}",
        f"Verify PO & GST — PO {by_rule['PO match']['status']}, GST {by_rule['GST regime']['status']}",
        f"Check totals & words — Math {by_rule['Subtotal + tax = total']['status']}, "
        f"Words {by_rule['Amount in words']['status']}",
        f"Check duplicates & cap — Dup {by_rule['Duplicate invoice']['status']}, "
        f"Lines {by_rule['Line items (rate/qty/GST)']['status']}, "
        f"Cap {by_rule['PO cap (split billing)']['status']}",
        f"Final decision — {tag}",
    ]


def render_rule_table(rule_rows):
    duplicate = any(r["rule"] == "Duplicate invoice" and r["status"] == "FAIL" for r in rule_rows)
    rows, long_detail = [], ""
    for r in sorted(rule_rows, key=lambda r: (r["status"] != "FAIL", r["rule"] != "Duplicate invoice")):
        detail = r["detail"]
        if duplicate and r["rule"].startswith("Line items") and r["status"] == "FAIL":
            long_detail, detail = detail, "See line-item details below."
        rows.append({"Result": "❌" if r["status"] == "FAIL" else "✅", "Check": r["rule"], "Details": detail})
    st.table(rows)
    if long_detail:
        with st.expander("Line-item details"):
            st.text(long_detail.replace("; ", "\n"))


pages = [st.Page(lambda: None, title=title, url_path=path, default=path == "review")
         for title, path in [("Review invoice", "review"), ("Audit log", "log"), ("POs and rules", "rules")]]
nav = st.navigation(pages, position="hidden")
nav.run()
head, guide, helpbox = st.columns([6, 1.5, 1], vertical_alignment="bottom")
head.title(":blue[Invoice Copilot]" if nav.title == "Review invoice" else f":blue[{nav.title}]")
with guide.popover("📘 Guidelines"):
    st.markdown("**:blue[1. Upload]** a PDF or photo of the invoice, then confirm.\n\n"
                "**:orange[2. Check]** runs against the PO, GST details and past bills.\n\n"
                "**:green[3. Decide]** using the verdict, failed checks and next step.\n\n"
                "Use demo invoices only.")
with helpbox.popover("❓ Help"):
    st.markdown("- :green[**Approved:**] all checks passed.\n"
                "- :orange[**Hold:**] someone needs to review it.\n"
                "- :red[**Rejected:**] unapproved vendor, duplicate, or another vendor's PO.\n\n"
                "**Photo not read?** Upload the PDF instead.\n\n"
                "**Duplicate during testing?** Clear history in Audit log.")

with st.container(key="topnav"):
    for col, page in zip(st.columns(len(pages)), pages):
        if col.button(page.title, key=f"nav-{page.title}", width="stretch",
                      type="primary" if nav.title == page.title else "secondary"):
            st.switch_page(page)

st.session_state.setdefault("results", {})
st.session_state.setdefault("upload_key", 0)
history = load_history()

# Top KPI cards (flat white ledger boxes)
total_processed = len(history)
approved_count = sum(h.get("verdict") in ("AUTO_APPROVE", "APPROVED") for h in history)
hold_count = sum(h.get("verdict") == "HOLD_FOR_REVIEW" for h in history)
rejected_count = sum(h.get("verdict") in ("ESCALATE_REJECT", "REJECTED") for h in history)
total_value = sum((h.get("total") or 0) for h in history if h.get("verdict") in ("AUTO_APPROVE", "APPROVED"))

if nav.title == "Review invoice":
    st.markdown("#### :green[Know whether a vendor invoice is safe to pay, before you pay it.]")
    left_col, log_col = st.columns(2, gap="large")
    right_col = st.container()
    record = None

    with left_col:
        st.subheader(":blue[Upload document]", divider="blue")
        upload = st.file_uploader(
            "PDF, PNG, or JPG invoice",
            type=["pdf", "png", "jpg", "jpeg"],
            key=f"upload-{st.session_state.upload_key}",
            label_visibility="collapsed",
        )
        samples = {p.name: p for p in sorted(Path(__file__).with_name("samples").glob("*.pdf"))}
        choice = st.selectbox("Or try a sample invoice", list(samples), index=None,
                              key=f"sample-{st.session_state.upload_key}") if samples else None
        source = ((upload.name, upload.getvalue()) if upload
                  else (choice, samples[choice].read_bytes()) if choice else None)
        if source:
            name, data = source
            digest = hashlib.sha256(data).hexdigest()
            new_file = digest not in st.session_state.results
            if new_file and st.session_state.get("confirmed") != digest:
                confirm_upload(name, digest)
                st.button("Check this file")
            elif new_file:
                st.session_state.pop("confirmed", None)
                log_col.subheader(":orange[Run log]", divider="orange")
                with log_col.status("Running checks...", expanded=True) as status:
                    invoice = extract_invoice(data, name)
                    decision = evaluate_invoice(invoice, history)
                    steps = build_pipeline_steps(invoice, decision)
                    for step_text in steps:
                        st.write(step_text)
                    record = {
                        "processed_at": datetime.now().isoformat(timespec="seconds"),
                        "filename": name,
                        "pipeline_steps": steps,
                        **invoice,
                        **decision,
                    }
                    history.append(record)
                    save_history(history)
                    status.update(label="Run complete", state="complete", expanded=True)
                st.session_state.results[digest] = record
                st.rerun()
            else:
                record = st.session_state.results[digest]
                log_col.subheader(":orange[Run log]", divider="orange")
                with log_col.status("Run complete", state="complete", expanded=True):
                    for step_text in record.get("pipeline_steps", []):
                        st.write(step_text)

    with right_col:
        if record:
            tone, tag = verdict_meta(record["verdict"])
            banner = {"approve": st.success, "hold": st.warning, "reject": st.error}[tone]
            banner(f"**{tag.title()}.** {summary_reason(record)}")
            next_step = {"approve": "Release it for payment.",
                         "hold": "Check the failed rows below, then confirm with the vendor or your team.",
                         "reject": "Do not pay. Check the failed rows below and escalate."}[tone]
            st.write(f"**Next step:** {next_step}")
            st.markdown(f"**{record.get('vendor_name') or 'Unknown vendor'}**  \n"
                        f"Invoice {record.get('invoice_no') or 'not found'} · "
                        f"PO {record.get('po_number') or 'not found'} · "
                        f"GSTIN {record.get('gstin') or 'not found'}")
            a, b = st.columns(2)
            a.metric("Invoice total", money(record["total"]))
            b.metric("Tax", money(record["tax_amount"]))
            st.subheader(":violet[Rule checks]", divider="violet")
            render_rule_table(record["rule_rows"])

            if record["verdict"] in ("HOLD_FOR_REVIEW", "ESCALATE_REJECT", "REJECTED"):
                st.subheader(":red[Email to vendor]", divider="red")
                email = draft_followup_email(record)
                if email:
                    st.text_area("Vendor email", email, height=300, label_visibility="collapsed",
                                 key=f"email-{record['processed_at']}")
                else:
                    st.caption("No vendor email needed: resolve these checks internally.")

            with st.expander("Audit notes & raw text", expanded=False):
                st.markdown("**Audit notes**")
                for note in record["audit_notes"]:
                    st.markdown(f"- {note}")
                ext_errors = record.get("extraction_errors") or []
                if ext_errors:
                    st.warning("Extraction errors:\n" + "\n".join(f"- {e}" for e in ext_errors))
                st.markdown("**Raw extracted text**")
                st.text(record["raw_snippet"] or "No text extracted.")

            downloads([record], record, "invoice_result")
        else:
            st.info("Upload a vendor invoice on the left to extract fields, reconcile against PO line items, and record the decision in the audit log.")

if nav.title == "Audit log":
    for col, (label, value) in zip(st.columns(4), [
            ("Processed", total_processed), ("Approved", approved_count),
            ("On hold", hold_count), ("Rejected", rejected_count)]):
        col.metric(label, value)
    st.metric("Approved value", inr(total_value))
    st.subheader(":green[Processed invoices]", divider="green")
    if history:
        st.dataframe(
            [
                {
                    "Date": h.get("processed_at"),
                    "File": h.get("filename"),
                    "Invoice no.": h.get("invoice_no"),
                    "PO": h.get("po_number"),
                    "Total": money(h.get("total")),
                    "Status": verdict_meta(h.get("verdict"))[1].title(),
                }
                for h in history
            ],
            width="stretch",
            hide_index=True,
        )
        downloads(history, history, "history")
        if st.button("Clear history"):
            save_history([])
            st.session_state.results = {}
            st.session_state.upload_key += 1
            st.rerun()
    else:
        st.info("No invoices recorded yet. Process an invoice under Review Invoice.")

if nav.title == "POs and rules":
    st.subheader(":violet[Policy and assumptions]", divider="violet")
    st.markdown(
        "- Buyer: Demo Office Pvt Ltd, Karnataka (`29`, GSTIN `29FFFFF6666F1Z6`). Vendor state is read from the first GSTIN on the invoice.\n"
        "- Currency: INR with `₹1.00` rounding tolerance.\n"
        "- Duplicate detection normalizes invoice numbers by stripping separators and leading zeros inside numeric segments (`GOM-2026-187` matches `GOM/2026/0187`).\n"
        "- PO caps include prior billed invoices and earlier approved invoices in the current audit log.\n"
        "- Line-item unit rates, cumulative quantities, and GST slabs are verified against `data/purchase_orders.csv`.\n"
        "- Amount in words is parsed using Indian numbering (`lakh`, `crore`, `thousand`, `hundred`) and compared against the numeric total.\n"
        "- Confidence reflects the share of key header fields extracted (scaled by `0.9` for OCR), not accuracy."
    )
    st.subheader(":green[Approved vendors and PO caps]", divider="green")
    refs = []
    for r in REFERENCE:
        used = r["already_billed"] + sum(
            h.get("total") or 0 for h in history
            if h.get("verdict") == "AUTO_APPROVE" and h.get("po_number") == r["po_number"])
        refs.append({"PO": r["po_number"], "Vendor": r["vendor_name"], "GSTIN": r["gstin"],
                     "PO limit": inr(r["po_cap"]), "Already billed": inr(used),
                     "Remaining": inr(r["po_cap"] - used)})
    st.dataframe(refs, width="stretch", hide_index=True)
    with st.expander(f"PO line items ({sum(len(v) for v in PO_LINES.values())} rows)"):
        rows = [
            {"PO": po, "Item": vals["item"], "Qty": vals["quantity"], "Rate": inr(vals["unit_rate"]),
             "Discount %": vals["discount_pct"], "GST %": vals["gst_rate"]}
            for po, items in sorted(PO_LINES.items())
            for vals in items.values()
        ]
        st.dataframe(rows, width="stretch", hide_index=True)

st.divider()
st.caption("Demo project with sample data. Do not upload real invoices.")
