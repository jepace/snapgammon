"""Board preprocessing: detect the board quadrilateral and warp it to a clean
top-down rectangle before sending to the vision model.

OpenCV is optional. If not installed, load_image returns a PIL Image and
detect_and_warp is a no-op (returns the original with success=False).
"""

import io
from PIL import Image, ImageOps

try:
    import cv2
    import numpy as np
    CV2_AVAILABLE = True
except ImportError:
    CV2_AVAILABLE = False

_CV2 = CV2_AVAILABLE  # internal alias


def load_image(file_bytes: bytes):
    """Load image bytes into a BGR numpy array (or PIL Image if cv2 absent)."""
    pil = Image.open(io.BytesIO(file_bytes))
    pil = ImageOps.exif_transpose(pil)
    pil = pil.convert("RGB")
    if _CV2:
        return cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
    return pil


def detect_and_warp(img, target_size: int = 1024):
    """Perspective-warp the board image. Returns (img, success).

    If cv2 is not available, returns (img, False) immediately.
    """
    if not _CV2:
        return img, False

    h, w = img.shape[:2]
    scale = target_size / max(h, w)
    resized = cv2.resize(img, (int(w * scale), int(h * scale)))

    gray = cv2.cvtColor(resized, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (7, 7), 0)
    edges = cv2.Canny(blurred, 30, 100)
    edges = cv2.dilate(edges, np.ones((3, 3), np.uint8), iterations=2)

    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)

    board_contour = None
    rh, rw = resized.shape[:2]
    min_area = rh * rw * 0.1

    for cnt in contours[:10]:
        peri = cv2.arcLength(cnt, True)
        approx = cv2.approxPolyDP(cnt, 0.02 * peri, True)
        if len(approx) == 4 and cv2.contourArea(approx) > min_area:
            board_contour = approx.reshape(4, 2).astype("float32")
            break

    if board_contour is None:
        return resized, False

    rect = _order_corners(board_contour)
    if not _is_plausible_board(rect, rh, rw):
        return resized, False

    tl, tr, br, bl = rect
    width = int(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    height = int(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))

    dst = np.array([[0, 0], [width - 1, 0], [width - 1, height - 1], [0, height - 1]], dtype="float32")
    M = cv2.getPerspectiveTransform(rect, dst)
    warped = cv2.warpPerspective(resized, M, (width, height))
    return warped, True


def _is_plausible_board(rect, img_h: int, img_w: int) -> bool:
    """Sanity-check a detected quad before warping.

    Rejects quads that are too small, too square/too elongated (backgammon
    boards are roughly 1.5–2.5:1 landscape or portrait), or not convex.
    """
    tl, tr, br, bl = rect
    w = float(max(np.linalg.norm(br - bl), np.linalg.norm(tr - tl)))
    h = float(max(np.linalg.norm(tr - br), np.linalg.norm(tl - bl)))
    if w == 0 or h == 0:
        return False

    # Must cover at least 20% of the image area
    area = cv2.contourArea(rect)
    if area < img_h * img_w * 0.20:
        return False

    # Aspect ratio: board is wider than tall or taller than wide, but not extreme
    ratio = max(w, h) / min(w, h)
    if ratio < 1.1 or ratio > 4.0:
        return False

    # Must be convex
    hull = cv2.convexHull(rect.astype("int32"))
    if len(hull) != 4:
        return False

    return True


def _order_corners(pts):
    rect = np.zeros((4, 2), dtype="float32")
    s = pts.sum(axis=1)
    rect[0] = pts[np.argmin(s)]
    rect[2] = pts[np.argmax(s)]
    diff = np.diff(pts, axis=1)
    rect[1] = pts[np.argmin(diff)]
    rect[3] = pts[np.argmax(diff)]
    return rect


def bgr_to_jpeg_bytes(img, quality: int = 90) -> bytes:
    if _CV2 and not isinstance(img, Image.Image):
        _, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
        return buf.tobytes()
    buf = io.BytesIO()
    if not isinstance(img, Image.Image):
        img = Image.fromarray(img)
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def bgr_to_pil(img) -> Image.Image:
    if isinstance(img, Image.Image):
        return img
    return Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
