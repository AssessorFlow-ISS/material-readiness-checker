"""
Collect handwritten photo sources.
Copies phone photos from raw_sources/handwritten_photos/ to generated/readable/
with consistent naming.
"""
import shutil
from pathlib import Path
from PIL import Image


SUPPORTED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".heic", ".webp"}


def collect_handwritten(input_dir: str, output_dir: str):
    """Copy and normalize handwritten phone photos to the readable set."""
    input_path = Path(input_dir)
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    files = [
        f for f in input_path.iterdir()
        if f.suffix.lower() in SUPPORTED_EXTENSIONS
    ]

    if not files:
        print(f"No image files found in {input_dir}")
        print(f"  Supported formats: {SUPPORTED_EXTENSIONS}")
        print(f"  Drop your phone photos of handwritten notes here.")
        return 0

    count = 0
    for img_file in sorted(files):
        try:
            # Open and convert to RGB (handles HEIC, RGBA, etc.)
            img = Image.open(str(img_file)).convert("RGB")

            out_name = f"handwritten_photo_{count + 1:03d}.png"
            out_file = output_path / out_name
            img.save(str(out_file), "PNG")
            count += 1
            print(f"  {img_file.name} → {out_name}")
        except Exception as e:
            print(f"  ERROR processing {img_file.name}: {e}")

    print(f"\nTotal handwritten photos collected: {count}")
    return count


if __name__ == "__main__":
    base = Path(__file__).parent.parent
    collect_handwritten(
        input_dir=str(base / "raw_sources" / "handwritten_photos"),
        output_dir=str(base / "generated" / "readable"),
    )
