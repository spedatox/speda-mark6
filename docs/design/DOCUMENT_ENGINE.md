# Document Engine: Fill, Read, Generate

Status: 2026-12-13. Built:

- **Fill in place (steps 1–7):** DOCX (`app/services/ooxml/docx_fill.py`), PDF forms and flat PDFs as an
  incremental update (`app/services/pdf_fill.py`), XLSX (`ooxml/xlsx_fill.py`) and PPTX
  (`ooxml/pptx_fill.py`) behind one `fill_document` skill. Tracked-change editing of Word files is
  `edit_document` (`ooxml/docx_edit.py`). Both render the result in the sandbox and deliver only after the
  agent has looked at the pages (`app/skills/document_review.py`, `app/services/document_render.py`).
- **Reading (step 8, partly):** reading-order extraction for DOCX, PPTX and XLSX (`app/services/office_read.py`)
  on chat and room uploads, a page picture on request (`read_chat_attachment view=true`), and a note when a
  PDF has no text layer. Not built: sending PDFs to the model as native `document` blocks, and OCR at
  upload time (a scan is read from its page pictures, or with `layout=true ocr=true`).
- **Layout (step 9):** Docling in the sandbox for `read_chat_attachment layout=true`
  (`app/services/pdf_layout.py`, `packages/sandbox/studio/pdf_layout.py`), with pdfplumber tables as the
  local fallback. There is no hosted fallback.
- **Generation (step 10, partly):** `generate_document` parses with markdown-it-py
  (`app/services/doc_markdown.py`), renders native tables and nested lists in every format, splits
  overloaded slides, and reviews pages before delivery. Code-based building opens with the
  `document_studio` tool (the `document-studio` guide, `run_command`, `review_sandbox_file`, `deliver_file`), with
  WeasyPrint, pptxgenjs and docx in the sandbox image and no ReportLab. `generate_document` needs a stated reason
  and refuses while the sandbox is reachable unless the owner asked for a quick or plain file. Not built: a separate
  theme module and the blind A/B against the old output, which is the owner's call.

Not verified before shipping: the sandbox image build (LibreOffice, Docling and npm layers) and live
rendering, since no Docker was available while building, and PDF generation, since WeasyPrint does not run
on the development machine.

## Why

Today SPEDA has three thin pieces:

- `generate_document` ([documents.py](../../app/skills/documents.py)) turns Markdown into PPTX/DOCX/PDF through a
  ~60-line home-made parser. Code blocks, nested lists, links, quotes, images and charts are lost.
  PPTX is a default white template with tables flattened to `a | b | c` text. No XLSX output. Nobody
  looks at the result before it is delivered.
- Reading ([attachments.py](../../app/services/attachments.py)) is plain text only: pypdf `extract_text`,
  DOCX paragraphs first with all tables dumped at the end, PPTX text frames only, XLSX values only.
  Scanned PDFs, charts, figures and table structure are invisible. Over 120k characters is cut off.
- **There is no way to fill a document the owner gives us.** The only output path rebuilds a new file
  from Markdown, which destroys the original layout, fonts, letterhead, numbering and form structure.

## What the market does (Dec 2026)

| Who | How | What to copy |
|---|---|---|
| Claude (claude.ai file skills) | The model writes code in a sandbox: `pptxgenjs`, `docx` (docx-js), `openpyxl`, reportlab. **Existing files are edited at the XML level** (unpack → edit `word/document.xml` → zip), never regenerated. Every output is converted with LibreOffice → PDF → page images, and the model looks at them before delivering. XLSX goes through a LibreOffice recalc with a zero-formula-error rule. A validator checks OOXML. | The whole loop: code generation, in-place XML editing, render-and-look, validation |
| ChatGPT (agent / ADA) | Python sandbox with python-pptx/openpyxl. OpenAI itself notes the slide viewer and the exported PPTX sometimes differ. | Nothing new beyond Claude's approach |
| Gamma, Manus, Genspark | Gamma is fastest and most polished for decks, but its PPTX export can break layouts. Manus researches before building (≈4 min) and has the best content. Genspark builds HTML and converts it. | Research before writing; strong theme system |
| Microsoft Copilot | Native Word/PowerPoint editing inside Office | Edits go into the existing document |
| Claude API PDF input | Each page is sent as **text + page image**, so the model reads charts, tables and layout | Send page images, not just text |
| Parsers | No neutral benchmark; each leaderboard favours its own author. OmniParseBench (Datalab): Gemini 3.8 Flash 92.9, Reducto 90.8, LlamaParse 90.4, Mistral OCR 89.5. ParseBench (LlamaIndex): LlamaParse Agentic first. ParseArena (Reducto): Reducto first. Open source on OmniDocBench v1.6: PaddleOCR-VL 96.3, MinerU2.5-Pro 95.8, Marker 78.4. Docling (MIT) is the easiest to run on CPU. | Self-hosted layout parser plus a model-vision fallback; judge on our own documents |

