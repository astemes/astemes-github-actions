"""Puts all changes of a VI into one picture before and one after.

LabVIEW writes a separate pair of pictures for every change. Each shows a part of the diagram, faded,
with a coloured frame around one object. It also writes the whole diagram without any marks. This finds
the frames, and where they belong on the whole diagram.
"""
import base64
import io

import numpy
from PIL import Image

FRAMES = {"added": (0, 191, 0), "deleted": (207, 0, 0), "changed": (63, 0, 191)}
FADED = 0.4        # how much of the original colour is left outside a frame
MARGIN = (200, 90)  # diagram to show around the changes, in pixels
NEAR = 120          # distance to a change that is still compared, in pixels
LEAST = (1000, 400)  # smallest part of a diagram to show
BORDER = 14         # empty border around a diagram


def load(path):
    try:
        with Image.open(path) as image:
            return numpy.asarray(image.convert("RGB")).astype(numpy.int16)
    except (OSError, ValueError):
        return None


def encode(pixels):
    image = Image.fromarray(pixels.astype(numpy.uint8))
    if image.getcolors(256):
        image = image.quantize(256, dither=Image.Dither.NONE)  # exact, as there are no more colours than that
    file = io.BytesIO()
    image.save(file, "PNG", optimize=True)
    return base64.b64encode(file.getvalue()).decode("ascii")


def find_frame(window, tolerance=2):
    """Returns (kind, (left, top, right, bottom)) of the coloured frame, or None."""
    best = None
    for kind, colour in FRAMES.items():
        hit = (abs(window - numpy.array(colour)) <= tolerance).all(axis=2)
        # Only long straight runs: single pixels of the same colour also occur in icons.
        rows, columns = numpy.flatnonzero(hit.sum(axis=1) >= 8), numpy.flatnonzero(hit.sum(axis=0) >= 8)
        if len(rows) and len(columns) and (best is None or hit.sum() > best[0]):
            best = hit.sum(), kind, (int(columns[0]), int(rows[0]), int(columns[-1]) + 1, int(rows[-1]) + 1)
    return best and best[1:]


def edges(pixels):
    result = numpy.zeros(pixels.shape[:2], numpy.float32)
    result[:, 1:] += (pixels[:, 1:] != pixels[:, :-1]).any(axis=2)
    result[1:, :] += (pixels[1:, :] != pixels[:-1, :]).any(axis=2)
    return result


