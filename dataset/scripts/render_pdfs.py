"""
Render PDF pages to images.
Takes PDFs from raw_sources/digital_pdfs/ and outputs page images to generated/readable/
"""
import os
import sys
from pdf2image import convert_from_path
from pathlib import Path


def render_pdfs(input_dir: str, output_dir: str, dpi: int = 200):
    """Render each page of each PDF as a PNG image."""
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    pdf_files = list(input_path.glob("*.pdf")) + list(input_path.glob("*.PDF"))
    if not pdf_files:
        print(f"No PDF files found in {input_dir}")
        return 0

    total_pages = 0
    for pdf_file in pdf_files:
        print(f"Rendering: {pdf_file.name}")
        try:
            pages = convert_from_path(str(pdf_file), dpi=dpi)
            for i, page in enumerate(pages):
                # Naming: digital_{pdfname}_page{N}.png
                stem = pdf_file.stem.replace(" ", "_").lower()
                out_name = f"digital_{stem}_page{i + 1:03d}.png"
                out_file = output_path / out_name
                page.save(str(out_file), "PNG")
                total_pages += 1
            print(f"  → {len(pages)} pages rendered")
        except Exception as e:
            print(f"  → ERROR: {e}")

    print(f"\nTotal pages rendered: {total_pages}")
    return total_pages


if __name__ == "__main__":
    base = Path(__file__).parent.parent
    render_pdfs(
        input_dir=str(base / "raw_sources" / "digital_pdfs"),
        output_dir=str(base / "generated" / "readable"),
        dpi=200,
    )