The conclusion: the gap is less about which library we use and more about the method. Claude wins because
it (1) edits the real file instead of rebuilding it, (2) writes real document code instead of going through a
lossy Markdown funnel, and (3) **looks at the rendered pages before delivering**.

## Priorities

1. **P0: Fill in place.** Fill the owner's DOCX (then PDF forms, XLSX, PPTX) and return the same file
   with only the blanks changed.
2. **P1: Reading.** Read documents in their structure, see page images, and never cut anything off silently.
3. **P2: Generation.** Generate files by writing code in the sandbox, with a mandatory render-and-look step.

All three share one sandbox toolkit, the **document studio** (described under Shared infrastructure below).

---

## P0: `fill_document`: fill the owner's file, don't recreate it

### Contract

The owner shares a DOCX (a form, a contract template, an application, a report with blanks) and asks
SPEDA to fill it. SPEDA returns **the same file**: same styles, fonts, header/footer, numbering, letterhead,
section breaks, images and page layout. Only the targeted blanks change. Every byte outside the edited nodes
is identical to the original. This is verified, not hoped for.

Originals already exist: `RoomAttachment.original` keeps the uploaded bytes
([room_attachments.py](../../app/services/room_attachments.py)). Nothing new is needed to get them.

### Pipeline

```
original.docx ─► 1 INSPECT ─► fill map + page images
                              │
                 2 PLAN (model) ─► fill plan: [{target, value, mode}] + questions
                              │      (missing facts → ask the owner, never invent)
                 3 APPLY (code) ─► filled.docx   (XML edits on the targeted nodes only)
                              │
                 4 VERIFY ─► structural diff · value read-back · render & look · page count
                              │
                 5 DELIVER ─► "<name> (filled).docx" + what was filled / left blank / why
```

**1. Inspect: build the fill map.** Walk `word/document.xml` (and the headers, footers and footnotes it
references) in document order and give every candidate slot a stable address
(`body/p[41]`, `body/tbl[2]/tr[3]/tc[1]`, `hdr1/p[0]`). Candidate slots are found **from structure**, not
from wording:

- content controls (`w:sdt`): plain text, rich text, date, dropdown, checkbox (`w14:checkbox`), with their
  `w:tag`, `w:alias` and placeholder state
- legacy form fields (`FORMTEXT`, `FORMCHECKBOX`, `FORMDROPDOWN`) and `MERGEFIELD`s
- placeholder runs: runs made of underscores, dots or tab leaders, underlined empty runs,
  bracketed/highlighted placeholder runs
- empty table cells, especially empty cells next to filled cells in the same row
- checkbox glyphs (☐ ☑ ☒ □ ■) in runs
- repeating table rows (a template row followed by empty rows) that may need more rows

Each slot carries its context: the surrounding text, the row/column headers, its section heading, and the
run's formatting. The slot list plus the **rendered page images** (LibreOffice → PDF → PNG) go to the model.
Interpretation belongs to the model: deciding what a slot means ("this is the applicant's ID number") is
never a keyword list (see the no-keyword-matching rule). Structure only says *where* something can be
written.

**2. Plan: the model writes a fill plan.** For each slot it chooses a value and a mode:

| mode | effect |
|---|---|
| `replace_placeholder` | replace the placeholder run(s) with the value, inheriting the placeholder run's `rPr` (font, size, colour), dropping the underline only if it was the blank line itself |
| `set_control` | write into the `w:sdt` content, clear `w:showingPlcHdr`, keep the control (still editable in Word) |
| `set_formfield` | set the legacy field's result text or checkbox default/checked state |
| `check` / `uncheck` | flip `w14:checked` plus the glyph, or swap a ☐ glyph in the same font |
| `fill_cell` | write into an empty cell using the cell's own paragraph style and the row's run formatting |
| `append_rows` | clone the template row N times for list data (education history, items) |
| `insert_after` | add text after a label ("Name:") in the label's run formatting, when the blank is implicit |
| `leave_blank` | deliberate, with a reason (signature, office-use-only, owner must decide) |

