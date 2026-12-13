"""Layout-aware reading of a PDF page range with Docling.

Usage: pdf_layout.py FILE FIRST LAST [ocr]
Prints one JSON object: {"engine": "docling", "markdown": ...} with headings,
reading order across columns and tables as Markdown, or {"engine": null} when
Docling is not installed, so the caller can fall back.
"""

import json
import sys


def main() -> None:
    path, first, last = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
    ocr = len(sys.argv) > 4 and sys.argv[4] == "ocr"
    try:
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption
    except ImportError:
        print(json.dumps({"engine": None}))
        return
    options = PdfPipelineOptions(do_ocr=ocr, do_table_structure=True)
    converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    result = converter.convert(path, page_range=(first, last))
    print(json.dumps({"engine": "docling", "markdown": result.document.export_to_markdown()}, ensure_ascii=False))


if __name__ == "__main__":
    main()
