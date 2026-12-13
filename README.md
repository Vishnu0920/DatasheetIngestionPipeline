# DatasheetIngestionPipeline

Deterministic PDF-to-Excel ingestion, extracted from `ingestion_pipeline_2`.
It reads labelled datasheet tables and creates a five-sheet product catalogue
with PDF/page provenance. Extraction uses fixed Python rules and requires no LLM
or API key.

The repository contains the ingestion code, optional manual-mapping templates and
the generated [Excel catalogue](output/products.xlsx). The diagram below also
documents the downstream catalogue-agent flow; the chat agent code is outside
this repository's scope.

## Quick start

Run commands from this repository's root after cloning it.

### 1. Check prerequisites

- Python 3.11+; tested with Windows Python 3.14.11.
- For Excel regeneration: Node.js and the Codex-provided `@oai/artifact-tool`
  runtime; tested with Node 24.22.1 and artifact-tool 2.8.148.
- The original PDFs, supplied locally.

**Excel runtime requirement:** `@oai/artifact-tool` is supplied by the Codex
runtime and is not bundled here or installed by `requirements.txt`. The pipeline
detects the standard Codex runtime automatically. If that runtime is unavailable,
the Python-only extraction command below still works; the committed Excel file
can also be opened without running the pipeline.

### 2. Create a Python environment

Windows PowerShell, using a standard Windows Python installation:

```powershell
python3.14 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

If your Python executable is named `python` rather than `python3.14`, use that
command for the first line. It must be Python 3.11 or newer. Calling the virtual
environment's interpreter directly avoids PowerShell activation-policy issues.

macOS/Linux:

```bash
python3 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

### 3. Supply the datasheets

Place PDFs in `datasheets/`, or pass an existing folder through `--input`.
The scan is not recursive. PDFs are intentionally ignored by Git and are not
included in this repository.

### 4. Generate the Excel catalogue

With the Excel runtime available:

```powershell
.\.venv\Scripts\python.exe .\run_pipeline.py
```

Or specify the PDF folder explicitly:

```powershell
.\.venv\Scripts\python.exe .\run_pipeline.py --input "C:\path\to\datasheets"
```

macOS/Linux uses the same options:

```bash
./.venv/bin/python ./run_pipeline.py --input /path/to/datasheets
```

Default input is this repository's `datasheets/`; default output is `output/`.
Default paths are resolved relative to the script, while explicit relative
arguments are resolved from the terminal's working directory.

### Python-only extraction

This does not require Node.js or the Excel runtime:

```powershell
.\.venv\Scripts\python.exe .\run_pipeline.py --input "C:\path\to\datasheets" --extract-only --output .\output_json
```

It generates typed records, schema and a validation report, without generating
a workbook. Use a separate output folder so it cannot mix fresh JSON with an
older `products.xlsx`.

### Select an Excel runtime explicitly

The default runtime is detected beneath:

```text
~/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/
    bin/node.exe                 # bin/node on macOS/Linux
    node_modules/@oai/artifact-tool/
```

For a compatible runtime stored elsewhere:

```powershell
.\.venv\Scripts\python.exe .\run_pipeline.py --input .\datasheets --node "C:\path\to\node.exe" --node-modules "C:\path\to\node_modules"
```

The node_modules directory must already contain `@oai/artifact-tool`.
`ARTIFACT_NODE` and `ARTIFACT_NODE_MODULES` provide equivalent environment-variable
overrides. The pipeline does not download or modify that runtime.

## Generated outputs

