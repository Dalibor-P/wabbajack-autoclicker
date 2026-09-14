import ctypes
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import pyautogui

MATCH_CONFIDENCE = 0.72
EDGE_CONFIDENCE = 0.45
MATCH_SCALES = (0.80, 0.85, 0.90, 0.95, 1.00, 1.05, 1.10, 1.15, 1.20)
SEARCH_ATTEMPTS = 5
SEARCH_RETRY_DELAY = 0.3
REGION_PADDING = 120

_last_match_box = None


def enable_windows_dpi_awareness():
    """Make screenshots use physical pixels so they match the template."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _resolve_template_path(image_path):
    path = Path(image_path)
    if path.is_file():
        return path

    sibling = Path(__file__).resolve().parent / path.name
    if sibling.is_file():
        return sibling

    raise FileNotFoundError(f"Could not load template image: {image_path}")


def _load_template_gray(image_path):
    path = _resolve_template_path(image_path)
    data = np.fromfile(path, dtype=np.uint8)
    template = cv2.imdecode(data, cv2.IMREAD_GRAYSCALE)
    if template is None:
        raise ValueError(f"Could not decode template image: {path}")
    return cv2.GaussianBlur(template, (3, 3), 0)


def _screenshot_gray():
    last_error = None
    for _ in range(3):
        try:
            image = pyautogui.screenshot()
            gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
            return cv2.GaussianBlur(gray, (3, 3), 0)
        except OSError as error:
            last_error = error
            time.sleep(0.2)
    raise last_error


def _crop_region(image, region):
    if region is None:
        return image, 0, 0

    left, top, width, height = region
    image_height, image_width = image.shape[:2]
    left = max(0, left)
    top = max(0, top)
    right = min(image_width, left + width)
    bottom = min(image_height, top + height)
    if right <= left or bottom <= top:
        return image, 0, 0
    return image[top:bottom, left:right], left, top


def _expand_box(box, image_shape, padding=REGION_PADDING):
    left, top, width, height = box
    image_height, image_width = image_shape[:2]
    expanded_left = max(0, left - padding)
    expanded_top = max(0, top - padding)
    expanded_right = min(image_width, left + width + padding)
    expanded_bottom = min(image_height, top + height + padding)
    return (
        expanded_left,
        expanded_top,
        expanded_right - expanded_left,
        expanded_bottom - expanded_top,
    )


def _match_template(screen, template, min_confidence):
    screen_height, screen_width = screen.shape[:2]
    template_height, template_width = template.shape[:2]
    best_score = -1.0
    best_box = None

    for scale in MATCH_SCALES:
        width = max(8, int(template_width * scale))
        height = max(8, int(template_height * scale))
        if height >= screen_height or width >= screen_width:
            continue

        interpolation = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
        scaled = cv2.resize(template, (width, height), interpolation=interpolation)
        result = cv2.matchTemplate(screen, scaled, cv2.TM_CCOEFF_NORMED)
        _, max_val, _, max_loc = cv2.minMaxLoc(result)
        if max_val > best_score:
            best_score = float(max_val)
            best_box = (max_loc[0], max_loc[1], width, height)

    if best_box is None or best_score < min_confidence:
        return None, best_score
    return best_box, best_score


def _locate_on_screen(template_gray, screen_gray):
    global _last_match_box

    search_order = []
    if _last_match_box is not None:
        search_order.append(_expand_box(_last_match_box, screen_gray.shape))
    search_order.append(None)

    best_overall_score = -1.0
    for region in search_order:
        region_gray, offset_x, offset_y = _crop_region(screen_gray, region)

        gray_box, gray_score = _match_template(
            region_gray, template_gray, MATCH_CONFIDENCE
        )
        best_overall_score = max(best_overall_score, gray_score)
        if gray_box is not None:
            left, top, width, height = gray_box
            match = (left + offset_x, top + offset_y, width, height)
            _last_match_box = match
            return match, gray_score, "grayscale"

        edge_box, edge_score = _match_template(
            cv2.Canny(region_gray, 50, 150),
            cv2.Canny(template_gray, 50, 150),
            EDGE_CONFIDENCE,
        )
        best_overall_score = max(best_overall_score, edge_score)
        if edge_box is not None:
            left, top, width, height = edge_box
            match = (left + offset_x, top + offset_y, width, height)
            _last_match_box = match
            return match, edge_score, "edges"

    return None, best_overall_score, None


def click_on_image(image_path):
    """
    Find the Slow Download button with fuzzy OpenCV matching and click it.
    Missing the button never raises; the caller keeps looping.
    """
    try:
        template_gray = _load_template_gray(image_path)
        best_score = -1.0
        button_box = None
        method = None

        for attempt in range(1, SEARCH_ATTEMPTS + 1):
            screen_gray = _screenshot_gray()
            button_box, score, method = _locate_on_screen(template_gray, screen_gray)
            best_score = max(best_score, score)
            if button_box is not None:
                print(
                    f"Found the download button at "
                    f"[{button_box[0]}, {button_box[1]}] "
                    f"(confidence {score:.2f}, {method}, attempt {attempt})."
                )
                break
            if attempt < SEARCH_ATTEMPTS:
                time.sleep(SEARCH_RETRY_DELAY)

        if button_box is None:
            print(
                f"Couldn't find the download button "
                f"(best confidence {best_score:.2f}). Will retry on the next cycle."
            )
            return

        center = pyautogui.center(button_box)
        oldpos = pyautogui.position()
        print(f"Clicking on [{center[0]}, {center[1]}].")
        pyautogui.click(x=center[0], y=center[1])
        pyautogui.moveTo(oldpos)
    except pyautogui.FailSafeException:
        raise
    except Exception as error:
        print(f"Button search failed ({error}). Will retry on the next cycle.")
