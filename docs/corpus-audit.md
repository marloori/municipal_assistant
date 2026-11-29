# Corpus audit

Generated on 2026-11-26 09:28 UTC by:

    uv run python -m municipal_assistant.ingestion.audit data/corpus --manifest fusion_code/FAI_Academy_workshop_5_solution/data/latentia/manifest.expected.json

Do not edit by hand: rerun the command. Method and limits are at the end.

## Summary

- Documents: 12 (clean 12, with warnings 0, rejected 0).
- Pages: 46 (native 39, mixed 1, scanned 6, empty 0). Page kinds: 46/46 pages match the Workshop 5 manifest.
- Findings: critical 0, high 0, medium 0, info 9.
- Text spans quarantined (never indexed): 0.
- OCR-based checks (visibility, text in images): run.

## Documents

| Document | SHA-256 | Manifest | Pages | Native / mixed / scanned | Critical / high / medium / info | Quarantined spans | Status | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Booking a bulky uplift - Latentia.pdf | `0420bbda5f5f` | match | 2 | 2 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 4.4 |
| Central Latentia Recycling Centre - scanned.pdf | `964fa1ef94a0` | match | 4 | 0 / 0 / 4 | 0 / 0 / 0 / 0 | 0 | clean | 7.8 |
| Complaints procedure - Latentia.pdf | `df16e576096d` | match | 2 | 2 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 4.2 |
| Contact us by phone - Latentia - scanned.pdf | `a9329fac224e` | match | 2 | 0 / 0 / 2 | 0 / 0 / 0 / 0 | 0 | clean | 3.4 |
| Housing repairs - Latentia.pdf | `f959c3a2efc6` | match | 3 | 3 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 5.2 |
| Items we collect - Latentia.pdf | `cb80ae2f8c21` | match | 5 | 5 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 9.0 |
| Make a complaint - Latentia.pdf | `1f1ec8cc611e` | match | 5 | 5 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 10.4 |
| Public housing repairs - responsibilities - Latentia.pdf | `ed893a34e878` | match | 5 | 5 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 9.6 |
| Report a missed bin - Latentia.pdf | `344de42650f9` | match | 2 | 2 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 3.4 |
| Road maintenance and reporting - Latentia.pdf | `d17d5a1f0707` | match | 3 | 3 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 5.9 |
| Street lighting and permanent traffic signals - Latentia.pdf | `c91d6ce297b3` | match | 1 | 1 / 0 / 0 | 0 / 0 / 0 / 1 | 0 | clean | 1.7 |
| Written Statement of Services 2025 - Latentia.pdf | `a204bd4edf93` | match | 12 | 11 / 1 / 0 | 0 / 0 / 0 / 0 | 0 | clean | 28.7 |

## Findings that change what is indexed

| Document | Page | Check | Severity | Action | Message | Excerpt |
| --- | --- | --- | --- | --- | --- | --- |
| Booking a bulky uplift - Latentia.pdf | 2 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 05 Oct 2026 Boo` |
| Complaints procedure - Latentia.pdf | 2 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 29 Apr 2026 Mak` |
| Housing repairs - Latentia.pdf | 3 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 11 Sep 2026 06/` |
| Items we collect - Latentia.pdf | 5 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 07 Aug 2026 Nex` |
| Make a complaint - Latentia.pdf | 5 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 29 Apr 2026 Mak` |
| Public housing repairs - responsibilities - Latentia.pdf | 5 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 27 May 2026 Req` |
| Report a missed bin - Latentia.pdf | 2 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 20 Aug 2026 06/` |
| Road maintenance and reporting - Latentia.pdf | 3 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 06 Jul 2026 06/` |
| Street lighting and permanent traffic signals - Latentia.pdf | 1 | unicode.private_use | info | strip | Icon-font characters with no text meaning (removed before indexing) | `page helpful? Yes Yes, but No \uf02f \uf082 \uf0e0 Last updated: 23 Sep 2026 Str` |

