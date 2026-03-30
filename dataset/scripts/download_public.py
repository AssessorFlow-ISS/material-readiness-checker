"""
Download public document image datasets for training data.

Sources:
1. RVL-CDIP subset — scanned business documents (letters, forms, memos)
2. IAM Handwriting — handwritten English text pages

Note: Full datasets are huge. We download small representative samples.
For larger datasets, manual download from the official sources is recommended.
"""
import os
import requests
import zipfile
import tarfile
from pathlib import Path


def download_file(url: str, dest: str, description: str) -> bool:
    """Download a file with progress."""
    print(f"Downloading {description}...")
    print(f"  URL: {url}")
    try:
        response = requests.get(url, stream=True, timeout=60)
        response.raise_for_status()
        total = int(response.headers.get("content-length", 0))
        downloaded = 0
        with open(dest, "wb") as f:
            for chunk in response.iter_content(chunk_size=8192):
                f.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = (downloaded / total) * 100
                    print(f"\r  Progress: {pct:.1f}%", end="", flush=True)
        print(f"\n  Saved to: {dest}")
        return True
    except Exception as e:
        print(f"\n  ERROR: {e}")
        print(f"  You may need to download manually from: {url}")
        return False


def generate_placeholder_documents(output_dir: str, count: int = 50):
    """
    Generate simple document-like images as placeholders.
    These simulate clean scanned documents with text-like patterns.
    Used when public datasets can't be downloaded automatically.
    """
    from PIL import Image, ImageDraw, ImageFont
    import random

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    print(f"Generating {count} placeholder document images...")

    for i in range(count):
        # Create a white page
        width, height = 1700, 2200  # ~letter size at 200 DPI
        img = Image.new("RGB", (width, height), color="white")
        draw = ImageDraw.Draw(img)

        # Add text-like lines (horizontal gray bars simulating text)
        y = random.randint(100, 200)
        margin_left = random.randint(100, 200)
        margin_right = random.randint(100, 200)
        line_height = random.randint(20, 35)
        line_spacing = random.randint(8, 15)

        # Simulate paragraphs
        num_paragraphs = random.randint(3, 6)
        for _ in range(num_paragraphs):
            num_lines = random.randint(3, 10)
            for line_idx in range(num_lines):
                if y > height - 200:
                    break
                # Vary line length (last line of paragraph is shorter)
                if line_idx == num_lines - 1:
                    line_end = margin_left + random.randint(200, width - margin_right - margin_left - 200)
                else:
                    line_end = width - margin_right - random.randint(0, 50)

                # Draw a text-like bar
                gray = random.randint(30, 80)
                bar_height = random.randint(2, 4)
                draw.rectangle(
                    [margin_left, y, line_end, y + bar_height],
                    fill=(gray, gray, gray),
                )
                y += line_height + line_spacing

            # Paragraph gap
            y += random.randint(20, 50)

        # Add some structure — a "title" bar at top
        title_gray = random.randint(10, 50)
        title_height = random.randint(6, 10)
        title_width = random.randint(300, 800)
        title_y = random.randint(80, 120)
        draw.rectangle(
            [margin_left, title_y,
             margin_left + title_width, title_y + title_height],
            fill=(title_gray, title_gray, title_gray),
        )

        out_name = f"scan_placeholder_{i + 1:03d}.png"
        img.save(str(output_path / out_name), "PNG")

    print(f"  Generated {count} placeholder documents in {output_dir}")
    return count


def main():
    base = Path(__file__).parent.parent
    output_dir = base / "generated" / "readable"
    output_dir.mkdir(parents=True, exist_ok=True)

    print("=" * 60)
    print("PUBLIC DATASET COLLECTION")
    print("=" * 60)
    print()
    print("Note: Full public datasets (IAM, RVL-CDIP) require manual")
    print("registration and download due to license agreements.")
    print()
    print("For now, generating placeholder document images that simulate")
    print("scanned documents. Replace these with real data for production.")
    print()
    print("Manual download links:")
    print("  IAM Handwriting: https://fki.tic.heia-fr.ch/databases/iam-handwriting-database")
    print("  RVL-CDIP:        https://huggingface.co/datasets/rvl_cdip")
    print("  Kaggle:          https://www.kaggle.com/datasets (search 'handwritten documents')")
    print()

    # Generate placeholder documents (simulating scanned docs)
    count = generate_placeholder_documents(str(output_dir), count=100)

    print(f"\nTotal public/placeholder images: {count}")
    print()
    print("NEXT STEPS:")
    print("  1. Download IAM Handwriting dataset manually")
    print("     → Place page images in raw_sources/handwritten_photos/")
    print("  2. Download RVL-CDIP subset from HuggingFace")
    print("     → Place document images in generated/readable/")
    print("  3. Re-run build_dataset.py to regenerate augmented data")


if __name__ == "__main__":
    main()
