# Zamp PS-1 Invoice Copilot

**Live App:** https://zamp-copilot-neecgbzdhyn5fpo9prbdra.streamlit.app

## Problem Statement

Accounts Payable teams reviewing Indian GST invoices manually have to verify vendor master approval, GSTIN state regime (CGST/SGST vs IGST), PO caps across split/partial invoices, line-item unit rates and GST slabs, amount-in-words consistency, and disguised duplicate invoice numbers. Mistakes lead to overbilling, duplicate payouts, and ITC compliance errors.

Zamp PS-1 Invoice Copilot automates this end-to-end review with deterministic rule checks, transparent audit notes, and auto-drafted vendor follow-up emails for exceptions.

## Architecture Flow

```text
PDF/Image -> pymupdf/pdfplumber/OCR -> Rules Engine -> Audit Export
```

1. **Extraction (`extract.py`)**:
   - Extracts PDF text via `pymupdf` (`fitz`) first, falling back to `pdfplumber` and `pypdf`.
   - Falls back to `pytesseract` OCR or Gemini Vision (`google-genai`, when `GEMINI_API_KEY` / `GOOGLE_API_KEY` is configured) **only** when selectable text is truly empty.
   - Logs real exceptions into `extraction_errors` and the **Extracted text** expander instead of silently swallowing errors.
   - Parses Indian GST totals (`Gross total`, `Less discount`, `Taxable value`, `Add CGST/SGST/IGST`, signed `Round off`, `TOTAL (INR)`), structured line items, and Indian-numbered `Amount in words`.
2. **Rules Engine (`rules.py`)**:
   - Buyer assumption: **Demo Office Pvt Ltd** in Karnataka (`29`, GSTIN `29FFFFF6666F1Z6`).
   - Runs 11 deterministic checks per invoice (including recalculated line totals, PO discount and GST amounts): Approved vendor, PO match, `Subtotal + tax + round_off = total`, GST regime, Normalized duplicate detection (strips separators and leading zeros inside numeric segments), PO cap (split billing with exact overage), Extraction confidence, Line-item rate / cumulative qty / GST rate check against `data/purchase_orders.csv`, and Amount in words vs numeric total.
3. **Dashboard & Audit Export (`app.py`)**:
   - Three pages (Review invoice, Audit log, POs and rules) with Guidelines and Help buttons.
   - Upload with a confirmation pop-up, run log beside it, verdict and next step below.
   - Summary counts and Approved Value are on the Audit log page.
   - Drafts a vendor email for vendor-facing failures; internal issues are kept out.
   - Demo only: no login, and history is shared by everyone using the app.

## 10-PDF Evaluation Matrix

> Recorded with the earlier 9-check version. Two checks (line totals and discount, GST amount) were added later; re-run to confirm.

Evaluated sequentially (`01` → `10`) with accumulating session history against the test set in `data/purchase_orders.csv`:

| Filename | `invoice_no` | PO | Total (INR) | Checks | Verdict | Exact Catch Reason |
| --- | --- | --- | ---: | :---: | --- | --- |
| `01_clean_match.pdf` | `GOM/2026/0187` | `PO-3001` | 98,674.00 | 9/9 | `AUTO_APPROVE` | All 9 checks passed (13 lines match `PO-3001`) |
| `02_partial_first.pdf` | `SFW-101` | `PO-3003` | 546,080.00 | 9/9 | `AUTO_APPROVE` | Valid partial billing under ₹902,169.00 PO cap |
| `03_split_overbill.pdf` | `SFW-102` | `PO-3003` | 398,569.00 | 7/9 | `HOLD_FOR_REVIEW` | PO cap exceeded by ₹42,480.00 (₹944,649.00 vs ₹902,169.00); `Office Chair` cumulative qty 120 vs PO 100 |
| `04_hidden_duplicate.pdf` | `GOM-2026-187` | `PO-3001` | 98,674.00 | 6/9 | `ESCALATE_REJECT` | Normalized duplicate matches `GOM/2026/0187`; PO cap exceeded by ₹98,673.80; doubled cumulative item quantities |
| `05_scanned_no_po.pdf` | `None` | `None` | — | 0/9 | `HOLD_FOR_REVIEW` | `NO_TEXT` (scanned image-only PDF; OCR/Vision fallback errors logged) |
| `06_rate_mismatch.pdf` | `TN/2026/0460` | `PO-3002` | 382,851.00 | 8/9 | `HOLD_FOR_REVIEW` | `USB Mouse`: rate ₹625.00 vs PO ₹500.00, qty 32 vs PO 40 |
| `07_unknown_vendor.pdf` | `QD-77` | `None` | 401,383.00 | 5/9 | `ESCALATE_REJECT` | Unapproved vendor GSTIN `29DDDDD4444D1Z4`; no PO on file |
| `08_missing_number.pdf` | `None` | `PO-3007` | 98,674.00 | 8/9 | `HOLD_FOR_REVIEW` | Invoice number not found |
| `09_bundled.pdf` | `GOM/2026/0199` | `PO-3008` | 99,371.00 | 7/9 | `HOLD_FOR_REVIEW` | Unmatched/bundled item (`Office supplies - balance of order`); PO cap exceeded by ₹2,856.80 (incl. ₹2,160.00 prior billing) |
| `10_wrong_gst_and_words.pdf` | `GOM/2026/0203` | `PO-3009` | 99,166.00 | 6/9 | `HOLD_FOR_REVIEW` | `Toilet Soap Bar` GST 18% vs PO 5%; Amount in words ₹49,583.00 vs numeric total ₹99,166.00; PO cap exceeded by ₹491.80 |

## Tradeoffs & Next Steps

- **Current choice — Streamlit:** Fast Python-native prototyping with zero frontend build step, simple Streamlit Cloud deployment, and tight integration with `pymupdf` / `pdfplumber` and rule checks.
- **Limitations:** File-backed `history.json` is single-node and ephemeral on Streamlit Cloud restarts; scanned PDFs require system `tesseract-ocr` or a configured Gemini API key; line-item regex parsing targets structured tabular GST layouts.
- **Production Next Steps:**
  - Migrate the extraction + rules pipeline behind a **FastAPI** backend service with a **React / Lovable** frontend for richer multi-user approval queues and inline PDF bounding-box highlights.
  - Replace `history.json` and CSV master files with a persistent **PostgreSQL** database (full vendor/PO ledger, idempotency keys, role-based access control, and immutable audit logs).
  - Add async OCR/VLM extraction workers (with confidence thresholds and human-in-the-loop corrections) plus ERP/email webhooks to dispatch approved vendor follow-ups automatically.

## Local Setup

```bash
pip install -r requirements.txt
streamlit run app.py
```
