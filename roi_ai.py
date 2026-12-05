"""Let a vision model propose the ROI. Code checks it; a person approves it.

Usage:
    python roi_ai.py ask [aws-profile]            paid model calls; resumable
    python roi_ai.py check                        offline: checks and previews
    python roi_ai.py approve NAME MODEL REPEAT    offline: save one proposal

Nothing is used for hiding until a person runs "approve". The comparison is
with hand-drawn boxes, which are not a radiologist's outline.
"""
import json
import math
import re
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import tamper  # noqa: E402
import trustray  # noqa: E402
import vqa  # noqa: E402

CASES = ["chest_pa", "chf", "sarcoid", "pneumothorax", "effusion"]
REPEATS = 3
SCALE = 1000            # models are asked for coordinates from 0 to SCALE
MAX_BOXES = 4
SHARE = (0.30, 0.97)    # plausible share of the image covered by an ROI
PASS_COVERAGE = 0.95    # share of the hand-drawn ROI that must be covered
# Side markers, as pixel boxes, on the images that have one.
MARKERS = {"chest_pa": (2005, 0, 2120, 237), "effusion": (955, 42, 990, 92)}

PROMPT = (
    "This is a chest X-ray. Mark the region needed for diagnosis: both lungs "
    "completely, including the lung tops and the lower outer corners, and the "
    "heart. Leave side letters and other markers outside. Use 1 to 4 rectangles. "
    "Give coordinates as integers from 0 to 1000, relative to image width and "
    "height, with 0,0 at the top left. Reply with JSON only, in this form: "
    '{"boxes": [[x_min, y_min, x_max, y_max]]}'
)

REPLIES = HERE / "output" / "roi" / "replies.json"


def parse_reply(text):
    """Pull the boxes out of a model reply, or raise ValueError saying why not."""
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError("no JSON in the reply")
    try:
        boxes = json.loads(match.group(0))["boxes"]
    except (json.JSONDecodeError, KeyError, TypeError):
        raise ValueError("reply is not the requested JSON") from None
    if not isinstance(boxes, list) or not 1 <= len(boxes) <= MAX_BOXES:
        raise ValueError(f"expected 1 to {MAX_BOXES} boxes")
    for box in boxes:
        if not (isinstance(box, list) and len(box) == 4 and all(
                type(v) in (int, float) and math.isfinite(v) for v in box)):
            raise ValueError("each box needs four numbers")
        if not (0 <= box[0] < box[2] <= SCALE and 0 <= box[1] < box[3] <= SCALE):
            raise ValueError("box is outside the 0 to 1000 range or inside out")
    return boxes


def to_pixels(boxes, width, height):
    """Round outward, so rounding never shrinks the ROI."""
    return [(math.floor(a * width / SCALE), math.floor(b * height / SCALE),
             math.ceil(c * width / SCALE), math.ceil(d * height / SCALE))
            for a, b, c, d in boxes]


def spans(boxes, y):
    """Merged horizontal stretches covered by the boxes on one row."""
    merged = []
    for left, right in sorted((b[0], b[2]) for b in boxes if b[1] <= y < b[3]):
        if merged and left <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], right)
        else:
            merged.append([left, right])
    return merged


def area(boxes, height):
    return sum(r - l for y in range(height) for l, r in spans(boxes, y))


def common_area(first, second, height):
    return sum(max(0, min(r1, r2) - max(l1, l2))
               for y in range(height)
               for l1, r1 in spans(first, y)
               for l2, r2 in spans(second, y))


def assess(image, boxes, hand=None, marker=None):
    """Hard checks decide eligibility; the comparison informs the reviewer."""
    width, height = len(image[0]), len(image)
    report = {"eligible": False, "reasons": [], "share": None,
              "coverage": None, "marker_outside": None, "meets_bar": False}
    if not trustray.valid_boxes(boxes, width, height):
        report["reasons"].append("boxes fall outside the image")
        return report
    share = area(boxes, height) / (width * height)
    report["share"] = share
    if not SHARE[0] <= share <= SHARE[1]:
        report["reasons"].append(f"ROI covers {share:.0%} of the image")
    else:
        try:
            trustray.hide(image, boxes, bytes(tamper.PAYLOAD_BYTES))
        except ValueError as error:
            report["reasons"].append(f"no room for the fingerprint: {error}")
    report["eligible"] = not report["reasons"]
    if hand:
        report["coverage"] = common_area(boxes, hand, height) / area(hand, height)
    if marker:
        report["marker_outside"] = common_area(boxes, [marker], height) == 0
    report["meets_bar"] = (report["eligible"]
                           and (report["coverage"] or 0) >= PASS_COVERAGE
                           and report["marker_outside"] is not False)
    return report


def agreement(proposals, height):
    """Lowest overlap (intersection over union) between any two proposals."""
    scores = []
    for i, first in enumerate(proposals):
        for second in proposals[i + 1:]:
            both = common_area(first, second, height)
            scores.append(both / (area(first, height) + area(second, height) - both))
    return min(scores) if scores else None


def load_replies():
    return json.loads(REPLIES.read_text(encoding="utf-8")) if REPLIES.exists() else []


def source_image(name):
    path = HERE / "output" / name / "original.png"
    if not path.exists():
        sys.exit(f"{path} is missing. Run trustray.py for '{name}' first.")
    return path


