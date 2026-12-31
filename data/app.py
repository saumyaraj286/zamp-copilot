import csv
import html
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

st.set_page_config(page_title="AP Desk", layout="wide")

CUSTOM_CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;500&family=IBM+Plex+Sans:wght@400;500;600&display=swap');

:root {
    --canvas: #F7F6F2;
    --surface: #FFFFFF;
    --border: #E5E3DC;
    --border-strong: #D6D3CD;
    --ink: #1C1917;
    --ink-muted: #78716C;
    --ink-subtle: #57534E;
    --forest: #1B4332;
    --forest-bg: #F2F7F4;
    --amber: #B45309;
    --amber-bg: #FDF7F0;
    --rust: #991B1B;
    --rust-bg: #FCF2F2;
    --font-sans: 'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif;
    --font-mono: 'IBM Plex Mono', ui-monospace, SFMono-Regular, Menlo, monospace;
}

html, body, [class*="css"], .stApp {
    font-family: var(--font-sans) !important;
    background-color: var(--canvas) !important;
    color: var(--ink) !important;
}

[data-testid="stDecoration"],
[data-testid="stToolbar"],
footer,
#MainMenu {
    display: none !important;
}

[data-testid="stHeader"] {
    background: transparent !important;
    height: 0 !important;
}

.block-container {
    padding-top: 1.5rem !important;
    padding-bottom: 2.5rem !important;
    padding-left: 2.25rem !important;
    padding-right: 2.25rem !important;
    max-width: 1360px !important;
}

/* Top editorial header bar */
.ap-header {
    border-bottom: 1px solid var(--border);
    padding-bottom: 1rem;
    margin-bottom: 1.25rem;
}
.ap-breadcrumb {
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.08em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin-bottom: 0.35rem;
}
.ap-title {
    font-family: var(--font-sans);
    font-size: 28px;
    font-weight: 600;
    line-height: 1.15;
    letter-spacing: -0.02em;
    color: var(--ink);
    margin: 0 0 0.25rem 0;
}
.ap-subtitle {
    font-size: 13.5px;
    color: var(--ink-subtle);
    margin: 0;
}

/* KPI grid */
.ap-kpi-grid {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 0.75rem;
    margin-bottom: 1.35rem;
}
.ap-kpi-card {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.85rem 1rem;
}
.ap-kpi-label {
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin-bottom: 0.4rem;
}
.ap-kpi-value {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 24px;
    font-weight: 500;
    line-height: 1.2;
    color: var(--ink);
}
@media (max-width: 900px) {
    .ap-kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}

/* Tabs */
[data-baseweb="tab-list"] {
    gap: 1.75rem !important;
    border-bottom: 1px solid var(--border) !important;
    margin-bottom: 1.25rem !important;
}
[data-baseweb="tab"] {
    font-family: var(--font-sans) !important;
    font-size: 13.5px !important;
    font-weight: 500 !important;
    color: var(--ink-muted) !important;
    padding: 0.55rem 0.1rem !important;
    background: transparent !important;
    border-bottom: 2px solid transparent !important;
}
[data-baseweb="tab"][aria-selected="true"] {
    color: var(--ink) !important;
    border-bottom: 2px solid var(--forest) !important;
}
[data-baseweb="tab-highlight"],
[data-baseweb="tab-border"] {
    display: none !important;
}

/* File uploader */
[data-testid="stFileUploaderDropzone"] {
    background: var(--surface) !important;
    border: 1px dashed var(--border-strong) !important;
    border-radius: 6px !important;
    padding: 1.15rem 1rem !important;
}
[data-testid="stFileUploaderDropzone"]:hover {
    border-color: var(--forest) !important;
}

/* Status container */
[data-testid="stStatusWidget"] {
    background: var(--surface) !important;
    border: 1px solid var(--border) !important;
    border-radius: 6px !important;
}

/* Section labels */
.ap-section-label {
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.07em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin: 1.1rem 0 0.5rem 0;
}

