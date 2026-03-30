"""
Master script — builds the complete MRC training dataset.

Usage:
  python build_dataset.py

Steps:
  1. Render PDF pages from raw_sources/digital_pdfs/ → generated/readable/
  2. Collect handwritten photos from raw_sources/handwritten_photos/ → generated/readable/
  3. Generate placeholder scanned documents (replace with real data later)
  4. Augment readable images → generated/unreadable/
  5. Print dataset summary

After running:
  generated/readable/    ~1000 clean document images (labeled: readable)
  generated/unreadable/  ~1000 degraded document images (labeled: unreadable)

Next step: upload to Vertex AI Datasets
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from render_pdfs import render_pdfs  # noqa: E402
from collect_handwritten import collect_handwritten  # noqa: E402
from augment import augment_dataset  # noqa: E402


def count_images(directory: str) -> int:
    """Count image files in a directory."""
    extensions = {".png", ".jpg", ".jpeg"}
    path = Path(directory)
    if not path.exists():
        return 0
    return sum(1 for f in path.iterdir() if f.suffix.lower() in extensions)


def main():
    base = Path(__file__).parent.parent
    readable_dir = str(base / "generated" / "readable")
    unreadable_dir = str(base / "generated" / "unreadable")

    print("=" * 60)
    print("MRC TRAINING DATASET BUILDER")
    print("=" * 60)
    print()

    # Step 1: Render PDFs
    print("-" * 60)
    print("STEP 1: Rendering PDF pages to images")
    print("-" * 60)
    pdf_dir = str(base / "raw_sources" / "digital_pdfs")
    pdf_count = render_pdfs(pdf_dir, readable_dir)
    print()

    # Step 2: Collect handwritten photos
    print("-" * 60)
    print("STEP 2: Collecting handwritten photos")
    print("-" * 60)
    hw_dir = str(base / "raw_sources" / "handwritten_photos")
    hw_count = collect_handwritten(hw_dir, readable_dir)
    print()

    # Step 3: Generate unreadable set via augmentation (no placeholders)
    print("-" * 60)
    print("STEP 3: Generating unreadable images via augmentation")
    print("-" * 60)
    readable_total = count_images(readable_dir)
    placeholder_count = 0
    # Generate ~1000 unreadable images from real readable images
    # More augmented variants per source image since we have fewer source images
    target_unreadable = max(1000, readable_total)
    augment_dataset(readable_dir, unreadable_dir, target_count=target_unreadable)
    print()

    # Summary
    final_readable = count_images(readable_dir)
    final_unreadable = count_images(unreadable_dir)

    print("=" * 60)
    print("DATASET SUMMARY")
    print("=" * 60)
    print(f"  Readable images:   {final_readable}")
    print(f"    - From PDFs:       {pdf_count}")
    print(f"    - Handwritten:     {hw_count}")
    print(f"    - Placeholders:    {placeholder_count}")
    print(f"  Unreadable images: {final_unreadable}")
    print(f"  Total:             {final_readable + final_unreadable}")
    print(f"  Balance ratio:     {final_readable}:{final_unreadable}")
    print()
    print(f"  Readable dir:   {readable_dir}")
    print(f"  Unreadable dir: {unreadable_dir}")
    print()

    if final_readable < 100:
        print("WARNING: Very few readable images!")
        print("  → Add PDFs to:    raw_sources/digital_pdfs/")
        print("  → Add photos to:  raw_sources/handwritten_photos/")
        print("  → Then re-run this script")
    else:
        print("Dataset ready for review.")
        print("Next steps:")
        print("  1. Visually inspect samples in generated/readable/ and generated/unreadable/")
        print("  2. Remove any bad samples")
        print("  3. Upload to Vertex AI Datasets")


if __name__ == "__main__":
    main()
