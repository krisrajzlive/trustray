"""Noise control: change as many RONI pixels as hiding did, but at random.

No message is hidden. If a model's wording moves with this image too, the
change seen on the marked image cannot be credited to the hidden data itself.

Usage:
    python noise_control.py [aws-profile]

Run trustray.py and vqa.py first.
"""
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import trustray  # noqa: E402
import vqa  # noqa: E402

MODEL = "amazon.nova-lite-v1:0"
SEED = 7


def changed_pixels(a, b):
    return sum(p != q for r, s in zip(a, b) for p, q in zip(r, s))


def make_noise_image():
    roi = trustray.ROIS["chest_pa"]
    original = trustray.load_png(vqa.IMAGES / "original.png")
    marked = trustray.load_png(vqa.IMAGES / "marked.png")
    count = changed_pixels(original, marked)

    rng = random.Random(SEED)
    noisy = [row[:] for row in original]
    for x, y in rng.sample(list(trustray.roni_pixels(original, roi)), count):
        value = original[y][x]
        step = 1 if value == 0 else -1 if value == 255 else rng.choice((-1, 1))
        noisy[y][x] = value + step

    path = vqa.IMAGES / "noise.png"
    trustray.save_png(path, noisy)
    saved = trustray.load_png(path)
    assert trustray.roi_unchanged(original, saved, roi), "ROI changed"
    assert changed_pixels(original, saved) == count, "wrong number of changes"
    assert max(abs(p - q) for r, s in zip(original, saved) for p, q in zip(r, s)) == 1
    print(f"noise.png: {count} RONI pixels changed by one step, ROI unchanged")
    return path


def main():
    profile = sys.argv[1] if len(sys.argv) > 1 else vqa.PROFILE
    image = make_noise_image()
    results = json.loads(vqa.RESULTS.read_text(encoding="utf-8"))
    finished = {(r["model"], r["question"], r["image"], r["repeat"]) for r in results}

    for repeat in range(1, vqa.REPEATS + 1):
        for name, question in vqa.QUESTIONS.items():
            if (MODEL, name, "noise", repeat) in finished:
                continue
            try:
                reply = vqa.ask(profile, MODEL, vqa.MODELS[MODEL], image, question)
            except RuntimeError as error:
                sys.exit(f"Stopped: {error}")
            results.append({"model": MODEL, "question": name,
                            "image": "noise", "repeat": repeat, **reply})
            vqa.RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False),
                                   encoding="utf-8")

    for name in vqa.QUESTIONS:
        for kind in ("original", "marked", "noise"):
            answers = [r["answer"] for r in results
                       if (r["model"], r["question"], r["image"]) == (MODEL, name, kind)]
            for answer in sorted(set(answers)):
                print(f"{name:6} {kind:9} x{answers.count(answer)}  {answer}")


if __name__ == "__main__":
    main()
