"""TrustRay: hide a message outside the important part of an X-ray, then undo it.

ROI  = Region of Interest (the important part). Never changed.
RONI = Region of Non-Interest (everything else). The message hides here.

Usage:
    python trustray.py "message"                       synthetic practice image
    python trustray.py "message" data/chest_pa.png     real X-ray

Only the Python standard library is needed.
"""
import json
import random
import struct
import sys
import zlib
from pathlib import Path

SIZE = 256                # synthetic image width and height

# Hand-drawn ROI for each image, as boxes: left, top, right, bottom
# (right and bottom excluded).
ROIS = {
    "synthetic": [(48, 40, 208, 220)],
    # Two boxes: lung tops, then everything below. The side marker stays outside.
    "chest_pa": [(450, 130, 1950, 245), (110, 245, 2280, 1956)],
    "chf": [(220, 20, 760, 110), (30, 110, 935, 866)],
    "sarcoid": [(230, 25, 900, 150), (20, 150, 1075, 1017)],
    "pneumothorax": [(200, 25, 780, 150), (20, 150, 940, 956)],
    # The "L" side marker stays outside.
    "effusion": [(230, 10, 880, 150), (95, 150, 1010, 1050)],
}
# Tinted scans that are converted to grayscale before anything else happens.
TINTED = {"chf"}
HEADER_BITS = 16          # stores the message length in bytes


HERE = Path(__file__).parent
ROI_DIR = HERE / "rois"   # approved ROI files, one per image


def valid_boxes(boxes, width, height):
    """True if every box is four whole numbers lying inside the image."""
    return (isinstance(boxes, (list, tuple)) and len(boxes) > 0 and all(
        isinstance(box, (list, tuple)) and len(box) == 4
        and all(type(v) is int for v in box)
        and 0 <= box[0] < box[2] <= width and 0 <= box[1] < box[3] <= height
        for box in boxes))


def roi_for(name):
    """Returns (boxes, approved). An approved file wins over the hand-drawn ROI."""
    path = ROI_DIR / f"{name}.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data.get("approved") is True:
            if not valid_boxes(data.get("boxes"), *data.get("size", (0, 0))):
                raise ValueError(f"{path.name} holds invalid boxes")
            return [tuple(box) for box in data["boxes"]], True
    if name not in ROIS:
        raise KeyError(f"No ROI defined for '{name}'. Add its boxes to ROIS.")
    return ROIS[name], False


def output_folder(name):
    """Results made with an approved ROI are kept apart from hand-drawn ones."""
    folder = HERE / "output" / name
    return folder / "approved" if roi_for(name)[1] else folder


def make_xray(seed=7):
    """A practice image: dark noisy border, bright chest, two darker lungs."""
    rng = random.Random(seed)

    def inside(x, y, cx, cy, rx, ry):
        return ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1

    image = []
    for y in range(SIZE):
        row = []
        for x in range(SIZE):
            if inside(x, y, 90, 125, 28, 70) or inside(x, y, 166, 125, 28, 70):
                value = rng.gauss(70, 8)    # lungs
            elif inside(x, y, 128, 140, 100, 125):
                value = rng.gauss(160, 8)   # chest
            else:
                value = rng.gauss(10, 2)    # background
            row.append(max(0, min(255, round(value))))
        image.append(row)
    return image


def roni_pixels(image, roi):
    """Positions outside every ROI box, always in the same order."""
    for y in range(len(image)):
        spans = [(left, right) for left, top, right, bottom in roi if top <= y < bottom]
        for x in range(len(image[y])):
            if not any(left <= x < right for left, right in spans):
                yield x, y


def hide(image, roi, message):
    """Histogram shifting. Returns (marked image, key). Takes text or bytes."""
    data = message.encode("utf-8") if isinstance(message, str) else bytes(message)
    if len(data) >= 2 ** HEADER_BITS:
        raise ValueError("message is too long")
    payload = struct.pack(">H", len(data)) + data
    bits = [(byte >> shift) & 1 for byte in payload for shift in range(7, -1, -1)]

    counts = [0] * 256
    for x, y in roni_pixels(image, roi):
        counts[image[y][x]] += 1
    peak = max(range(255), key=counts.__getitem__)  # most common brightness
    empty = next((v for v in range(peak + 1, 256) if counts[v] == 0), None)
    if empty is None:
        raise ValueError("no unused brightness level above the peak in the RONI")
    if len(bits) > counts[peak]:
        raise ValueError(f"message needs {len(bits)} bits, room for {counts[peak]}")

    marked = [row[:] for row in image]
    remaining = iter(bits)
    for x, y in roni_pixels(image, roi):
        value = image[y][x]
        if peak < value < empty:
            marked[y][x] = value + 1                   # make room next to the peak
        elif value == peak:
            marked[y][x] = value + next(remaining, 0)  # peak = 0, peak + 1 = 1
    return marked, (peak, empty)


def reveal(marked, roi, key, as_bytes=False):
    """Returns (message, restored original image)."""
    peak, empty = key
    restored = [row[:] for row in marked]
    bits = []
    for x, y in roni_pixels(marked, roi):
        value = marked[y][x]
        if value in (peak, peak + 1):
            bits.append(value - peak)
            restored[y][x] = peak
        elif peak + 1 < value <= empty:
            restored[y][x] = value - 1

    def to_bytes(chunk):
        return bytes(int("".join(map(str, chunk[i:i + 8])), 2)
                     for i in range(0, len(chunk), 8))

    length = struct.unpack(">H", to_bytes(bits[:HEADER_BITS]))[0]
    data = to_bytes(bits[HEADER_BITS:HEADER_BITS + length * 8])
    return (data if as_bytes else data.decode("utf-8")), restored