class View:
    """A picture to put marks on, prepared for finding where a window belongs on it."""

    def __init__(self, pixels):
        self.pixels, self.spectra = pixels, {}

    def locate(self, window):
        """Returns (x, y), where the top left corner of the window is on this picture."""
        height, width = self.pixels.shape[:2]
        # Rounded up, because the transform is slow for sizes with a large prime factor.
        shape = tuple(-(-(a + b) // 128) * 128 for a, b in zip((height, width), window.shape))
        if shape not in self.spectra:
            self.spectra[shape] = numpy.fft.rfft2(edges(self.pixels), shape)
        match = numpy.fft.irfft2(self.spectra[shape] * numpy.conj(numpy.fft.rfft2(edges(window), shape)), shape)
        y, x = numpy.unravel_index(int(match.argmax()), match.shape)
        return int(x if x < width else x - shape[1]), int(y if y < height else y - shape[0])


def shows(view, window, area, offset):
    """Whether an area of the window is on the view. It is not if it belongs to a hidden case.

    Compares the lines, because the colours in a window are faded. On real diagrams 0.66 or more of
    them agree if the area is there, and 0.28 or less if another case is in front.
    """
    x, y = offset
    height, width = view.shape[:2]
    left, top = max(area[0], -x, 0), max(area[1], -y, 0)
    right, bottom = min(area[2], width - x, window.shape[1]), min(area[3], height - y, window.shape[0])
    if bottom <= top or right <= left:
        return True  # outside the diagram, so there is nothing to see
    here = edges(window[top:bottom, left:right]) > 0
    there = edges(view[top + y:bottom + y, left + x:right + x]) > 0
    return (here & there).sum() >= 0.5 * (here | there).sum()


def unfade(window):
    full = 255 - (255 - window) / FADED
    faded = (full >= -8).all(axis=2, keepdims=True)
    return numpy.where(faded, full.clip(0, 255), window).astype(numpy.int16)


class Side:
    """The pictures of one version: the whole diagram, then one for each hidden case with a change."""

    def __init__(self, whole):
        self.views = [] if whole is None else [View(whole)]

    def place(self, window, frame, other):
        """Returns (view, box) of the framed object. Adds a view if none shows the place.

        Without a frame, the place is where the other version has its frame, and there is no box."""
        if frame:
            area = frame[0] + 6, frame[1] + 6, frame[2] - 6, frame[3] - 6
        else:
            area = other[0] - NEAR, other[1] - NEAR, other[2] + NEAR, other[3] + NEAR
        for number, view in enumerate(self.views):
            x, y = view.locate(window)
            if shows(view.pixels, window, area, (x, y)):
                return number, frame and (frame[0] + x, frame[1] + y, frame[2] + x, frame[3] + y)
        view = unfade(window)
        if frame:
            inside = (slice(frame[1], frame[3]), slice(frame[0], frame[2]))
            view[inside] = window[inside]
            view = erase_frame(view, frame)
        self.views.append(View(view))
        return len(self.views) - 1, frame


def erase_frame(view, frame):
    for colour in FRAMES.values():
        hit = (abs(view - numpy.array(colour)) <= 2).all(axis=2)
        outer = numpy.zeros_like(hit)
        outer[frame[1]:frame[3], frame[0]:frame[2]] = True
        outer[frame[1] + 6:frame[3] - 6, frame[0] + 6:frame[2] - 6] = False
        view[hit & outer] = 255
    return view


def trim(pixels, boxes=()):
    """Cuts off the empty border, but leaves room for the marks. Returns the pixels and the moved boxes."""
    different = (pixels != pixels[0, 0]).any(axis=2)
    rows, columns = numpy.flatnonzero(different.any(axis=1)), numpy.flatnonzero(different.any(axis=0))
    if len(rows):
        top, left = max(int(rows[0]) - BORDER, 0), max(int(columns[0]) - BORDER, 0)
        corner = pixels[0, 0]
        pixels = pixels[top:int(rows[-1]) + BORDER, left:int(columns[-1]) + BORDER]
    else:
        top, left, corner = 0, 0, pixels[0, 0]
    padded = numpy.empty((pixels.shape[0] + 2 * BORDER, pixels.shape[1] + 2 * BORDER, 3), pixels.dtype)
    padded[:] = corner
    padded[BORDER:-BORDER, BORDER:-BORDER] = pixels
    height, width = padded.shape[:2]
    x, y = BORDER - left, BORDER - top
    return padded, [(max(box[0] + x, 2), max(box[1] + y, 2), min(box[2] + x, width - 2), min(box[3] + y, height - 2))
                    for box in boxes]


def around(boxes, size):
    """The part to show for these boxes: with a margin, and not smaller than is useful."""
    result = []
    for low, high, margin, least, end in ((0, 2, MARGIN[0], LEAST[0], size[0]), (1, 3, MARGIN[1], LEAST[1], size[1])):
        start, stop = min(box[low] for box in boxes) - margin, max(box[high] for box in boxes) + margin
        missing = max(least - (stop - start), 0) // 2
        result.append((max(start - missing, 0), min(stop + missing, end)))
    return result[0][0], result[1][0], result[0][1], result[1][1]


def pair(views, marks=((), ())):
    """The pictures of before and after, with the part to show and the marks as (number, kind, box)."""
    sides = []
    for view, found in zip(views, marks):
        if view is None:
            sides.append(None)
            continue
        pixels, boxes = trim(view, [box for *_, box in found])
        height, width = pixels.shape[:2]
        sides.append({"pixels": pixels, "width": width, "height": height, "part": around(boxes, (width, height)) if boxes else None,
                      "marks": [(number, kind, box) for (number, kind, _), box in zip(found, boxes)]})
    shown = [side for side in sides if side]
    for side, other in (sides, sides[::-1]):
        if side and other and other["part"] and not side["part"]:
            # Nothing is marked on this side, so show the place that looks most like the other side.
            left, top, right, bottom = other["part"]
            x, y = View(side["pixels"]).locate(other["pixels"][top:bottom, left:right])
            x, y = min(max(x, 0), side["width"] - 1), min(max(y, 0), side["height"] - 1)
            side["part"] = around([(x + MARGIN[0], y + MARGIN[1], x + right - left - MARGIN[0], y + bottom - top - MARGIN[1])],
                                  (side["width"], side["height"]))
    # Both sides are cut, or none, because they are compared by eye.
    cut = any(side["part"] and area(side["part"]) < 0.6 * side["width"] * side["height"] for side in shown)
    for side in shown:
        if not cut or not side["part"]:
            side["part"] = (0, 0, side["width"], side["height"])
        side["data"] = encode(side.pop("pixels"))
    return {"cut": cut, "pictures": sides}


def area(box):
    return (box[2] - box[0]) * (box[3] - box[1])


def combine(whole, changes):
    """Combines the pictures of changes, which are pairs of windows, on the pair of whole diagrams.

    Returns the pairs of pictures to show, and for every change its number, or None if it has no mark.
    """
    sides = [Side(view) for view in whole]
    groups = {}  # the views before and after -> the marks on each
    for index, windows in enumerate(changes):
        frames = [None if window is None else find_frame(window) for window in windows]
        if not any(frames):
            continue
        spots = [None if window is None else side.place(window, frame and frame[1], other and other[1])
                 for side, window, frame, other in zip(sides, windows, frames, frames[::-1])]
        marks = groups.setdefault(tuple(spot[0] if spot else 0 for spot in spots), ([], []))
        for found, frame, spot in zip(marks, frames, spots):
            if frame:
                found.append((index, frame[0], spot[1]))

    order, pairs = {}, []
    for key, marks in sorted(groups.items()):
        for *_, index in sorted((box[0], box[1], index) for found in reversed(marks) for index, _, box in found):
            order.setdefault(index, len(order) + 1)
        views = [side.views[number].pixels if side.views else None for side, number in zip(sides, key)]
        pairs.append(pair(views, [[(order[index], kind, box) for index, kind, box in found] for found in marks]))
    return pairs, [order.get(index) for index in range(len(changes))]
