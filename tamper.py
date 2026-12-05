"""TrustRay tamper detection: has a protected X-ray been changed?

A keyed fingerprint of the original is hidden in the RONI. Checking it tells
whether the image is untouched and, if the ROI was edited, roughly where.

Usage:
    python tamper.py protect  data/chest_pa.png
    python tamper.py verify   output/chest_pa/protected.png
    python tamper.py try-it   data/chest_pa.png

The secret comes from the TRUSTRAY_SECRET environment variable, or from the file
trustray.secret, which is created on first use. Keep it private: this is a
shared-secret fingerprint (HMAC-SHA256), so anyone holding the secret can both
check and create fingerprints. It is not a public-key signature.
"""
import hashlib
import hmac
import json
import os
import secrets
import struct
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import trustray  # noqa: E402

MAGIC = b"TR1"
GRID = 8        # the ROI's surrounding rectangle is split into GRID x GRID tiles
TILE_BYTES = 2  # per tile, used only to say where a change is
PAYLOAD_BYTES = len(MAGIC) + 32 + 32 + GRID * GRID * TILE_BYTES

AUTHENTIC = "AUTHENTIC"
ROI_ALTERED = "ROI ALTERED"
OUTSIDE_ALTERED = "ALTERED OUTSIDE THE ROI"
UNVERIFIABLE = "CANNOT VERIFY"


def load_secret():
    value = os.environ.get("TRUSTRAY_SECRET")
    if value:
        return value.encode("utf-8")
    path = HERE / "trustray.secret"
    if not path.exists():
        path.write_text(secrets.token_hex(32), encoding="ascii")
        print(f"Created a new secret in {path.name}. Keep it private.")
    return path.read_text(encoding="ascii").strip().encode("ascii")


def mac(secret, *parts):
    return hmac.new(secret, b"".join(parts), hashlib.sha256).digest()


def context(image, roi):
    """Ties a fingerprint to this image size and these ROI boxes."""
    return json.dumps([len(image[0]), len(image), [list(box) for box in roi]]).encode()


