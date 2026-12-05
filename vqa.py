"""Ask Bedrock vision models the same questions about the original and marked X-ray.

Usage:
    python vqa.py [aws-profile]

Needs the AWS CLI and the images made by trustray.py. Answers are saved after
every call, and a rerun only makes the calls that are still missing.
These are test outputs, not a medical reading.
"""
import base64
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

HERE = Path(__file__).parent
IMAGES = HERE / "output" / "chest_pa"
RESULTS = HERE / "output" / "vqa" / "results.json"
REGION = "us-east-1"
# Used when no profile is given on the command line.
PROFILE = os.environ.get("AWS_PROFILE", "default")
REPEATS = 3
# Models that reject the larger files get a smaller PNG with identical pixels.
NEEDS_SMALLER_FILE = {"qwen.qwen3-vl-235b-a22b"}

sys.path.insert(0, str(HERE))
from trustray import load_png  # noqa: E402

# Temperature 0 keeps repeated answers as steady as possible.
MODELS = {
    "amazon.nova-lite-v1:0": {"maxTokens": 2000, "temperature": 0},
    "amazon.nova-pro-v1:0": {"maxTokens": 2000, "temperature": 0},
    "qwen.qwen3-vl-235b-a22b": {"maxTokens": 2000, "temperature": 0},
}
QUESTIONS = {
    "side": "Which side is marked on this X-ray? "
            "Start your answer with Left or Right, then add one short sentence.",
    "heart": "Is the heart enlarged on this X-ray? "
             "Start your answer with Yes or No, then add one short sentence.",
}


def paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p-a), abs(p-b), abs(p-c)
    return a if pa <= pb and pa <= pc else b if pb <= pc else c

def pack(image):
    """Grayscale PNG using row filters: smaller file, same pixels."""
    w, h = len(image[0]), len(image)
    prev, out = [0]*w, bytearray()
    for row in image:
        options = [
            (1, bytes((v - (row[i-1] if i else 0)) & 255 for i, v in enumerate(row))),
            (2, bytes((v - prev[i]) & 255 for i, v in enumerate(row))),
            (4, bytes((v - paeth(row[i-1] if i else 0, prev[i], prev[i-1] if i else 0)) & 255 for i, v in enumerate(row))),
        ]
        kind, data = min(options, key=lambda o: sum(min(x, 256-x) for x in o[1]))
        out.append(kind); out += data; prev = row
    def chunk(k, body):
        return struct.pack(">I", len(body)) + k + body + struct.pack(">I", zlib.crc32(k + body))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(bytes(out), 9)) + chunk(b"IEND", b""))

def smaller_copy(path):
    """Write a smaller copy of an image and confirm no pixel changed."""
    pixels = load_png(path)
    copy = RESULTS.parent / "lossless" / path.name
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_bytes(pack(pixels))
    if load_png(copy) != pixels:
        raise ValueError(f"smaller copy of {path.name} changed pixels")
    return copy


def decode(raw):
    """The AWS CLI on Windows may write UTF-8 or the system code page."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")


def ask(profile, model, settings, image, question):
    request = {
        "modelId": model,
        "messages": [{"role": "user", "content": [
            {"image": {"format": "png", "source": {
                "bytes": base64.b64encode(image.read_bytes()).decode("ascii")}}},
            {"text": question},
        ]}],
        "inferenceConfig": settings,
    }
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "request.json"
        path.write_text(json.dumps(request), encoding="utf-8")
        done = subprocess.run(
            ["aws", "bedrock-runtime", "converse", "--region", REGION,
             "--profile", profile, "--output", "json",
             "--cli-input-json", f"file://{path}"],
            capture_output=True, timeout=300)
    if done.returncode != 0:
        # Account numbers are removed so errors are safe to share.
        raise RuntimeError(re.sub(r"\d{12}", "<account>", decode(done.stderr).strip()))
    reply = json.loads(decode(done.stdout))
    text = " ".join(block["text"] for block in reply["output"]["message"]["content"]
                    if "text" in block)
    return {"answer": " ".join(text.split()), "stop": reply["stopReason"],
            "input_tokens": reply["usage"]["inputTokens"],
            "output_tokens": reply["usage"]["outputTokens"]}


def verdict(answer):
    """The first word of the answer: left, right, yes or no."""
    match = re.match(r"\W*(left|right|yes|no)\b", answer, re.IGNORECASE)
    return match.group(1).lower() if match else "other"


def main():
    profile = sys.argv[1] if len(sys.argv) > 1 else PROFILE
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else []
    finished = {(r["model"], r["question"], r["image"], r["repeat"]) for r in results}

    for model, settings in MODELS.items():
        for repeat in range(1, REPEATS + 1):
            for name, question in QUESTIONS.items():
                for image in ("original", "marked"):
                    if (model, name, image, repeat) in finished:
                        continue
                    source = IMAGES / f"{image}.png"
                    if model in NEEDS_SMALLER_FILE:
                        source = smaller_copy(source)
                    try:
                        reply = ask(profile, model, settings, source, question)
                    except RuntimeError as error:
                        sys.exit(f"Stopped at {model}: {error}")
                    results.append({"model": model, "question": name,
                                    "image": image, "repeat": repeat, **reply})
                    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False),
                                       encoding="utf-8")
                    print(f"{len(results):>2} {model} | {name} | {image} #{repeat} | "
                          f"{verdict(reply['answer'])}", flush=True)

    print("\nVerdicts per model and question (three repeats each)")
    for model in MODELS:
        for name in QUESTIONS:
            for image in ("original", "marked"):
                words = [verdict(r["answer"]) for r in results
                         if (r["model"], r["question"], r["image"]) == (model, name, image)]
                print(f"{model:30} {name:6} {image:9} {', '.join(words)}")
        mine = [r for r in results if r["model"] == model]
        print(f"{model:30} tokens: {sum(r['input_tokens'] for r in mine)} in, "
              f"{sum(r['output_tokens'] for r in mine)} out\n")


if __name__ == "__main__":
    main()