Values come from the conversation, memory and project knowledge. **A missing or uncertain value is a
question to the owner, never a guess.** The plan comes back with `questions[]` and SPEDA asks them before
applying, or applies the sure ones and lists the rest. Dates, numbers and names follow the document's own
language and format (a Turkish form gets `13.12.2026`).

**3. Apply: deterministic code, not the model, edits the XML.** A small library in `app/services/ooxml/`:

- Word splits visible text across many `w:r` (spell-check and revision IDs), so a blank is located by
  character span in the paragraph's text, not by run. Only the runs that overlap the span are split
  (one content node per run, then at the span edges); this renders identically. The value then
  replaces exactly the runs inside the span, taking the first one's `rPr`.
- edits use lxml on the parsed part, then write back **only the changed parts** into the ZIP, copying every
  other entry byte for byte (same order, same compression).
- `xml:space="preserve"` on written text; line breaks as `w:br`, never `\n`.
- optional **tracked-changes mode** (`w:ins`/`w:del` with the agent's signed name as author) so the owner can
  accept or reject each fill in Word. This should be the default for contracts and anything legal.

**4. Verify: four checks, every time.**

1. *Structural diff*: unzip both and compare. Every part outside the edited ones must be byte-identical. In
   edited parts, a canonical XML diff must touch only the planned addresses. Anything else is a failure.
2. *Read-back*: re-run the inspector on the output. Each planned value must appear at its slot.
3. *Render and look*: render original and filled with LibreOffice, then send the filled page images (plus
   the original pages, for comparison) to the model to catch overflow, wrapping that pushes content to a new
   page, misaligned values and wrong boxes.
4. *Page count* is the same unless rows were appended.

If a check fails, fix it and run the checks again (at most 3 rounds), then report honestly. Never deliver a
file that failed the structural diff.

**5. Deliver.** Register it through `app/core/files.py` like every other output, named
`<original name> (filled).docx`. The reply lists what was filled, what was left blank and why, and any
open questions. A filled owner document is **not signed**: it is the owner's document (prompts rule:
"Anything the owner wrote").

### Other formats (same five steps, same contract)

| Format | Slots | Apply |
|---|---|---|
| PDF with AcroForm | `/Fields`: text, checkbox, radio, choice | pypdf `update_page_form_field_values`, regenerate appearance streams; optionally flatten when the owner asks |
| PDF without fields | lines, boxes and empty areas found from the text layer's word boxes plus page images (the model picks the positions) | stamp an overlay page (reportlab) merged onto the original; the original content stream is untouched |
| XLSX template | input cells (unlocked, coloured or empty cells beside labels), data tables | openpyxl, write only input cells, keep formulas and styles, then LibreOffice recalc with zero formula errors |
| PPTX template | placeholders and `{{…}}`/`[...]` text in shapes, tables | edit the shape's runs in place, keep the slide XML |
| DOCX with mail-merge | `MERGEFIELD`s | replace the field result, optionally keep the field |

### The tool

`fill_document` (Tier 1 skill, `deferred=True`, `read_only=False`). Inputs: `attachment_id`, `instructions`,
`track_changes` (bool), `answers` (for a second pass after questions). The skill owns steps 1, 3, 4 and 5 as
code. Step 2 is the agent's own turn: the skill returns the fill map, the model sends back the plan in a
follow-up call (`plan` argument). That keeps the model's judgment in the normal agent loop, with no hidden
sub-calls, and the orchestrator stays unchanged (Rule 5). The description is written to Rule 11: what it
does, use it whenever the owner wants their own file completed or changed, **never** `generate_document`
for that, and what it returns.

A sibling `edit_document` uses the same machinery for "change clause 4", "update the table", "replace the
date everywhere": XML edits plus tracked changes, with no regeneration.

---

## P1: Reading

### Pipeline