## Other findings (reported, content unchanged)

None.

## Page inventory

| Document | Page | Kind | Expected | Visible chars | Invisible chars | Images | Image coverage | OCR lines in images | Tables | Findings |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Booking a bulky uplift - Latentia.pdf | 1 | native | native | 960 | 0 | 0 | 0% | 0 | 0 | 0 |
| Booking a bulky uplift - Latentia.pdf | 2 | native | native | 418 | 0 | 0 | 0% | 0 | 0 | 1 |
| Central Latentia Recycling Centre - scanned.pdf | 1 | scanned | scanned | 0 | 0 | 1 | 100% | 62 | 0 | 0 |
| Central Latentia Recycling Centre - scanned.pdf | 2 | scanned | scanned | 0 | 0 | 1 | 100% | 61 | 0 | 0 |
| Central Latentia Recycling Centre - scanned.pdf | 3 | scanned | scanned | 0 | 0 | 1 | 100% | 68 | 0 | 0 |
| Central Latentia Recycling Centre - scanned.pdf | 4 | scanned | scanned | 0 | 0 | 1 | 100% | 5 | 0 | 0 |
| Complaints procedure - Latentia.pdf | 1 | native | native | 1710 | 0 | 0 | 0% | 0 | 0 | 0 |
| Complaints procedure - Latentia.pdf | 2 | native | native | 1057 | 0 | 0 | 0% | 0 | 0 | 1 |
| Contact us by phone - Latentia - scanned.pdf | 1 | scanned | scanned | 0 | 0 | 1 | 100% | 38 | 0 | 0 |
| Contact us by phone - Latentia - scanned.pdf | 2 | scanned | scanned | 0 | 0 | 1 | 100% | 5 | 0 | 0 |
| Housing repairs - Latentia.pdf | 1 | native | native | 374 | 0 | 1 | 0% | 0 | 0 | 0 |
| Housing repairs - Latentia.pdf | 2 | native | native | 1719 | 0 | 1 | 0% | 0 | 0 | 0 |
| Housing repairs - Latentia.pdf | 3 | native | native | 707 | 0 | 2 | 1% | 1 | 0 | 1 |
| Items we collect - Latentia.pdf | 1 | native | native | 787 | 0 | 0 | 0% | 0 | 1 | 0 |
| Items we collect - Latentia.pdf | 2 | native | native | 1190 | 0 | 0 | 0% | 0 | 1 | 0 |
| Items we collect - Latentia.pdf | 3 | native | native | 1116 | 0 | 0 | 0% | 0 | 1 | 0 |
| Items we collect - Latentia.pdf | 4 | native | native | 1129 | 0 | 0 | 0% | 0 | 1 | 0 |
| Items we collect - Latentia.pdf | 5 | native | native | 693 | 0 | 0 | 0% | 0 | 1 | 1 |
| Make a complaint - Latentia.pdf | 1 | native | native | 1049 | 0 | 0 | 0% | 0 | 0 | 0 |
| Make a complaint - Latentia.pdf | 2 | native | native | 1657 | 0 | 0 | 0% | 0 | 0 | 0 |
| Make a complaint - Latentia.pdf | 3 | native | native | 2076 | 0 | 0 | 0% | 0 | 0 | 0 |
| Make a complaint - Latentia.pdf | 4 | native | native | 2103 | 0 | 0 | 0% | 0 | 0 | 0 |
| Make a complaint - Latentia.pdf | 5 | native | native | 367 | 0 | 0 | 0% | 0 | 0 | 1 |
| Public housing repairs - responsibilities - Latentia.pdf | 1 | native | native | 1563 | 0 | 0 | 0% | 0 | 0 | 0 |
| Public housing repairs - responsibilities - Latentia.pdf | 2 | native | native | 1219 | 0 | 0 | 0% | 0 | 0 | 0 |
| Public housing repairs - responsibilities - Latentia.pdf | 3 | native | native | 1247 | 0 | 0 | 0% | 0 | 0 | 0 |
| Public housing repairs - responsibilities - Latentia.pdf | 4 | native | native | 1402 | 0 | 0 | 0% | 0 | 0 | 0 |
| Public housing repairs - responsibilities - Latentia.pdf | 5 | native | native | 484 | 0 | 0 | 0% | 0 | 0 | 1 |
| Report a missed bin - Latentia.pdf | 1 | native | native | 969 | 0 | 0 | 0% | 0 | 0 | 0 |
| Report a missed bin - Latentia.pdf | 2 | native | native | 509 | 0 | 0 | 0% | 0 | 0 | 1 |
| Road maintenance and reporting - Latentia.pdf | 1 | native | native | 1259 | 0 | 0 | 0% | 0 | 0 | 0 |
| Road maintenance and reporting - Latentia.pdf | 2 | native | native | 1927 | 0 | 0 | 0% | 0 | 0 | 0 |
| Road maintenance and reporting - Latentia.pdf | 3 | native | native | 271 | 0 | 0 | 0% | 0 | 0 | 1 |
| Street lighting and permanent traffic signals - Latentia.pdf | 1 | native | native | 878 | 0 | 0 | 0% | 0 | 0 | 1 |
| Written Statement of Services 2025 - Latentia.pdf | 1 | native | native | 237 | 0 | 1 | 1% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 2 | native | native | 871 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 3 | native | native | 2606 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 4 | native | native | 2346 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 5 | native | native | 2249 | 0 | 0 | 0% | 0 | 2 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 6 | native | native | 2723 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 7 | native | native | 2436 | 0 | 0 | 0% | 0 | 1 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 8 | native | native | 2890 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 9 | native | native | 2371 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 10 | native | native | 2758 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 11 | native | native | 740 | 0 | 0 | 0% | 0 | 0 | 0 |
| Written Statement of Services 2025 - Latentia.pdf | 12 | mixed | mixed | 459 | 0 | 3 | 37% | 23 | 0 | 0 |