def run_ask(profile, ask=None):
    ask = ask or vqa.ask
    replies = load_replies()
    finished = {(r["case"], r["model"], r["repeat"]) for r in replies}
    wanted = [(case, model, repeat) for case in CASES for model in vqa.MODELS
              for repeat in range(1, REPEATS + 1)]
    missing = [item for item in wanted if item not in finished]
    print(f"{len(missing)} paid model calls to make")
    REPLIES.parent.mkdir(parents=True, exist_ok=True)
    for case, model, repeat in missing:
        image = source_image(case)
        if model in vqa.NEEDS_SMALLER_FILE and image.stat().st_size > 2_500_000:
            image = vqa.smaller_copy(image)
        try:
            reply = ask(profile, model, vqa.MODELS[model], image, PROMPT)
        except RuntimeError as error:
            sys.exit(f"Stopped at {model} on {case}: {error}")
        replies.append({"case": case, "model": model, "repeat": repeat, **reply})
        REPLIES.write_text(json.dumps(replies, indent=2, ensure_ascii=False),
                           encoding="utf-8")


def preview(image, boxes, hand):
    """Proposal as a solid outline, hand-drawn ROI as a dashed one."""
    shown = tamper.outline(image, boxes)
    thick = max(1, len(image[0]) // 500)
    for left, top, right, bottom in hand or []:
        for y in range(top, bottom):
            for x in range(left, right):
                depth = min(x - left, right - 1 - x, y - top, bottom - 1 - y)
                if depth < thick and ((x + y) // (6 * thick)) % 2 == 0:
                    shown[y][x] = 255
    return shown


def evaluate(reply, image):
    """Parse one saved reply and assess it. Returns (boxes or None, report)."""
    try:
        boxes = to_pixels(parse_reply(reply["answer"]), len(image[0]), len(image))
    except ValueError as error:
        return None, {"eligible": False, "reasons": [str(error)], "share": None,
                      "coverage": None, "marker_outside": None, "meets_bar": False}
    case = reply["case"]
    return boxes, assess(image, boxes, trustray.ROIS.get(case), MARKERS.get(case))


def run_check():
    replies = load_replies()
    if not replies:
        sys.exit("No replies yet. 'ask' makes paid model calls.")
    summary = []
    for case in sorted({r["case"] for r in replies}):
        image = trustray.load_png(source_image(case))
        for model in sorted({r["model"] for r in replies if r["case"] == case}):
            proposals = []
            for reply in (r for r in replies if (r["case"], r["model"]) == (case, model)):
                boxes, report = evaluate(reply, image)
                summary.append({"case": case, "model": model, "repeat": reply["repeat"],
                                "boxes": boxes, **report})
                coverage = "-" if report["coverage"] is None else f"{report['coverage']:.1%}"
                marker = {None: "none", True: "outside", False: "INSIDE"}
                print(f"{case:13}{model:27}#{reply['repeat']} "
                      f"{'eligible' if report['eligible'] else 'rejected':9}"
                      f"coverage {coverage:7} marker {marker[report['marker_outside']]:8}"
                      f"{'meets bar' if report['meets_bar'] else ''}"
                      f"{'; '.join(report['reasons'])}")
                if boxes and trustray.valid_boxes(boxes, len(image[0]), len(image)):
                    proposals.append(boxes)
                    name = f"{model.replace(':', '-')}_{reply['repeat']}.png"
                    folder = REPLIES.parent / case
                    folder.mkdir(parents=True, exist_ok=True)
                    trustray.save_png(folder / name,
                                      preview(image, boxes, trustray.ROIS.get(case)))
            lowest = agreement(proposals, len(image))
            if lowest is not None:
                print(f"{'':13}{model:27}lowest overlap between repeats: {lowest:.0%}")
    (REPLIES.parent / "report.json").write_text(json.dumps(summary, indent=2),
                                                encoding="utf-8")


def approve(case, model, repeat, image=None):
    """Save one eligible proposal. This is the person's decision to make."""
    matches = [r for r in load_replies()
               if (r["case"], r["model"], r["repeat"]) == (case, model, repeat)]
    if not matches:
        sys.exit("No such reply. Run 'check' to see what is available.")
    image = image or trustray.load_png(source_image(case))
    boxes, report = evaluate(matches[0], image)
    if not report["eligible"]:
        sys.exit(f"Cannot approve: {'; '.join(report['reasons'])}")
    if not report["meets_bar"]:
        print(f"Warning: below the pass bar (coverage {report['coverage']}, "
              f"marker outside: {report['marker_outside']}).")
    trustray.ROI_DIR.mkdir(exist_ok=True)
    path = trustray.ROI_DIR / f"{case}.json"
    path.write_text(json.dumps({
        "image": case, "size": [len(image[0]), len(image)],
        "boxes": [list(box) for box in boxes], "approved": True,
        "source": f"{model}, repeat {repeat}",
    }, indent=2), encoding="utf-8")
    print(f"Saved {path}. Delete it to return to the hand-drawn ROI.")


def main():
    args = sys.argv[1:]
    if args[:1] == ["ask"] and len(args) <= 2:
        run_ask(args[1] if len(args) == 2 else vqa.PROFILE)
    elif args == ["check"]:
        run_check()
    elif len(args) == 4 and args[0] == "approve" and args[3].isdigit():
        approve(args[1], args[2], int(args[3]))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
