"""One-off script to generate the MFR_DTL mapping fix presentation."""

from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt, RGBColor
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


def set_cell_shading(cell, fill_hex: str) -> None:
    shading = OxmlElement("w:shd")
    shading.set(qn("w:fill"), fill_hex)
    cell._tc.get_or_add_tcPr().append(shading)


def add_bullet(doc, text, level=0):
    p = doc.add_paragraph(text, style="List Bullet")
    p.paragraph_format.left_indent = Inches(0.25 + level * 0.25)
    return p


def add_numbered(doc, text):
    return doc.add_paragraph(text, style="List Number")


def add_heading(doc, text, level=1):
    return doc.add_heading(text, level=level)


def add_table(doc, headers, rows, header_fill="1F4E79"):
    table = doc.add_table(rows=1 + len(rows), cols=len(headers))
    table.style = "Table Grid"
    hdr = table.rows[0].cells
    for i, h in enumerate(headers):
        hdr[i].text = h
        set_cell_shading(hdr[i], header_fill)
        for p in hdr[i].paragraphs:
            for run in p.runs:
                run.font.bold = True
                run.font.color.rgb = RGBColor(255, 255, 255)
    for r_idx, row in enumerate(rows):
        cells = table.rows[r_idx + 1].cells
        for c_idx, val in enumerate(row):
            cells[c_idx].text = str(val)
    return table


