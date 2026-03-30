"""
Augmentation pipeline to generate the "unreadable" class from readable images.

Takes clean images from generated/readable/ and applies realistic degradations
to create the generated/unreadable/ set.

Augmentation types:
  - Gaussian blur (out-of-focus camera)
  - Motion blur (hand shake)
  - JPEG compression artifacts (over-compressed files)
  - Noise injection (poor camera sensor)
  - Resolution downscale + upscale (low-res scans)
  - Brightness reduction (poor lighting)
  - Combined degradations (realistic multi-factor)
"""
import os
import random
import numpy as np
import cv2
from pathlib import Path
from PIL import Image


def gaussian_blur(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Apply Gaussian blur to simulate out-of-focus camera."""
    kernels = {
        "light": random.choice([7, 9, 11]),
        "medium": random.choice([15, 21, 25]),
        "heavy": random.choice([31, 41, 51]),
    }
    k = kernels[intensity]
    return cv2.GaussianBlur(img, (k, k), 0)


def motion_blur(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Apply motion blur to simulate hand shake during photo capture."""
    sizes = {"light": 10, "medium": 25, "heavy": 50}
    size = sizes[intensity]
    angle = random.randint(0, 360)

    # Create motion blur kernel
    kernel = np.zeros((size, size))
    kernel[size // 2, :] = np.ones(size)

    # Rotate kernel by angle
    center = (size // 2, size // 2)
    rotation_matrix = cv2.getRotationMatrix2D(center, angle, 1.0)
    kernel = cv2.warpAffine(kernel, rotation_matrix, (size, size))
    kernel = kernel / kernel.sum()

    return cv2.filter2D(img, -1, kernel)


def jpeg_compression(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Apply heavy JPEG compression artifacts."""
    qualities = {"light": 10, "medium": 3, "heavy": 1}
    quality = qualities[intensity]

    # For heavy: compress multiple times to stack artifacts
    result = img
    rounds = {"light": 1, "medium": 2, "heavy": 5}
    for _ in range(rounds[intensity]):
        encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), quality]
        _, encoded = cv2.imencode(".jpg", result, encode_param)
        result = cv2.imdecode(encoded, cv2.IMREAD_COLOR)

    return result


def add_noise(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Add Gaussian noise to simulate poor camera sensor."""
    stds = {"light": 15, "medium": 35, "heavy": 60}
    std = stds[intensity]

    noise = np.random.normal(0, std, img.shape).astype(np.float32)
    noisy = img.astype(np.float32) + noise
    return np.clip(noisy, 0, 255).astype(np.uint8)


def salt_and_pepper(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Add salt-and-pepper noise."""
    amounts = {"light": 0.01, "medium": 0.05, "heavy": 0.12}
    amount = amounts[intensity]

    output = img.copy()
    # Salt
    num_salt = int(amount * img.size / 2)
    coords = [np.random.randint(0, i - 1, num_salt) for i in img.shape[:2]]
    output[coords[0], coords[1]] = 255
    # Pepper
    coords = [np.random.randint(0, i - 1, num_salt) for i in img.shape[:2]]
    output[coords[0], coords[1]] = 0

    return output


def low_resolution(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Downscale then upscale to simulate low-res scans."""
    factors = {"light": 4, "medium": 8, "heavy": 16}
    factor = factors[intensity]

    h, w = img.shape[:2]
    small = cv2.resize(img, (w // factor, h // factor), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_NEAREST)


def darken(img: np.ndarray, intensity: str = "medium") -> np.ndarray:
    """Reduce brightness to simulate poor lighting."""
    factors = {"light": 0.5, "medium": 0.3, "heavy": 0.15}
    factor = factors[intensity]

    dark = img.astype(np.float32) * factor
    return np.clip(dark, 0, 255).astype(np.uint8)


def partial_occlusion(img: np.ndarray) -> np.ndarray:
    """Add multiple dark rectangles to simulate heavy obstruction (fingers, objects, shadows)."""
    h, w = img.shape[:2]
    output = img.copy()

    # Add 3-5 random dark rectangles covering 50-70% of the image
    num_rects = random.randint(3, 5)
    for _ in range(num_rects):
        rect_w = random.randint(w // 4, w // 2)
        rect_h = random.randint(h // 4, h // 2)
        x = random.randint(0, max(1, w - rect_w))
        y = random.randint(0, max(1, h - rect_h))

        overlay_color = random.randint(5, 40)
        output[y:y + rect_h, x:x + rect_w] = overlay_color

    return output


# =============================================================================
# DIGITAL/SLIDE augmentations — need HEAVY because bold text on white survives
# =============================================================================
DIGITAL_AUGMENTATIONS = [
    ("gaussian_blur_heavy", lambda img: gaussian_blur(img, "heavy")),
    ("motion_blur_heavy", lambda img: motion_blur(img, "heavy")),
    ("noise_heavy", lambda img: add_noise(img, "heavy")),
    ("low_res_heavy", lambda img: low_resolution(img, "heavy")),
    ("dark_heavy", lambda img: darken(img, "heavy")),
    ("blur_and_noise", lambda img: add_noise(gaussian_blur(img, "heavy"), "medium")),
    ("blur_and_dark", lambda img: darken(gaussian_blur(img, "heavy"), "medium")),
    ("blur_and_lowres", lambda img: low_resolution(gaussian_blur(img, "heavy"), "medium")),
    ("dark_and_noise", lambda img: add_noise(darken(img, "heavy"), "medium")),
    ("motion_and_noise", lambda img: add_noise(motion_blur(img, "heavy"), "medium")),
    ("motion_and_dark", lambda img: darken(motion_blur(img, "heavy"), "medium")),
    ("jpeg_blur_dark", lambda img: darken(gaussian_blur(jpeg_compression(img, "heavy"), "medium"), "medium")),
    ("blur_dark_noise", lambda img: add_noise(darken(gaussian_blur(img, "heavy"), "heavy"), "medium")),
    ("noise_and_occlusion", lambda img: partial_occlusion(add_noise(img, "heavy"))),
    ("blur_lowres_dark", lambda img: darken(low_resolution(gaussian_blur(img, "heavy"), "medium"), "medium")),
]

# =============================================================================
# HANDWRITTEN augmentations — need MEDIUM because photos already have low contrast
# Handwritten photos have shadows, uneven lighting — heavy destroys them completely
# =============================================================================
HANDWRITTEN_AUGMENTATIONS = [
    # Single heavy — enough to destroy handwritten text (which has lower contrast)
    ("gaussian_blur_heavy", lambda img: gaussian_blur(img, "heavy")),
    ("motion_blur_heavy", lambda img: motion_blur(img, "heavy")),
    ("low_res_heavy", lambda img: low_resolution(img, "heavy")),
    ("dark_heavy", lambda img: darken(img, "heavy")),
    ("occlusion", lambda img: partial_occlusion(img)),
    # Combinations at medium — stacking 2 mediums makes handwritten unreadable
    ("blur_and_noise", lambda img: add_noise(gaussian_blur(img, "medium"), "medium")),
    ("blur_and_dark", lambda img: darken(gaussian_blur(img, "medium"), "medium")),
    ("dark_and_noise", lambda img: add_noise(darken(img, "medium"), "medium")),
    ("motion_and_dark", lambda img: darken(motion_blur(img, "medium"), "medium")),
    ("lowres_and_noise", lambda img: add_noise(low_resolution(img, "medium"), "medium")),
    ("blur_and_lowres", lambda img: low_resolution(gaussian_blur(img, "medium"), "medium")),
    ("motion_and_noise", lambda img: add_noise(motion_blur(img, "medium"), "medium")),
    ("dark_and_lowres", lambda img: low_resolution(darken(img, "medium"), "medium")),
    ("blur_dark_noise", lambda img: add_noise(darken(gaussian_blur(img, "medium"), "medium"), "light")),
    ("occlusion_and_blur", lambda img: gaussian_blur(partial_occlusion(img), "medium")),
]


def _is_handwritten(filename: str) -> bool:
    """Check if image is from handwritten source based on filename."""
    return "handwritten" in filename.lower()


def augment_dataset(
    readable_dir: str,
    unreadable_dir: str,
    target_count: int = 1000,
):
    """
    Generate unreadable images by augmenting readable images.

    Args:
        readable_dir: Path to clean/readable images
        unreadable_dir: Output path for augmented/unreadable images
        target_count: Target number of unreadable images to generate
    """
    readable_path = Path(readable_dir)
    unreadable_path = Path(unreadable_dir)
    unreadable_path.mkdir(parents=True, exist_ok=True)

    # Collect all readable images
    extensions = {".png", ".jpg", ".jpeg"}
    readable_images = [
        f for f in readable_path.iterdir()
        if f.suffix.lower() in extensions
    ]

    if not readable_images:
        print(f"No readable images found in {readable_dir}")
        return 0

    # Split by source type
    handwritten = [f for f in readable_images if _is_handwritten(f.name)]
    digital = [f for f in readable_images if not _is_handwritten(f.name)]

    print(f"Found {len(readable_images)} readable images ({len(digital)} digital, {len(handwritten)} handwritten)")
    print(f"Target unreadable count: {target_count}")
    print(f"Digital augmentations: {len(DIGITAL_AUGMENTATIONS)} (heavy)")
    print(f"Handwritten augmentations: {len(HANDWRITTEN_AUGMENTATIONS)} (medium)")
    print()

    count = 0
    aug_index_digital = 0
    aug_index_handwritten = 0

    while count < target_count:
        for img_file in readable_images:
            if count >= target_count:
                break

            # Pick augmentation based on source type
            if _is_handwritten(img_file.name):
                augs = HANDWRITTEN_AUGMENTATIONS
                if aug_index_handwritten < len(augs):
                    aug_name, aug_fn = augs[aug_index_handwritten]
                    aug_index_handwritten += 1
                else:
                    aug_name, aug_fn = random.choice(augs)
            else:
                augs = DIGITAL_AUGMENTATIONS
                if aug_index_digital < len(augs):
                    aug_name, aug_fn = augs[aug_index_digital]
                    aug_index_digital += 1
                else:
                    aug_name, aug_fn = random.choice(augs)

            try:
                # Load image
                img = cv2.imread(str(img_file))
                if img is None:
                    continue

                # Apply augmentation
                degraded = aug_fn(img)

                # Save
                stem = img_file.stem
                out_name = f"unreadable_{stem}_{aug_name}_{count + 1:04d}.png"
                out_file = unreadable_path / out_name
                cv2.imwrite(str(out_file), degraded)
                count += 1

                if count % 100 == 0:
                    print(f"  Generated {count}/{target_count} unreadable images...")

            except Exception as e:
                print(f"  ERROR augmenting {img_file.name} with {aug_name}: {e}")

    print(f"\nTotal unreadable images generated: {count}")
    return count


if __name__ == "__main__":
    base = Path(__file__).parent.parent
    augment_dataset(
        readable_dir=str(base / "generated" / "readable"),
        unreadable_dir=str(base / "generated" / "unreadable"),
        target_count=1000,
    )