/* Decision strip */
.ap-decision {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 4px;
    padding: 0.85rem 1rem;
    margin-bottom: 0.9rem;
    display: flex;
    align-items: center;
    gap: 0.75rem;
}
.ap-decision.approve { border-left: 3px solid var(--forest); }
.ap-decision.hold { border-left: 3px solid var(--amber); }
.ap-decision.reject { border-left: 3px solid var(--rust); }

.ap-tag {
    font-family: var(--font-mono);
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.05em;
    padding: 0.22rem 0.5rem;
    border-radius: 2px;
    flex-shrink: 0;
}
.ap-tag.approve { color: var(--forest); background: var(--forest-bg); border: 1px solid #C8DDD0; }
.ap-tag.hold { color: var(--amber); background: var(--amber-bg); border: 1px solid #EED6B8; }
.ap-tag.reject { color: var(--rust); background: var(--rust-bg); border: 1px solid #EBCACA; }

.ap-decision-reason {
    font-size: 13.5px;
    color: var(--ink);
    line-height: 1.4;
}

/* 4-column mono summary strip */
.ap-summary-strip {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    margin-bottom: 0.75rem;
}
.ap-summary-cell {
    padding: 0.7rem 0.9rem;
    border-right: 1px solid var(--border);
}
.ap-summary-cell:last-child { border-right: none; }
.ap-summary-label {
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.05em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin-bottom: 0.25rem;
}
.ap-summary-value {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 17px;
    font-weight: 500;
    color: var(--ink);
}

/* Compact metadata & GST line */
.ap-meta-box {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 0.65rem 0.9rem;
    margin-bottom: 0.9rem;
    font-size: 13px;
    line-height: 1.6;
}
.ap-meta-vendor {
    font-weight: 600;
    color: var(--ink);
}
.ap-mono {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 12.5px;
    color: var(--ink-subtle);
}
.ap-gst-line {
    border-top: 1px solid var(--border);
    margin-top: 0.4rem;
    padding-top: 0.4rem;
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 12px;
    color: var(--ink-muted);
}

/* Ledger table for rule checks */
.ap-ledger-wrap {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
    margin-bottom: 0.9rem;
}
.ap-ledger {
    width: 100%;
    border-collapse: collapse;
    font-size: 13px;
}
.ap-ledger thead th {
    text-align: left;
    font-size: 11px;
    font-weight: 500;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--ink-muted);
    padding: 0.55rem 0.85rem;
    border-bottom: 1px solid var(--border);
    background: #FAFAF7;
}
.ap-ledger tbody td {
    padding: 0.55rem 0.85rem;
    border-bottom: 1px solid var(--border);
    vertical-align: top;
    color: var(--ink);
}
.ap-ledger tbody tr:last-child td {
    border-bottom: none;
}
.ap-status-pass {
    font-family: var(--font-mono);
    font-size: 11.5px;
    font-weight: 500;
    color: var(--forest);
    letter-spacing: 0.03em;
}
.ap-status-fail {
    font-family: var(--font-mono);
    font-size: 11.5px;
    font-weight: 500;
    color: var(--rust);
    letter-spacing: 0.03em;
}
.ap-detail-cell {
    font-family: var(--font-mono);
    font-variant-numeric: tabular-nums;
    font-size: 12px;
    color: var(--ink-subtle);
}

/* Vendor email box */
.ap-email-header {
    background: #FAFAF7;
    border: 1px solid var(--border);
    border-bottom: none;
    border-radius: 6px 6px 0 0;
    padding: 0.45rem 0.85rem;
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 0.06em;
    text-transform: uppercase;
    color: var(--ink-muted);
    margin-top: 0.6rem;
}
.ap-email-header + div [data-testid="stCode"] pre,
[data-testid="stCode"] pre {
    font-family: var(--font-mono) !important;
    font-size: 12px !important;
    line-height: 1.55 !important;
    background: var(--surface) !important;
    border: 1px solid var(--border) !important;
    border-radius: 6px !important;
    color: var(--ink) !important;
}

/* Empty state */
.ap-empty {
    background: var(--surface);
    border: 1px solid var(--border);
    border-radius: 6px;
    padding: 2rem 1.5rem;
    color: var(--ink-muted);
    font-size: 13.5px;
}

/* Buttons & download buttons */
.stButton > button,
.stDownloadButton > button {
    font-family: var(--font-sans) !important;
    font-size: 13px !important;
    font-weight: 500 !important;
    background: var(--surface) !important;
    color: var(--ink) !important;
    border: 1px solid var(--border-strong) !important;
    border-radius: 4px !important;
    box-shadow: none !important;
}
.stButton > button:hover,
.stDownloadButton > button:hover {
    border-color: var(--forest) !important;
    color: var(--forest) !important;
}

/* Expanders */
[data-testid="stExpander"] {
    background: var(--surface) !important;
    border: 1px solid var(--border) !important;
    border-radius: 6px !important;
    margin-top: 0.65rem;
    margin-bottom: 0.85rem;
}
</style>
"""

st.markdown(CUSTOM_CSS, unsafe_allow_html=True)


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
    return "—" if value is None else f"₹{value:,.2f}"


def summary_reason(record):
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    if not failed:
        return f"All {len(record.get('rule_rows', []))} checks passed with no exceptions."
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
    vendor = record.get("vendor_name") or "Accounts Team"
    invoice_no = record.get("invoice_no") or "Not found"
    po_number = record.get("po_number") or "Not found"
    status_label = "on hold for review" if record.get("verdict") == "HOLD_FOR_REVIEW" else "unable to be approved"
    failed = [r for r in record.get("rule_rows", []) if r.get("status") == "FAIL"]
    issues = "\n".join(f"- {r['rule']}: {r['detail']}" for r in failed) or "- Manual verification required."
    return (
        f"Subject: Invoice {invoice_no} (PO: {po_number}) — Review Required\n\n"
        f"Dear {vendor},\n\n"
        f"Thank you for submitting invoice {invoice_no} (PO: {po_number}, Total: {money(record.get('total'))}). "
        f"Our review has placed this invoice {status_label} due to the following item(s):\n\n"
        f"{issues}\n\n"
        f"Please share a revised invoice or clarification so we can continue processing.\n\n"
        f"Regards,\n"
        f"Accounts Payable\n"
        f"Demo Office Pvt Ltd"
    )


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
    body = []
    for row in rule_rows:
        status = row.get("status", "")
        cls = "ap-status-pass" if status == "PASS" else "ap-status-fail"
        body.append(
            f"<tr>"
            f"<td>{html.escape(str(row.get('rule', '')))}</td>"
            f"<td><span class='{cls}'>{html.escape(status)}</span></td>"
            f"<td class='ap-detail-cell'>{html.escape(str(row.get('detail', '')))}</td>"
            f"</tr>"
        )
    st.markdown(
        "<div class='ap-ledger-wrap'><table class='ap-ledger'>"
        "<thead><tr><th style='width:28%'>Check</th><th style='width:12%'>Status</th><th>Detail</th></tr></thead>"
        f"<tbody>{''.join(body)}</tbody>"
        "</table></div>",
        unsafe_allow_html=True,
    )


# Editorial top header bar
st.markdown(
    "<div class='ap-header'>"
    "<div class='ap-breadcrumb'>ACCOUNTS PAYABLE &nbsp;/&nbsp; INVOICE REVIEW</div>"
    "<h1 class='ap-title'>AP Desk</h1>"
    "<p class='ap-subtitle'>PO, GST, and duplicate verification for Karnataka (State 29) vendor invoices.</p>"
    "</div>",
    unsafe_allow_html=True,
)

st.session_state.setdefault("results", {})
st.session_state.setdefault("upload_key", 0)
history = load_history()

# Top KPI cards (flat white ledger boxes)
total_processed = len(history)
approved_count = sum(h.get("verdict") in ("AUTO_APPROVE", "APPROVED") for h in history)
hold_count = sum(h.get("verdict") == "HOLD_FOR_REVIEW" for h in history)
rejected_count = sum(h.get("verdict") in ("ESCALATE_REJECT", "REJECTED") for h in history)
total_value = sum((h.get("total") or 0) for h in history)

st.markdown(
    "<div class='ap-kpi-grid'>"
    f"<div class='ap-kpi-card'><div class='ap-kpi-label'>Total Processed</div>"
    f"<div class='ap-kpi-value'>{total_processed}</div></div>"
    f"<div class='ap-kpi-card'><div class='ap-kpi-label'>Approved</div>"
    f"<div class='ap-kpi-value'>{approved_count}</div></div>"
    f"<div class='ap-kpi-card'><div class='ap-kpi-label'>Hold for Review</div>"
    f"<div class='ap-kpi-value'>{hold_count}</div></div>"
    f"<div class='ap-kpi-card'><div class='ap-kpi-label'>Rejected</div>"
    f"<div class='ap-kpi-value'>{rejected_count}</div></div>"
    f"<div class='ap-kpi-card'><div class='ap-kpi-label'>Total Value</div>"
    f"<div class='ap-kpi-value'>₹{total_value:,.2f}</div></div>"
    "</div>",
    unsafe_allow_html=True,
)

tab_process, tab_history, tab_ref = st.tabs([
    "Review Invoice",
    "Audit Log",
    "POs & Rules",
])

with tab_process:
    left_col, right_col = st.columns([1, 1.5], gap="large")
    record = None

    with left_col:
        st.markdown("<div class='ap-section-label'>Upload Document</div>", unsafe_allow_html=True)
        upload = st.file_uploader(
            "PDF, PNG, or JPG invoice",
            type=["pdf", "png", "jpg", "jpeg"],
            key=f"upload-{st.session_state.upload_key}",
            label_visibility="collapsed",
        )
        if upload:
            data = upload.getvalue()
            digest = hashlib.sha256(data).hexdigest()
            if digest not in st.session_state.results:
                st.markdown("<div class='ap-section-label'>Run Log</div>", unsafe_allow_html=True)
                with st.status("Running checks...", expanded=True) as status:
                    invoice = extract_invoice(data, upload.name)
                    decision = evaluate_invoice(invoice, history)
                    steps = build_pipeline_steps(invoice, decision)
                    for step_text in steps:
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
                    status.update(label="Run complete", state="complete", expanded=True)
                st.session_state.results[digest] = record
                st.rerun()
            else:
                record = st.session_state.results[digest]
                st.markdown("<div class='ap-section-label'>Run Log</div>", unsafe_allow_html=True)
                with st.status("Run complete", state="complete", expanded=True):
                    for step_text in record.get("pipeline_steps", []):
                        st.write(step_text)

    with right_col:
        if record:
            tone, tag = verdict_meta(record["verdict"])
            reason = summary_reason(record)
            st.markdown(
                f"<div class='ap-decision {tone}'>"
                f"<span class='ap-tag {tone}'>{tag}</span>"
                f"<span class='ap-decision-reason'>{html.escape(reason)}</span>"
                f"</div>",
                unsafe_allow_html=True,
            )

            passed_count = sum(r["status"] == "PASS" for r in record["rule_rows"])
            total_checks = len(record["rule_rows"])
            st.markdown(
                "<div class='ap-summary-strip'>"
                f"<div class='ap-summary-cell'><div class='ap-summary-label'>Total</div>"
                f"<div class='ap-summary-value'>{money(record['total'])}</div></div>"
                f"<div class='ap-summary-cell'><div class='ap-summary-label'>Tax</div>"
                f"<div class='ap-summary-value'>{money(record['tax_amount'])}</div></div>"
                f"<div class='ap-summary-cell'><div class='ap-summary-label'>Confidence</div>"
                f"<div class='ap-summary-value'>{record['confidence_pct']}%</div></div>"
                f"<div class='ap-summary-cell'><div class='ap-summary-label'>Checks</div>"
                f"<div class='ap-summary-value'>{passed_count}/{total_checks}</div></div>"
                "</div>",
                unsafe_allow_html=True,
            )

            vendor = html.escape(record.get("vendor_name") or "Unknown vendor")
            inv_no = html.escape(record.get("invoice_no") or "—")
            po_no = html.escape(record.get("po_number") or "—")
            gstin = html.escape(record.get("gstin") or "—")
            breakdown = [
                f"{label} {money(record.get(key))}"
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
            gst_html = (
                f"<div class='ap-gst-line'>{' &nbsp;|&nbsp; '.join(html.escape(b) for b in breakdown)}</div>"
                if breakdown
                else ""
            )
            st.markdown(
                "<div class='ap-meta-box'>"
                f"<span class='ap-meta-vendor'>{vendor}</span> &nbsp;&middot;&nbsp; "
                f"<span class='ap-mono'>INV {inv_no}</span> &nbsp;&middot;&nbsp; "
                f"<span class='ap-mono'>PO {po_no}</span> &nbsp;&middot;&nbsp; "
                f"<span class='ap-mono'>GSTIN {gstin}</span>"
                f"{gst_html}"
                "</div>",
                unsafe_allow_html=True,
            )

            st.markdown("<div class='ap-section-label'>Rule Checks</div>", unsafe_allow_html=True)
            render_rule_table(record["rule_rows"])

            if record["verdict"] in ("HOLD_FOR_REVIEW", "ESCALATE_REJECT", "REJECTED"):
                st.markdown(
                    "<div class='ap-email-header'>Vendor Follow-up Draft</div>",
                    unsafe_allow_html=True,
                )
                st.code(draft_followup_email(record), language="text")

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
            st.markdown(
                "<div class='ap-empty'>Upload a vendor invoice on the left to extract fields, "
                "reconcile against PO line items, and record the decision in the audit log.</div>",
                unsafe_allow_html=True,
            )

with tab_history:
    st.markdown("<div class='ap-section-label'>Processed Invoices</div>", unsafe_allow_html=True)
    if history:
        st.dataframe(
            [
                {
                    "processed_at": h.get("processed_at"),
                    "filename": h.get("filename"),
                    "invoice_no": h.get("invoice_no"),
                    "po_number": h.get("po_number"),
                    "total": h.get("total"),
                    "verdict": verdict_meta(h.get("verdict"))[1],
                }
                for h in history
            ],
            use_container_width=True,
            hide_index=True,
        )
        downloads(history, history, "history")
        if st.button("Clear history"):
            save_history([])
            st.session_state.results = {}
            st.session_state.upload_key += 1
            st.rerun()
    else:
        st.markdown(
            "<div class='ap-empty'>No invoices recorded yet. Process an invoice under Review Invoice.</div>",
            unsafe_allow_html=True,
        )

with tab_ref:
    st.markdown("<div class='ap-section-label'>Policy & Assumptions</div>", unsafe_allow_html=True)
    st.markdown(
        "- Buyer: Demo Office Pvt Ltd, Karnataka (`29`, GSTIN `29FFFFF6666F1Z6`). Vendor state is read from the first GSTIN on the invoice.\n"
        "- Currency: INR with `₹1.00` rounding tolerance.\n"
        "- Duplicate detection normalizes invoice numbers by stripping separators and leading zeros inside numeric segments (`GOM-2026-187` matches `GOM/2026/0187`).\n"
        "- PO caps include prior billed invoices and earlier approved invoices in the current audit log.\n"
        "- Line-item unit rates, cumulative quantities, and GST slabs are verified against `data/purchase_orders.csv`.\n"
        "- Amount in words is parsed using Indian numbering (`lakh`, `crore`, `thousand`, `hundred`) and compared against the numeric total.\n"
        "- Confidence reflects the share of key header fields extracted (scaled by `0.9` for OCR), not accuracy."
    )
    st.markdown("<div class='ap-section-label'>Approved Vendors & PO Caps</div>", unsafe_allow_html=True)
    st.dataframe(REFERENCE, use_container_width=True, hide_index=True)
    with st.expander(f"PO line items ({sum(len(v) for v in PO_LINES.values())} rows)"):
        rows = [
            {"po_number": po, **vals}
            for po, items in sorted(PO_LINES.items())
            for vals in items.values()
        ]
        st.dataframe(rows, use_container_width=True, hide_index=True)
