# Sample documents

Invented companies, invented figures. Rebuild with `python -m evaluation.samples ../samples` from `backend/`.

| File | What it is | What should happen |
|---|---|---|
| oakfield-invoice.pdf | Digital PDF, 5 lines | Clean |
| oakfield-resent.pdf | The same invoice exported again | Flagged as a duplicate |
| granite-wrong-total.pdf | Total does not equal subtotal plus tax | Error on the total |
| lindner-rechnung.pdf | German labels, 1.234,56 number format | Clean |
| beacon-no-number.pdf | No invoice number printed | Number left empty and flagged |
| karnaphuli-scanned.pdf | Scanned pages without a text layer, 70 lines | OCR, lines joined across pages |
| padma-photo.jpg | Tilted, blurred, unevenly lit | OCR with straightening |
| silverline.png | Ordinary scan | OCR |
| three-invoices.tiff | One TIFF, three invoices | Three records |
| meridian-invoice-form.xlsx | Workbook used as an invoice form | One record with line items |
| march-invoices.pdf | 12 invoices in one PDF | 12 records |
| march-register.xlsx | The register for that PDF | Cross-check finds: 3871399 total off by 90.00, A685689 date off by three days, 2023-0374 number mistyped, INV/2026/04/0785 missing from the register, INV-90210 only in the register |
| kingsway-statement.pdf | Supplier statement, 18 invoices in a table | 18 records |
| ledger-export.csv | Semicolons, decimal commas, Windows-1252 | Cross-check finds: KP-4128 off by 10.00, KP-4177 missing |
| problem-files/ | Cut short, empty, misnamed, damaged, password protected | Each fails with its own explanation |