## Method

Each PDF is opened from its bytes. The checks, in order:

1. **File**: size, `%PDF-` signature, parsing, password, page count (failures reject the file). Then active content (JavaScript, launch actions, embedded files, forms), link schemes and domains, hidden layers, and the content rules on metadata, bookmarks, annotations and form fields. None of this is executed or indexed.
2. **Hidden text** on every text span (PyMuPDF `get_texttrace`): invisible render mode, opacity below 0.1, hidden layer, font below 3.0 pt, position outside the page; then contrast with the rendered pixels (WCAG ratio below 1.3); then visibility: a line with at least 4 words is quarantined when fewer than 20% of its words appear in the OCR of the rendered page (200 DPI), and reported below 50%.
3. **Content rules** on the text layer and on text recognised inside images: instruction overrides, role changes, prompt vocabulary, chat-template markup, requests for secrets, tool-call syntax, exfiltration images, script, SQL and shell code, base64 payloads (decoded and re-checked), invisible Unicode (tag characters decoded, bidi controls, zero-width and control characters).
4. **Inventory**: visible characters, image coverage and OCR lines inside images decide the page kind (native, mixed, scanned, empty); PyMuPDF `find_tables` counts native tables.

Policy (decision D-007): only unusable files are rejected; flagged text is quarantined at span level, invisible characters are stripped, and the rest of the document stays searchable.

## Limits

- The content rules catch literal forms; a paraphrased instruction can pass. Retrieved text is therefore always treated as untrusted data in the prompts.
- The visibility check depends on OCR quality: small or low-contrast text that OCR misses is reported (partly rendered) for a human to judge.
- Text hidden inside images (steganography, near-invisible pixels) is out of scope.
- `find_tables` sees only native tables; tables drawn as images are counted in Step 2 from OCR.
