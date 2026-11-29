# Extraction evaluation (Step 2a)

Generated on 2026-11-26 09:48 UTC by:

    uv run python -m municipal_assistant.ingestion.evaluate_extraction data/corpus --references fusion_code/FAI_Academy_workshop_5_solution/data/latentia

References: Workshop 5 `quality_evidence.json` and `table_annotations.json`, checked by hand for these PDFs. The pipeline never reads them. Do not edit by hand: rerun the command.

## Summary

- Evidence cases: 20 (pass 14, pass with tolerance 5, fail 1).
  Tolerance means a term matched only ignoring spaces, or a table row was found as text on one line without table structure.
- Documents: 12; pages: 46; furniture lines removed: 189.

## Evidence cases

| Case | Document | Pages | Result | Notes |
| --- | --- | --- | --- | --- |
| phone.contacts.core-hours | Contact us by phone - Latentia - scanned.pdf | [1] | pass | exact; exact; exact |
| phone.contacts-emergency-and-accessibility | Contact us by phone - Latentia - scanned.pdf | [1] | pass | exact; exact; exact |
| written-statement-language-lines | Written Statement of Services 2025 - Latentia.pdf | [12] | pass | exact; exact; exact; exact; exact |
| written-statement-contact-options | Written Statement of Services 2025 - Latentia.pdf | [12] | pass | exact; exact; exact |
| recycling-opening-hours | Central Latentia Recycling Centre - scanned.pdf | [1] | pass | exact; exact |
| recycling-chemical-safety | Central Latentia Recycling Centre - scanned.pdf | [2] | pass | exact |
| recycling-vehicle-and-child-conditions | Central Latentia Recycling Centre - scanned.pdf | [3] | pass | exact; exact; exact; exact |
| bulky-items-bag-units | Items we collect - Latentia.pdf | [1, 2] | pass | exact: row in table 'Bulky uplift item list' |
| bulky-items-e-bike | Items we collect - Latentia.pdf | [1, 2, 3, 4, 5] | pass | exact: row in table 'Bulky uplift item list' |
| recycling-mattresses-continuation | Central Latentia Recycling Centre - scanned.pdf | [1, 2] | fail | missing: row not found: ['Mattresses', 'Yes'] |
| recycling-empty-paint-cans | Central Latentia Recycling Centre - scanned.pdf | [2] | pass (tolerant) | relaxed: strings on one line, no table structure |
| recycling-paint-disposal-conditions | Central Latentia Recycling Centre - scanned.pdf | [2] | pass (tolerant) | relaxed: strings on one line, no table structure |
| recycling-car-access | Central Latentia Recycling Centre - scanned.pdf | [3] | pass (tolerant) | relaxed: strings on one line, no table structure |
| recycling-hire-vehicles | Central Latentia Recycling Centre - scanned.pdf | [3] | pass (tolerant) | relaxed: strings on one line, no table structure |
| recycling-large-vans | Central Latentia Recycling Centre - scanned.pdf | [3] | pass (tolerant) | relaxed: strings on one line, no table structure |
| repairs-target-times-note | Written Statement of Services 2025 - Latentia.pdf | [5] | pass | exact: row in table '6.8 Repair Target Times'; exact: row in table '6.8 Repair Target Times'; exact: row in table '6.8 Repair Target Times' |
| repairs-communal-phone-numbers | Written Statement of Services 2025 - Latentia.pdf | [5] | pass | exact: row in table '6.9 How to report a communal repair'; exact: row in table '6.9 How to report a communal repair' |
| directorate-repairs-responsibilities | Public housing repairs - responsibilities - Latentia.pdf | [1, 2, 3, 4, 5] | pass | exact; exact |
| complaints-stages-and-deadlines | Complaints procedure - Latentia.pdf | [1, 2] | pass | exact; exact; exact |
| missed-bin-requirements-and-deadline | Report a missed bin - Latentia.pdf | [1, 2] | pass | exact; exact; exact; exact; exact |

## Tables

