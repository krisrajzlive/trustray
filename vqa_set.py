"""VQA on several X-rays with expected answers: original against marked.

Usage:
    python vqa_set.py [aws-profile] [model-id]

Run trustray.py for each image first. Answers are saved after every call, and a
rerun only makes the calls that are still missing. Expected answers come from
the uploaders' descriptions or from what is plainly visible; they are not a
radiologist's reading.
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import vqa  # noqa: E402

RESULTS = HERE / "output" / "vqa" / "results_set.json"
YES_NO = " Start your answer with Yes or No, then add one short sentence."
SIDE = " Start your answer with Left or Right, then add one short sentence."

# image -> question name -> (question, expected first word)
CASES = {
    "chf": {
        "heart": ("Is the heart enlarged on this X-ray?" + YES_NO, "yes"),
        "wire": ("Is a wire or monitoring lead visible on this X-ray?" + YES_NO, "yes"),
    },
    "sarcoid": {
        "nodules": ("Are small nodules visible in the lungs on this X-ray?" + YES_NO, "yes"),
        "devices": ("Are any wires or medical devices visible on this X-ray?" + YES_NO, "no"),
    },
    "pneumothorax": {
        "present": ("Is there a pneumothorax on this X-ray?" + YES_NO, "yes"),
        "side": ("Which side is the pneumothorax on?" + SIDE, "right"),
    },
    "effusion": {
        "present": ("Is there a pleural effusion on this X-ray?" + YES_NO, "yes"),
        "marker": ("Which side is marked on this X-ray?" + SIDE, "left"),
    },
}
VERSIONS = ("original", "marked")


def load():
    return json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.exists() else []


def run(profile, model):
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    results = load()
    key = ("model", "case", "question", "image", "repeat")
    finished = {tuple(r[k] for k in key) for r in results}
    made = 0
    for repeat in range(1, vqa.REPEATS + 1):
        for case, questions in CASES.items():
            for name, (question, _) in questions.items():
                for version in VERSIONS:
                    if (model, case, name, version, repeat) in finished:
                        continue
                    image = HERE / "output" / case / f"{version}.png"
                    try:
                        reply = vqa.ask(profile, model, vqa.MODELS[model], image, question)
                    except RuntimeError as error:
                        sys.exit(f"Stopped at {model} after {made} calls: {error}")
                    results.append({"model": model, "case": case, "question": name,
                                    "image": version, "repeat": repeat, **reply})
                    RESULTS.write_text(json.dumps(results, indent=2, ensure_ascii=False),
                                       encoding="utf-8")
                    made += 1
    print(f"{model}: {made} calls made")


def report():
    results = load()
    for model in vqa.MODELS:
        mine = [r for r in results if r["model"] == model]
        if not mine:
            continue
        print(f"\n{model}")
        correct = {v: 0 for v in VERSIONS}
        total = {v: 0 for v in VERSIONS}
        for case, questions in CASES.items():
            for name, (_, expected) in questions.items():
                cells = []
                for version in VERSIONS:
                    answers = [r["answer"] for r in mine
                               if (r["case"], r["question"], r["image"]) == (case, name, version)]
                    words = [vqa.verdict(a) for a in answers]
                    correct[version] += words.count(expected)
                    total[version] += len(words)
                    cells.append((words, set(answers)))
                (a_words, a_text), (b_words, b_text) = cells
                same = "same text" if a_text == b_text else "text differs"
                print(f"  {case:13}{name:9}expect {expected:6}original {','.join(a_words):17}"
                      f"marked {','.join(b_words):17}{same}")
        for version in VERSIONS:
            print(f"  matches expected, {version}: {correct[version]} of {total[version]}")
        print(f"  tokens: {sum(r['input_tokens'] for r in mine)} in, "
              f"{sum(r['output_tokens'] for r in mine)} out")


if __name__ == "__main__":
    if len(sys.argv) > 2:
        run(sys.argv[1], sys.argv[2])
    else:
        for model_id in vqa.MODELS:
            run(sys.argv[1] if len(sys.argv) > 1 else vqa.PROFILE, model_id)
    report()