def build_document() -> Document:
    doc = Document()

    # Title
    title = doc.add_paragraph()
    title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = title.add_run(
        "SRDC Manufacturer Cleanup Issue\n"
        "MFR_DTL Mapping Not Applied (GENERIC VENDOR-PVCPA)"
    )
    run.bold = True
    run.font.size = Pt(22)
    run.font.color.rgb = RGBColor(31, 78, 121)

    sub = doc.add_paragraph()
    sub.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_run = sub.add_run("Spend Report Data Cleaning (SRDC) — Team Meeting Brief")
    sub_run.font.size = Pt(14)
    sub_run.italic = True

    meta = doc.add_paragraph()
    meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    meta.add_run("Date: June 1, 2026\n").font.size = Pt(11)
    meta.add_run("Component: srdc_app / ai_manufacturer_cleanup_engine.py").font.size = Pt(11)

    doc.add_page_break()

    # 1. Agenda
    add_heading(doc, "1. Agenda", 1)
    for item in [
        "Issue summary and business impact",
        "Example that triggered the investigation",
        "Root cause analysis",
        "Solution implemented",
        "Code changes and expected behavior after fix",
        "Deployment and validation steps",
    ]:
        add_bullet(doc, item)

    doc.add_page_break()

    # 2. Issue Summary
    add_heading(doc, "2. Issue Summary", 1)
    doc.add_paragraph(
        "Invoice detail lines with manufacturer names that exist in the RPAO.MFR_DTL mapping "
        "table were not being cleaned by the Python RPA cleanup engine. Instead, those detail "
        "IDs were sent to the AI service for manufacturer resolution."
    )
    add_heading(doc, "Business impact", 2)
    for item in [
        "Unnecessary AI API calls for records that already have a defined clean manufacturer mapping.",
        "Delayed processing and higher cost for lines that RPA should resolve locally.",
        "Incorrect line status (AI-PENDING) instead of RC-RPA when a mapping exists.",
        "Data inconsistency between MFR_DTL reference data and applied CLN_MFR_AI_NM values.",
    ]:
        add_bullet(doc, item)

    # 3. Example
    add_heading(doc, "3. Reported Example", 1)
    doc.add_paragraph(
        "The following mapping exists in RPAO.MFR_DTL but was not applied during RPA processing:"
    )
    add_table(
        doc,
        ["MFR_NM (Unclean)", "CLN_MFR_NM (Expected Clean Name)"],
        [["GENERIC VENDOR-PVCPA", "GENERIC CONDUIT/CONDUIT FITTINGS"]],
    )
    doc.add_paragraph()
    doc.add_paragraph("Invoice detail line:")
    add_table(
        doc,
        ["Field", "Value"],
        [
            ["MFR_NM", "GENERIC VENDOR-PVCPA"],
            ["Expected CLN_MFR_AI_NM", "GENERIC CONDUIT/CONDUIT FITTINGS"],
            ["Expected IVCE_LNE_STAT", "RC-RPA"],
            ["Actual behavior (before fix)", "Detail sent to AI service (AI-PENDING)"],
        ],
    )

    doc.add_page_break()

    # 4. Expected flow
    add_heading(doc, "4. How Manufacturer Cleanup Is Supposed to Work", 1)
    doc.add_paragraph(
        "For each invoice detail line, clean_up_engine() calls get_clean_manufacturer(), "
        "which runs a stepwise pipeline:"
    )
    for step in [
        "Steps 1–2: Match APN/UPC against MDM item master",
        "Steps 4–5: Match MFR_NM or description against RPAO.MFR_DTL + Excel mapping (get_clean_manufacturer_from_mgf)",
        "Step 6: If result is generic/special, try PO manufacturer fallback",
        "Step 7: Description keyword list lookup",
        "Default: Config.DEFAULT_MANUFACTURER",
    ]:
        add_numbered(doc, step)

    doc.add_paragraph(
        "For GENERIC VENDOR-PVCPA, Steps 4–5 should match MFR_NM in MFR_DTL and return "
        "GENERIC CONDUIT/CONDUIT FITTINGS without calling AI."
    )

    doc.add_page_break()

    # 5. Root cause
    add_heading(doc, "5. Root Cause Analysis", 1)

    add_heading(doc, "Root Cause #1 — ExcludedCleanMFR logic (Primary)", 2)
    doc.add_paragraph(
        "After a successful MFR_DTL match, the clean manufacturer "
        "GENERIC CONDUIT/CONDUIT FITTINGS is a member of the ExcludedCleanMFR list. "
        "That list was designed for heuristic/generic assignments (e.g., GENERIC WIRE, LOT) "
        "to trigger Step 6 PO manufacturer retry — not for explicit MFR_DTL mappings."
    )
    doc.add_paragraph("What happened in code:")
    for item in [
        "get_clean_manufacturer_from_mgf() correctly found the mapping in MFR_DTL.",
        "The returned clean name GENERIC CONDUIT/CONDUIT FITTINGS is in ExcludedCleanMFR.",
        "Step 6 PO retry logic ran because the clean name was treated as 'incomplete'.",
        "After PO retry, is_ai_call_needed was set back to True.",
        "update_trkg_and_dtl() wrote AI-PENDING and queued the detail for the AI service.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "Root Cause #2 — SQL vs in-memory matching mismatch (Secondary)", 2)
    doc.add_paragraph(
        "get_clean_mfg_data() loaded MFR_DTL rows using exact MFR_NM IN (...) SQL, "
        "while get_clean_manufacturer_from_mgf() compares normalized values "
        "(uppercase, spaces removed). If invoice MFR_NM had extra spaces or formatting "
        "difences from the database, the row might not load and the match would never run."
    )

    add_table(
        doc,
        ["Layer", "Before fix", "Problem"],
        [
            ["SQL lookup", "MFR_NM IN ('GENERIC VENDOR-PVCPA')", "Exact string match only"],
            ["Python match", "GENERICVENDOR-PVCPA (spaces removed)", "Normalization mismatch possible"],
        ],
    )

    doc.add_page_break()

    # 6. Solution
    add_heading(doc, "6. Solution", 1)
    doc.add_paragraph(
        "Two coordinated changes were made in ai_manufacturer_cleanup_engine.py:"
    )

    add_heading(doc, "6.1 Treat explicit MFR_DTL matches as final", 2)
    for item in [
        "Introduced mgf_mapping_matched flag when Steps 4–5 return a clean manufacturer.",
        "Set is_ai_call_needed = False when mapping table match succeeds.",
        "Skip ExcludedCleanMFR / Step 6 PO retry when mgf_mapping_matched is True.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "6.2 Align SQL lookup with Python normalization", 2)
    for item in [
        "Added normalize_mfr_key() helper: uppercase, trim, remove spaces, strip leading non-alphanumeric.",
        "Updated get_clean_mfg_data() SQL to compare normalized keys:",
        "  UPPER(REPLACE(LTRIM(RTRIM(MFR_NM)), ' ', '')) IN (...)",
        "Updated get_clean_manufacturer_from_mgf() to use the same normalize_mfr_key() function.",
    ]:
        add_bullet(doc, item)

    doc.add_page_break()

    # 7. Code changes
    add_heading(doc, "7. Code Changes Summary", 1)
    add_table(
        doc,
        ["Function / Area", "Change"],
        [
            ["normalize_mfr_key() (new)", "Shared normalization for MFR_DTL lookup and matching"],
            ["get_clean_mfg_data()", "SQL WHERE uses normalized MFR_NM and CLN_MFR_NM keys"],
            ["get_clean_manufacturer_from_mgf()", "Uses normalize_mfr_key() for in_mfr and in_desc"],
            ["get_clean_manufacturer()", "mgf_mapping_matched flag; is_ai_call_needed=False on match; skip ExcludedCleanMFR PO retry"],
        ],
    )

    add_heading(doc, "Before vs After", 2)
    add_table(
        doc,
        ["Scenario", "Before Fix", "After Fix"],
        [
            [
                "MFR_NM = GENERIC VENDOR-PVCPA\nMapping exists in MFR_DTL",
                "Sent to AI (AI-PENDING)",
                "Cleaned by RPA (RC-RPA)\nCLN_MFR_AI_NM = GENERIC CONDUIT/CONDUIT FITTINGS",
            ],
            [
                "Heuristic generic (GENERIC WIRE, LOT)",
                "Step 6 PO retry still runs",
                "Unchanged — Step 6 still applies",
            ],
            [
                "MFR_NM with extra spaces vs DB",
                "Row may not load from SQL",
                "Normalized SQL lookup finds row",
            ],
        ],
    )

    doc.add_page_break()

    # 8. Deployment
    add_heading(doc, "8. Deployment & Validation", 1)
    add_heading(doc, "Deployment steps", 2)
    for item in [
        "Deploy updated ai_manufacturer_cleanup_engine.py to the SRDC environment.",
        "Restart the SRDC Django service on the VM.",
        "Re-run cleanup for affected invoice header(s) or allow queue reprocessing.",
    ]:
        add_numbered(doc, item)

    add_heading(doc, "Validation checklist", 2)
    for item in [
        "Confirm MFR_DTL contains mapping: GENERIC VENDOR-PVCPA → GENERIC CONDUIT/CONDUIT FITTINGS.",
        "Process a test header with that MFR_NM on an invoice detail line.",
        "Verify CLN_MFR_AI_NM = GENERIC CONDUIT/CONDUIT FITTINGS on the detail row.",
        "Verify IVCE_LNE_STAT = RC-RPA (not AI-PENDING).",
        "Verify detail ID is NOT sent to the AI service.",
        "Review tracing logs for Matched / Step 4-5 MFR_NM in MappingData entries.",
    ]:
        add_bullet(doc, item)

    add_heading(doc, "Scope note", 2)
    doc.add_paragraph(
        "This fix was applied to srdc_app (current cleanup engine). "
        "historical_run_cleanup_engine.py in hist_srdc_app was not modified in this change. "
        "Apply the same pattern there if historical runs show the same behavior."
    )

    doc.add_page_break()

    # 9. Q&A
    add_heading(doc, "9. Discussion / Q&A", 1)
    for q in [
        "Should ExcludedCleanMFR be narrowed so explicit MFR_DTL clean names are never treated as incomplete?",
        "Do we need to backfill/reprocess invoice lines previously sent to AI incorrectly?",
        "Should the historical cleanup engine receive the same fix?",
        "Are there other GENERIC VENDOR-* mappings affected by the same pattern?",
    ]:
        add_bullet(doc, q)

    doc.add_paragraph()
    closing = doc.add_paragraph()
    closing.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cr = closing.add_run("End of presentation")
    cr.italic = True
    cr.font.size = Pt(12)

    return doc


def main():
    out_path = Path(__file__).resolve().parent / "MFR_DTL_Generic_Vendor_Mapping_Fix_Presentation.docx"
    doc = build_document()
    doc.save(out_path)
    print(f"Created: {out_path}")


if __name__ == "__main__":
    main()