Expected rows come from the Workshop 5 annotations; found rows are the raw rows PyMuPDF detected on that page (before header removal and row merging). Tables inside scanned images have no native table: their rows are only OCR text (see the evidence cases and Step 2b).

| Document | Page | Reference | Expected (cols x rows) | Found (cols x rows) |
| --- | --- | --- | --- | --- |
| Written Statement of Services 2025 - Latentia.pdf | 5 | 6.8 Repair Target Times | 3 x 4 | 3 x 4, 3 x 2 |
| Written Statement of Services 2025 - Latentia.pdf | 5 | 6.9 How to report a communal repair | 3 x 2 | 3 x 4, 3 x 2 |
| Written Statement of Services 2025 - Latentia.pdf | 7 | 9.6 Payment Methods | 2 x 5 | 2 x 5 |
| Items we collect - Latentia.pdf | 1 | Bulky uplift item list | 3 x 3 | 3 x 3 |
| Items we collect - Latentia.pdf | 2 | Bulky uplift item list | 3 x 19 | 3 x 20 |
| Items we collect - Latentia.pdf | 3 | Bulky uplift item list | 3 x 17 | 3 x 18 |
| Items we collect - Latentia.pdf | 4 | Bulky uplift item list | 3 x 21 | 3 x 22 |
| Items we collect - Latentia.pdf | 5 | Bulky uplift item list | 3 x 3 | 3 x 3 |
| Central Latentia Recycling Centre - scanned.pdf | 1 | Accepted materials | 3 x 21 | scanned: OCR text only |
| Central Latentia Recycling Centre - scanned.pdf | 2 | Accepted materials | 3 x 17 | scanned: OCR text only |
| Central Latentia Recycling Centre - scanned.pdf | 2 | Materials not accepted | 2 x 6 | scanned: OCR text only |
| Central Latentia Recycling Centre - scanned.pdf | 3 | Vehicle access | 4 x 11 | scanned: OCR text only |

## Documents

| Document | Title | Pages | Headings | Paragraphs | Tables | Image text | Furniture removed | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Booking a bulky uplift - Latentia.pdf | Booking a bulky uplift - Latentia | 2 | 14 | 8 | 0 | 0 | 10 | 4.2 |
| Central Latentia Recycling Centre - scanned.pdf | Central Latentia Recycling Centre - scanned | 4 | 0 | 20 | 4 | 0 | 11 | 7.7 |
| Complaints procedure - Latentia.pdf | Complaints procedure - Latentia | 2 | 11 | 17 | 0 | 0 | 10 | 4.1 |
| Contact us by phone - Latentia - scanned.pdf | Contact us by phone - Latentia - scanned | 2 | 0 | 30 | 0 | 0 | 4 | 3.3 |
| Housing repairs - Latentia.pdf | Housing repairs - Latentia | 3 | 19 | 10 | 0 | 0 | 15 | 5.4 |
| Items we collect - Latentia.pdf | Items we collect - Latentia | 5 | 15 | 8 | 1 | 0 | 25 | 9.2 |
| Make a complaint - Latentia.pdf | Make a complaint - Latentia | 5 | 28 | 31 | 0 | 0 | 25 | 10.6 |
| Public housing repairs - responsibilities - Latentia.pdf | Public housing repairs - responsibilities - Latentia | 5 | 30 | 24 | 0 | 0 | 25 | 9.6 |
| Report a missed bin - Latentia.pdf | Report a missed bin - Latentia | 2 | 10 | 14 | 0 | 0 | 10 | 3.5 |
| Road maintenance and reporting - Latentia.pdf | Road maintenance and reporting - Latentia | 3 | 11 | 17 | 0 | 0 | 15 | 5.8 |
| Street lighting and permanent traffic signals - Latentia.pdf | Street lighting and permanent traffic signals - Latentia | 1 | 7 | 6 | 0 | 0 | 5 | 2.2 |
| Written Statement of Services 2025 - Latentia.pdf | Written Statement of Services 2025 - Latentia | 12 | 36 | 107 | 3 | 5 | 34 | 28.9 |
