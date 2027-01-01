"""
Image optimization utilities.
Resizes uploaded images to reasonable maximum dimensions, converts to JPEG for
smaller file sizes, and removes what a phone records in a photo, which can
include where it was taken.
"""

import io
import logging

from django.core.exceptions import ValidationError
from PIL import ExifTags, Image, ImageOps

logger = logging.getLogger(__name__)

# A small file can hold an enormous picture, and opening one fills the server's
# memory. Pillow refuses to open anything over twice its MAX_IMAGE_PIXELS.
MAX_MEGAPIXELS = 64
TOO_LARGE = (
    f"This picture is too large (over {MAX_MEGAPIXELS} megapixels). "
    "Please make it smaller and try again."
)

# Maximum dimensions for different image types
MAX_PROFILE_SIZE = (800, 800)
MAX_HEADER_SIZE = (1600, 600)
MAX_PRODUCT_SIZE = (1200, 1200)
MAX_MEDIA_SIZE = (1920, 1080)
MAX_POSTER_SIZE = (1600, 2000)

JPEG_QUALITY = 85


def limit_image_size():
    """Apply MAX_MEGAPIXELS everywhere. Called once, at startup."""
    from django import forms

    Image.MAX_IMAGE_PIXELS = MAX_MEGAPIXELS * 1_000_000 // 2
    forms.ImageField.default_error_messages = {
        **forms.ImageField.default_error_messages,
        "invalid_image": (
            "We couldn't open this picture. If it's a HEIC photo from an iPhone, save it "
            "as a JPEG first. Otherwise it may be damaged, not a picture, "
            f"or too large (over {MAX_MEGAPIXELS} megapixels)."
        ),
    }


def check_image_size(file):
    """
    Refuse an enormous picture in a plain file field. Image fields don't need
    this: Django opens those itself.
    """
    try:
        Image.open(file)  # reads only the size, not the picture
    except Image.DecompressionBombError:
        raise ValidationError(TOO_LARGE)
    except Exception:
        pass  # not something Pillow reads, so it is never opened
    finally:
        file.seek(0)


def _needs_rewrite(img):
    """True if a new upload shouldn't be stored as it arrived."""
    if getattr(img, "is_animated", False):
        return False  # rewriting would keep only the first frame
    if img.format in ("HEIF", "AVIF"):
        return True  # many browsers can't show these
    return bool(img.getexif() or "xmp" in img.info or "XML:com.adobe.xmp" in img.info)


def optimize_image(image_field, max_size, quality=JPEG_QUALITY):
    """
    Resize an image field if it exceeds max_size dimensions, and strip the
    metadata from a new upload. Converts to JPEG for compression (except images
    with transparency). Returns True if the image was modified, False otherwise.
    """
    if not image_field:
        return False

    try:
        return _optimize(image_field, max_size, quality)
    except Exception:
        logger.warning("Could not optimize image: %s", image_field.name)
        return False


def optimize_upload(image_field, max_size):
    """optimize_image, but only for a file that hasn't been stored yet."""
    if image_field and not image_field._committed:
        return optimize_image(image_field, max_size)
    return False


def _optimize(image_field, max_size, quality):
    img = Image.open(image_field)
    is_new = not getattr(image_field, "_committed", True)
    rewrite = is_new and _needs_rewrite(img)

    # Phones store photos sideways with a note saying which way is up.
    source_info = dict(img.info)
    sideways = img.getexif().get(ExifTags.Base.Orientation, 1) >= 5
    original_size = img.size[::-1] if sideways else img.size
    too_big = original_size[0] > max_size[0] or original_size[1] > max_size[1]
    if not too_big and not rewrite:
        return False

    # Resize maintaining aspect ratio (does nothing if it already fits). Doing
    # this first lets Pillow read a large JPEG at a smaller size, which saves
    # a lot of memory. Then turn the picture itself, because the note about
    # which way is up is lost when it's saved again.
    img.thumbnail(max_size[::-1] if sideways else max_size, Image.LANCZOS)
    ImageOps.exif_transpose(img, in_place=True)

    # Save back to the field
    buffer = io.BytesIO()
    # The colour profile matters for how it looks; it isn't personal.
    profile = source_info.get("icc_profile") if img.mode in ("RGB", "RGBA") else None

    # Keep PNG if it has transparency, otherwise convert to JPEG
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        img.save(buffer, format="PNG", optimize=True, icc_profile=profile)
        if not image_field.name.lower().endswith(".png"):
            image_field.name = image_field.name.rsplit(".", 1)[0] + ".png"
    else:
        if img.mode != "RGB":
            img = img.convert("RGB")
        img.save(buffer, format="JPEG", quality=quality, optimize=True, icc_profile=profile)
        if not image_field.name.lower().endswith((".jpg", ".jpeg")):
            image_field.name = image_field.name.rsplit(".", 1)[0] + ".jpg"

    buffer.seek(0)
    from django.core.files.base import ContentFile
    image_field.save(image_field.name, ContentFile(buffer.read()), save=False)

    logger.info(
        "Optimized image %s: %dx%d → %dx%d",
        image_field.name, original_size[0], original_size[1], img.size[0], img.size[1],
    )
    return True