def tiles(roi):
    left = min(b[0] for b in roi)
    top = min(b[1] for b in roi)
    width = max(b[2] for b in roi) - left
    height = max(b[3] for b in roi) - top
    for row in range(GRID):
        for column in range(GRID):
            yield (left + width * column // GRID, top + height * row // GRID,
                   left + width * (column + 1) // GRID, top + height * (row + 1) // GRID)


def tile_digests(secret, image, roi):
    """One short keyed digest per tile, covering only ROI pixels."""
    found = []
    for number, (left, top, right, bottom) in enumerate(tiles(roi)):
        pixels = bytearray()
        for y in range(top, bottom):
            for box_left, box_top, box_right, box_bottom in roi:
                if box_top <= y < box_bottom:
                    pixels += bytes(image[y][max(left, box_left):max(max(left, box_left),
                                                                     min(right, box_right))])
        found.append(mac(secret, b"tile", bytes([number]), context(image, roi),
                         bytes(pixels))[:TILE_BYTES])
    return found


def image_digest(image):
    return hashlib.sha256(b"".join(bytes(row) for row in image)).digest()


def protect(image, roi, secret):
    """Returns (protected image, key). The key is needed to read it back."""
    body = image_digest(image) + b"".join(tile_digests(secret, image, roi))
    payload = MAGIC + mac(secret, MAGIC, context(image, roi), body) + body
    return trustray.hide(image, roi, payload)


def verify(image, roi, key, secret):
    """Returns (verdict, altered tiles, restored original or None)."""
    unverifiable = (UNVERIFIABLE, [], None)
    if not trustray.valid_boxes(roi, len(image[0]), len(image)):
        return unverifiable
    try:
        payload, restored = trustray.reveal(image, roi, key, as_bytes=True)
    except (ValueError, struct.error):
        return unverifiable
    if len(payload) != PAYLOAD_BYTES or not payload.startswith(MAGIC):
        return unverifiable
    tag, body = payload[len(MAGIC):len(MAGIC) + 32], payload[len(MAGIC) + 32:]
    if not hmac.compare_digest(tag, mac(secret, MAGIC, context(image, roi), body)):
        return unverifiable

    stored = [body[32 + i:32 + i + TILE_BYTES]
              for i in range(0, GRID * GRID * TILE_BYTES, TILE_BYTES)]
    current = tile_digests(secret, image, roi)
    altered = [box for box, a, b in zip(tiles(roi), stored, current) if a != b]
    if altered:
        return ROI_ALTERED, altered, None

    # Protecting the restored image again must give back exactly this image.
    # That catches any single changed pixel, including ones that carry no data.
    try:
        again, again_key = trustray.hide(restored, roi, payload)
    except ValueError:
        return OUTSIDE_ALTERED, [], None
    if image_digest(restored) != body[:32] or again != image or again_key != tuple(key):
        return OUTSIDE_ALTERED, [], None
    return AUTHENTIC, [], restored


def outline(image, boxes):
    """A copy with the given boxes outlined in white and black, for viewing."""
    shown = [row[:] for row in image]
    thick = max(2, len(image[0]) // 300)
    for left, top, right, bottom in boxes:
        for y in range(top, bottom):
            for x in range(left, right):
                depth = min(x - left, right - 1 - x, y - top, bottom - 1 - y)
                if depth < 2 * thick:
                    shown[y][x] = 255 if depth < thick else 0
    return shown


def add_spot(image, cx, cy, radius, strength=40):
    """Brighten a soft round patch, imitating an edit such as a painted nodule."""
    edited = [row[:] for row in image]
    for y in range(max(0, cy - radius), min(len(image), cy + radius + 1)):
        for x in range(max(0, cx - radius), min(len(image[0]), cx + radius + 1)):
            distance = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5 / radius
            if distance < 1:
                edited[y][x] = min(255, edited[y][x] + round(strength * (1 - distance)))
    return edited


def read_source(path):
    name = Path(path).stem
    try:
        roi = trustray.roi_for(name)[0]
    except KeyError as error:
        sys.exit(error.args[0])
    return name, trustray.load_png(path, name in trustray.TINTED), roi


def save_protected(name, protected, key, roi):
    folder = trustray.output_folder(name)
    folder.mkdir(parents=True, exist_ok=True)
    trustray.save_png(folder / "protected.png", protected)
    (folder / "protected.key.json").write_text(
        json.dumps({"roi": name, "boxes": [list(box) for box in roi],
                    "peak": key[0], "empty": key[1]}), encoding="utf-8")
    return folder / "protected.png"


def check_file(path, secret):
    path = Path(path)
    info = json.loads(path.with_name("protected.key.json").read_text(encoding="utf-8"))
    image = trustray.load_png(path)
    # The boxes used when protecting travel with the key; the fingerprint is
    # bound to them, so editing them only makes verification fail.
    roi = info.get("boxes") or trustray.ROIS[info["roi"]]
    verdict, altered, restored = verify(image, roi, (info["peak"], info["empty"]), secret)
    print(f"{path.name}: {verdict}")
    if altered:
        trustray.save_png(path.with_name("tamper_map.png"), outline(image, altered))
        print(f"  {len(altered)} ROI tile(s) changed; see tamper_map.png")
    if restored:
        trustray.save_png(path.with_name("recovered.png"), restored)
        print("  original recovered to recovered.png")
    return verdict


def try_it(path, secret):
    """Protect an image, edit copies of it, and check each one is caught."""
    name, original, roi = read_source(path)
    protected, key = protect(original, roi, secret)
    folder = save_protected(name, protected, key, roi).parent
    width, height = len(original[0]), len(original)
    outside = next(iter(trustray.roni_pixels(protected, roi)))
    one_pixel = [row[:] for row in protected]
    one_pixel[outside[1]][outside[0]] ^= 1
    spot = add_spot(protected, width // 3, height // 2, max(6, width // 60))

    cases = [("untouched", protected, secret, AUTHENTIC),
             ("painted spot in the ROI", spot, secret, ROI_ALTERED),
             ("one RONI pixel changed", one_pixel, secret, None),
             ("wrong secret", protected, b"not the secret", UNVERIFIABLE)]
    passed = True
    for label, image, used, expected in cases:
        verdict, altered, restored = verify(image, roi, key, used)
        good = verdict == expected if expected else verdict != AUTHENTIC
        if verdict == AUTHENTIC:
            good = good and restored == original
        passed &= good
        print(f"{'PASS' if good else 'FAIL'}  {label:26} -> {verdict}"
              + (f" ({len(altered)} tile(s))" if altered else ""))
        if label.startswith("painted"):
            trustray.save_png(folder / "tampered.png", image)
            trustray.save_png(folder / "tamper_map.png", outline(image, altered))
    return passed


def main():
    if len(sys.argv) != 3 or sys.argv[1] not in ("protect", "verify", "try-it"):
        sys.exit(__doc__)
    command, path = sys.argv[1], sys.argv[2]
    secret = load_secret()
    if command == "protect":
        name, original, roi = read_source(path)
        protected, key = protect(original, roi, secret)
        print(f"Protected image: {save_protected(name, protected, key, roi)}")
    elif command == "verify":
        sys.exit(0 if check_file(path, secret) == AUTHENTIC else 1)
    else:
        sys.exit(0 if try_it(path, secret) else 1)


if __name__ == "__main__":
    main()