def roi_unchanged(a, b, roi):
    return all(a[y][left:right] == b[y][left:right]
               for left, top, right, bottom in roi for y in range(top, bottom))


def load_png(path, tinted=False):
    """Read an 8-bit PNG that holds a grayscale picture.

    With tinted=True a coloured scan is converted to grayscale by brightness.
    """
    raw = Path(path).read_bytes()
    if raw[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG file")
    position, compressed = 8, b""
    while position < len(raw):
        length = int.from_bytes(raw[position:position + 4], "big")
        kind = raw[position + 4:position + 8]
        body = raw[position + 8:position + 8 + length]
        if kind == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", body)
        elif kind == b"IDAT":
            compressed += body
        position += 12 + length

    channels = {0: 1, 2: 3, 4: 2, 6: 4}.get(colour)
    if depth != 8 or interlace or channels is None:
        raise ValueError("only 8-bit, non-interlaced, non-palette PNG is supported")

    data = zlib.decompress(compressed)
    stride = width * channels
    previous, image = bytearray(stride), []
    for y in range(height):
        start = y * (stride + 1)
        mode = data[start]
        row = bytearray(data[start + 1:start + 1 + stride])
        if mode:  # undo the PNG row filter
            for i in range(stride):
                left = row[i - channels] if i >= channels else 0
                up = previous[i]
                corner = previous[i - channels] if i >= channels else 0
                if mode == 1:
                    guess = left
                elif mode == 2:
                    guess = up
                elif mode == 3:
                    guess = (left + up) // 2
                else:  # Paeth
                    p = left + up - corner
                    pa, pb, pc = abs(p - left), abs(p - up), abs(p - corner)
                    guess = left if pa <= pb and pa <= pc else up if pb <= pc else corner
                row[i] = (row[i] + guess) & 255
        previous = row

        gray = row[0::channels]
        if colour in (2, 6) and not (gray == row[1::channels] == row[2::channels]):
            if not tinted:
                raise ValueError("image has colour; expected a grayscale X-ray")
            gray = [(299 * r + 587 * g + 114 * b + 500) // 1000 for r, g, b in
                    zip(row[0::channels], row[1::channels], row[2::channels])]
        if colour in (4, 6) and row[channels - 1::channels].count(255) != width:
            raise ValueError("image has transparency")
        image.append(list(gray))
    return image


def save_png(path, image):
    """Write an 8-bit grayscale PNG."""
    def chunk(kind, body):
        return (struct.pack(">I", len(body)) + kind + body
                + struct.pack(">I", zlib.crc32(kind + body)))

    header = struct.pack(">IIBBBBB", len(image[0]), len(image), 8, 0, 0, 0, 0)
    pixels = b"".join(b"\x00" + bytes(row) for row in image)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header)
                     + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def with_roi_box(image, roi):
    """A copy with the ROI boxes outlined, for viewing only."""
    boxed = [row[:] for row in image]
    thick = max(1, len(image[0]) // 400)
    for left, top, right, bottom in roi:
        for y in range(top, bottom):
            edge_row = y < top + thick or y >= bottom - thick
            for x in range(left, right):
                if edge_row or x < left + thick or x >= right - thick:
                    boxed[y][x] = 255
    return boxed


def main():
    message = sys.argv[1] if len(sys.argv) > 1 else "TrustRay: scan 001 is authentic"
    out = Path(__file__).parent / "output"
    if len(sys.argv) > 2:
        source = Path(sys.argv[2])
        try:
            roi, approved = roi_for(source.stem)
        except KeyError as error:
            sys.exit(error.args[0])
        original = load_png(source, source.stem in TINTED)
        out = output_folder(source.stem)
        print(f"ROI            : {'approved file' if approved else 'hand-drawn'}")
    else:
        original, roi = make_xray(), ROIS["synthetic"]

    marked, key = hide(original, roi, message)
    out.mkdir(parents=True, exist_ok=True)
    for name, image in [("original", original), ("marked", marked),
                        ("roi_box", with_roi_box(original, roi))]:
        save_png(out / f"{name}.png", image)

    # Check what was actually written to disk, not only what is in memory.
    saved = load_png(out / "marked.png")
    found, restored = reveal(saved, roi, key)
    save_png(out / "restored.png", restored)

    changed = sum(a != b for r, s in zip(original, saved) for a, b in zip(r, s))
    largest = max(abs(a - b) for r, s in zip(original, saved) for a, b in zip(r, s))
    total = len(original) * len(original[0])
    checks = {
        "Message comes out exactly": found == message,
        "ROI is unchanged": roi_unchanged(original, saved, roi),
        "Original is fully restored": load_png(out / "restored.png") == original,
    }
    print(f"Hidden message : {message}")
    print(f"Found message  : {found}")
    print(f"Key (peak, empty brightness): {key}")
    print(f"Pixels changed : {changed} of {total} ({changed / total:.1%}), "
          f"largest step {largest}")
    for name, passed in checks.items():
        print(f"{'PASS' if passed else 'FAIL'}  {name}")
    print(f"Images saved in: {out}")
    sys.exit(0 if all(checks.values()) else 1)


if __name__ == "__main__":
    main()