| File | Contents | Committed? |
| --- | --- | --- |
| output/products.xlsx | Five-sheet product catalogue | Yes |
| output/schema.json | Column definitions, Spec Type groups, class rules and bounds | No; regenerated |
| output/records.json | Source observations, parsed values, relationships and cell provenance | No; regenerated |
| output/validation_report.json | Counts, parsing issues, mapping conflicts and saved-file checks | No; regenerated |
| output/previews/*.png | Optional previews from --previews | No |

Tests, environments, caches, local credentials, original PDFs and intermediate
outputs are excluded through `.gitignore`. Optional manual CSV templates remain
in `inputs/` so mapping corrections survive output regeneration.

## Full flow: datasheet to catalogue to query response

```mermaid
flowchart TD
    A["PDF datasheets"] --> B["Extract labelled tables and product identity"]
    B --> C["Apply fixed parsing and classification rules"]
    C --> D["Validate values and preserve sources"]
    D --> E["Five-sheet Excel catalogue"]

    E --> F["Python loads the catalogue"]
    G["Customer question + conversation memory"] --> H["LLM constructs a query"]
    F --> H
    H --> I["Python validates and executes the query"]
    I --> J["Return facts, qualifications and sources"]
    J --> H
    J --> K["LLM writes the answer"]
    K --> L["Display answer + references and update memory"]
```

The code in this repository implements **A through E**. The remaining stages
describe how the generated catalogue is consumed by the separate Python chat agent.

## How deterministic extraction works

### Read labelled tables

`pdf_extract.py` uses pdfplumber to find tables containing exactly one each of the
required headers: `Spec Type`, `Attribute`, and `Value`. Their order may change.
Repeated header rows are skipped, display whitespace is normalised, and original
cell text is retained. Files are processed in deterministic filename order.

Every observation keeps its PDF filename, physical page number, table number and
row number. The first-page region above the specification tables supplies the
heading and introductory description.

The parser targets the supplied text-based, labelled-table datasheets. It does
not reconstruct scanned PDFs with OCR or guess arbitrary marketing layouts.
Unreadable PDFs, unrecognised table pages and malformed rows are flagged.

### Extract identity using explicit priorities

| Field | Rule |
| --- | --- |
| Manufacturer | Explicit Identity / Manufacturer row; otherwise a recognised vendor prefix in PDF Title metadata; otherwise a recognised filename prefix, flagged for review. |
| Product Name | First-page heading above the specifications, with a cleaned PDF Title fallback. |
| Description | Introductory text below the heading and before the specifications. |
| Product Category | Device Type value; if absent and extraction is complete, the configured user-approved default is edge ai systems. |
| Product Line / Lifecycle Status | Explicit identity rows only; otherwise missing. |
| Product ID | Manufacturer/product-name slug; duplicate identities are retained with a source-specific suffix and flagged. |

PDF Author metadata and mentions of vendors in compatibility text do not determine
the product manufacturer. Contradictory identity evidence is flagged rather than
silently replaced. A missing Device Type does not trigger the default when PDF
extraction is incomplete.

### Parse recognised attributes

`catalog.py` registers 73 technical attributes with Spec Type, meaning, type,
expected unit and parsing rule. Matching uses normalised Spec Type + Attribute
pairs: Unicode normalisation, case folding and punctuation/spacing removal.
Aliases must be explicitly registered; there is no fuzzy mapping of unknown labels.

`parsing.py` matches the whole value against an attribute-specific grammar:

| Value type | Rule |
| --- | --- |
| Counts | Whole numbers with valid thousands grouping; explicit zero stays zero. |
| Quantities | Number plus unit; compatible-unit normalisation is recorded separately. |
| Ranges | Lower/upper endpoints with compatible units; reversed ranges are rejected. |
| Names and identifiers | Multiword model names, versions and technology codes remain intact. |
| Dimensions/form factor | Preserve component order, connector and pin count; axes are not guessed. |
| Lists | Attribute-specific splitting; multiword items stay together. |
| M.2 slots | Preserve each key with its own stated size code. |
| Cooling | Fan/Fanless remains a set of alternatives, not an installed-option assertion. |
| Humidity, shock and vibration | Preserve the full statement and parse only recognised conditions/test components. |
| Performance | Preserve metric, precision/basis, sparsity and base/Super mode distinctions. |

Scalar counts/quantities are numeric Excel cells with visible unit formats.
Compound values remain readable text in Excel and structured values in the audit
JSON. Original text stays available in notes and records.

### Handle missing or conflicting evidence

- Missing/NA/not-specified stays missing, not zero or No.
- Identical repeated observations retain all their supporting sources.
- Conflicting observations keep their candidates, leave the comparison value
  empty and trigger review.
- Unparsed or partially parsed values retain their full text and trigger review.
- Unknown labels remain in audit records instead of being guessed into a field.

The same PDF contents and configuration produce the same extracted facts.
XLSX ZIP metadata may vary; the reproducibility contract is the data, schema and
provenance rather than byte-for-byte exporter output.

## Catalogue structure and why it was chosen

| Sheet | Purpose | Included snapshot |
| --- | --- | --- |
| Products | Identity and shared compute/memory/performance/power specifications for all products | 20 rows, 30 columns |
| SoMs | Module-specific form factor, thermal limits and family | 12 rows, 11 columns |
| Kits & Edge Systems | System I/O, storage, power input, physical/environmental details, software and related attributes | 8 rows, 60 columns |
| Family Membership | A module's family/platform assignment | 13 rows, 6 columns |
| System Compatibility | Explicit system-family or system-module statements and their scope | 11 rows, 9 columns |

The shared product sheet supports comparison across the whole catalogue. Separate
detail sheets keep class-specific attributes together and avoid mixing device I/O
with module-specific thermal/form-factor specifications. Shared specifications are
not copied from a compatible module to fill a system's missing values.

Family membership and compatibility have their own rows because both are
many-to-one/many-to-many relationships with different meanings. Belonging to a
family does not by itself establish exact-module compatibility with a system.

**Product ID is the only exported ID type.** Detail and mapping sheets reuse the
Products ID where a catalogue product exists. Families use names plus Compute
Platform. Reference-only modules use their names and keep Product ID empty.

Product Category is column C and Product Class is column D on product views.
System-on-Module maps to SoM; Board Kit, Developer Kit and edge ai systems map to
Kit / Edge AI System. Unknown categories remain in Products and trigger review.

Row 1 contains merged Spec Type bands, row 2 contains individual column names,
and data starts at row 3. Tables have filters and frozen identity/header panes.

### Sources

Every row has one Sources column containing PDF filenames and page references,
for example `module.pdf (p. 1); system.pdf (pp. 1, 2)`. Repeated pages are
deduplicated. More precise field-level evidence remains in cell notes and JSON.

Manual-only evidence without a supplied PDF is labelled as such. A filename-only
manual reference is labelled page not supplied; page numbers are never invented.
No separate source-page or mapping-status columns are exported.

## Family and compatibility rules

1. A SoM's explicit Compute Module Families entry establishes its family mapping.
2. A system's Compute Module Families entry creates a family-level statement.
3. When a source lists exactly one Compute Modules value and one family, those
   entries are associated and an exact-module statement is retained. The note
   explains this pairing rule; it is not a separate sentence asserting membership.
4. A referenced module without an ingested SoM PDF remains reference-only.
5. Family-level statements do not expand into inferred support for every variant.
   Compatibility does not establish installed/included hardware.

The absence of the pairing note does not mean membership lacks evidence: a mapping
may come directly from the module's own family row. Check Sources for each row.

### Optional manual mappings

Edit `inputs/family_membership.csv` and `inputs/system_compatibility.csv` to supply
additional/corrected mappings. The checked-in files contain headers only.

Family membership fields:

```text
module_name,compute_platform,family_name,product_id,confirmation_status,source_pdf,source_pages,notes
```

Module name, platform and family are required. Product ID is optional but must
match an existing SoM if supplied. confirmation_status is confirmed (default) or
unconfirmed. Manual membership overrides retain previous evidence in audit JSON.

Compatibility fields:

```text
product_id,compute_platform,family_name,scope,module_name,confirmation_status,source_pdf,source_pages,conditions,notes
```

Product ID must identify a catalogue system. Scope is family, module, or
All family members confirmed. Module scope requires module_name; family scope
leaves it empty. Confirmation can be confirmed (default), unconfirmed or rejected.
All-family coverage requires explicit confirmed manual input. Module/family
assignments must agree. Incompatible manual assignments stop the run.

Optional source_pdf and source_pages inputs become the single Sources output.
Quote CSV cells containing commas. Rejected/conflicting evidence is excluded from
positive summaries and retained for review, with exceptions explained in Notes.

## Validation and exit codes

The output is staged before publication. The saved workbook's values, headers,
merged Spec Type bands, source notes and frozen panes are independently checked
against the generated records. Only verified files are published. New ordinary
files inherit the destination's permissions, avoiding private staging-file ACLs.

| Exit code | Meaning |
| --- | --- |
| 0 | Generated and verified; no product needs review. |
| 1 | Generated with product issues to review; inspect validation_report.json. |
| 2 | Invalid input/mapping, unavailable runtime or generation/verification failure. |

Close products.xlsx in Excel before regenerating it. Use separate output folders
for simultaneous runs. Optional previews use `--previews`; a known Windows renderer
shutdown error is accepted only after the completion digest and workbook checks pass.

## Downstream catalogue-to-answer logic

The separate chat agent loads the saved Excel catalogue, expands the grouped
headers and joins product views by Product ID. It receives a customer question
and conversation context, then uses the LLM to choose a structured catalogue query.
Python validates and executes it, returning values, units, missing information,
qualifications and evidence. The LLM can query again before writing its answer.

The answer's source IDs refer to retrieved PDF/page and Excel-cell evidence;
computed catalogue results are identified separately. Conversation memory keeps
questions, tool results, answers and the presented shortlist for follow-ups.
The catalogue remains the factual source. The agent code, API configuration and
chat UI are not included in this ingestion-only repository.

## Code map

| File | Role |
| --- | --- |
| catalog.py | Attribute registry, vendor dictionary and normalised keys. |
| parsing.py | Deterministic value grammars, units and Excel display values. |
| pdf_extract.py | PDF tables, identity and source observations. |
| hierarchy.py | Product classes, mappings and the five sheet models. |
| export_workbook.mjs | Excel authoring and optional previews through artifact-tool. |
| xlsx_support.py | Source notes, workbook defaults and saved-file verification. |
| run_pipeline.py | CLI, staged generation and permission-safe publication. |

Development tests are intentionally excluded from this repository. Saved-workbook
verification remains part of every normal pipeline run.