1. **Structure-preserving extraction to Markdown with anchors** (CPU, in the API process, no model):
   - DOCX: walk the body **in order**, so tables stay where they are, as Markdown tables. Include headings
     (from style outline level), list numbering, headers and footers, footnotes and endnotes, comments
     (`[comment by X: …]`), tracked changes (`{+ins+}`/`{-del-}`), content-control values and image alt text.
   - PPTX: per slide, the title, text frames including grouped shapes, tables as Markdown, chart series
     data, alt text and **speaker notes**.
   - XLSX: per sheet, a used-range Markdown table with values, plus a formulas listing for cells that have
     formulas (two loads: formulas and cached values), merged ranges, and named ranges.
   - PDF: Docling's standard pipeline (MIT, runs on CPU) for layout, reading order and table structure.
     pypdfium2 text is the fast fallback.
2. **Page images where text is not enough.** Pages with figures or charts, low text density, or a failed
   table parse, and every page of a scanned PDF, are rendered (pdfium, ~150 dpi) and sent as image blocks
   next to their text:
   - Anthropic provider: send the PDF as a native `document` block (the provider already gives text plus page
     images), so no custom work is needed there.
   - Other vision providers: page image blocks, which the translation layer already supports.
   - Text-only or local providers: OCR text (the existing `ocr` hook in `library_extract`, backed by Docling
     OCR/Tesseract locally), labelled as transcription.
3. **No silent truncation.** Up to the inline budget the document is inline. Past it, the model gets an
   outline (headings with page/offset anchors) and uses `read_chat_attachment` navigation, which already
   exists for PDFs and should be extended to every format by anchor.
4. **Accept scanned files.** `upload()` currently refuses a PDF without a text layer. With OCR available it
   should accept the file and mark the text as transcription.

### Parser choice

Leaderboards disagree because each is run by a vendor, so the choice is made on **our own set**: 30
documents from the owner's real world (Turkish government forms, contracts, bank statements, slide decks,
academic papers, scanned letters), each with expected Markdown. Docling goes first because it has a permissive
licence and runs on CPU. A hosted parser (Gemini Flash, Mistral OCR, Reducto) sits behind the existing provider
abstraction and is used only when the local result fails its own quality check (empty tables, low text yield).
This is a quality fallback, not a cost cap (no-stalling-budgets).

---

## P2: Generation

### Method: code in the sandbox, then look

1. The agent plans the document: outline, audience, and the facts it needs (research first if needed).
2. It writes **real generation code** in the sandbox (`run_command`): `pptxgenjs` for decks, `docx`
   (docx-js) or python-docx for Word, openpyxl for Excel, and HTML/CSS → WeasyPrint for PDFs. Charts are native
   (pptxgenjs `addChart`, openpyxl charts) or matplotlib. It uses the profile's theme module, which the
   studio provides (fonts, palette from `doc_accent`, the PDF layout family).
3. `studio validate`: OOXML schema and relationship checks.
4. `studio render`: LibreOffice → PDF → PNG pages, then the model **reads the page images** and fixes overflow,
   empty slides, clipped tables and ugly breaks. This step is mandatory before delivery, and every round is logged.
5. `studio recalc` for XLSX: zero formula errors.
6. Deliver through `register_file`, and sign it as today.

`generate_document` stays as the **quick path** for short memos and one-page PDFs, but its home-made parser
is replaced with `markdown-it-py` (tables, nested lists, code blocks, quotes, links, images, footnotes), and
the same render-and-look step runs on its output too. Its description points to the sandbox path for decks,
anything with charts or images, and anything longer than a few pages.

### House quality rules (in the skill doc, not left to taste)

- Decks: one idea per slide, at most ~6 lines, a real layout per slide type (title, section, two-column,
  chart, quote, comparison), native charts with titles and data labels, speaker notes, no text below 14pt.
- Word: styled heading levels with `keepNext`, cover page, automatic TOC for more than 3 sections, page numbers
  in the footer, numbered lists from numbering definitions (not literal "1."), and tables with header-row repeat.
- Excel: formulas, never pasted results; inputs in blue and formulas in black; number formats on every
  computed cell; frozen header row.
- Language: Turkish text in fonts that cover ğ ş ı İ (DejaVu, Noto), and `lang` set on the document.

---

## Shared infrastructure: the document studio

It lives in the existing sandbox ([packages/sandbox](../../packages/sandbox/Dockerfile)), which has no
secrets, runs on the internal network, and already has python-docx, python-pptx, openpyxl, WeasyPrint,
matplotlib and poppler.

Add:

- `libreoffice-writer libreoffice-impress libreoffice-calc` (headless), `pandoc`, `tesseract-ocr` + `tur` + `eng`
- npm, global: `pptxgenjs`, `docx`
- pip: `pypdfium2`, `pdfplumber`, `lxml`, `docling`, `markitdown`
- fonts: `fonts-dejavu`, `fonts-liberation2` (metric-compatible with Calibri/Arial/Times, which matters for
  faithful rendering of the owner's DOCX), `fonts-noto-core`, `fonts-crosextra-carlito`/`caladea` (Calibri and Cambria metrics)
- `/opt/studio/`: `inspect`, `apply`, `diff`, `render`, `validate`, `recalc`, `theme/` (per-profile theme
  JSON written by the API at call time from the profile, Rule 10)

The fill pipeline's apply and diff code is plain Python with lxml and **also lives in the API**
(`app/services/ooxml/`), so filling works when the sandbox is down. Only render-and-look needs the
sandbox. If the sandbox is unavailable, the reply says the file was not visually checked. It does not
pretend it was.

Files move between the API and the sandbox through the sandbox's existing exec and file endpoints. Inputs go in
as base64 through `exec` or a new `PUT /files/<path>`, and outputs come back through `GET /files`.

## Build order

| Step | What | Done when |
|---|---|---|
| 1 | `app/services/ooxml/`: zip round-trip (byte-identical untouched parts), run merging, DOCX slot inspector | a no-op round-trip of 30 real DOCX files is byte-identical outside `document.xml`, and the canonical XML of `document.xml` is equal |
| 2 | DOCX apply (all modes) + structural diff + read-back | fixture forms (content controls, legacy fields, underscore blanks, empty cells, checkboxes, repeating rows) filled correctly; diff touches only planned nodes |
| 3 | `fill_document` skill + plan/answers round-trip + delivery | end-to-end in chat: upload a Turkish form, get questions for missing facts, get the filled file back |
| 4 | Studio image (LibreOffice, fonts) + `render` + the look step in fill | filled pages are rendered and inspected; an overflow fixture is caught and fixed |
| 5 | Tracked-changes mode + `edit_document` | an edited contract opens in Word with accept/reject per change |
| 6 | PDF AcroForm fill, then flat-PDF overlay fill | fixture PDFs filled; original content streams unchanged |
| 7 | XLSX and PPTX template fill | formulas intact, recalc clean; slide XML unchanged outside edited shapes |
| 8 | Reading: ordered DOCX/PPTX/XLSX extraction, page images, Anthropic `document` block, OCR on upload | the 30-document read set scores at or above the current extractor on every file, with tables in place |
| 9 | Docling PDF path + hosted fallback | the PDF subset of the read set improves on tables and reading order |
| 10 | Generation: studio validate/recalc, theme module, skill doc, `markdown-it-py` quick path, mandatory look | blind A/B on 10 prompts against the current output; the owner picks the new one |

Steps 1–3 deliver the request ("fill my DOCX, don't recreate it") on their own, and do not depend on the
sandbox.

## Sources

- Anthropic document skills (pptx, docx, xlsx, pdf SKILL.md): https://github.com/anthropics/skills
- Claude PDF support (text + page images): https://platform.claude.com/docs/en/build-with-claude/pdf-support
- Claude file creation: https://support.claude.com/en/articles/12111783-create-and-edit-files-with-claude
- ChatGPT agent (slide viewer vs export mismatch): https://openai.com/index/introducing-chatgpt-agent/
- Presentation tools compared: https://fionahy.substack.com/p/ai-presentation-tools-compared-can ,
  https://manus.im/blog/vs-gamma , https://heydecks.com/blog/best-ai-for-powerpoint
- AI PDF generators (long-layout reliability): https://buildpdfs.com/guides/best-ai-pdf-generators
- Parsing: https://www.marktechpost.com/2026/10/14/datalab-omniparsebench-open-ocr-document-parsing-benchmark/ ,
  https://www.llamaindex.ai/blog/best-ocr-models , https://reducto.ai/guides/document-ai-benchmark-ocr-parsing-extraction ,
  https://paddleocr.dev/compare , https://arxiv.org/pdf/2412.07626 (OmniDocBench), https://arxiv.org/pdf/2604.08538 (ParseBench)
- Docling (MIT) and Granite-Docling: https://arxiv.org/html/2501.17887v1 ,
  https://ibm.com/new/announcements/granite-docling-end-to-end-document-conversion
