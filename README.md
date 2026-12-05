# TrustRay

**Can you trust what the AI sees?**

TrustRay hides a short message in the part of an X-ray that is not being
examined, proves the examined part is untouched, and then checks whether AI
models still give the same answers.

> TrustRay is a research and learning project. It is not a medical device, and
> nothing here is a diagnosis or evidence of clinical safety.

## In everyday words

An X-ray picture is made of millions of dots, each with a shade of gray.
TrustRay makes very slight shade changes, away from the lungs and heart, to
carry a hidden note. The note can be read back, and the picture can then be
returned to exactly how it was.

An AI that looks at X-rays might still notice those changes. So we ask it
questions about both pictures and compare.

## Key terms

| Term | Meaning |
|---|---|
| **ROI** (Region of Interest) | The part used for examination. TrustRay never changes it |
| **RONI** (Region of Non-Interest) | Everything outside the ROI. The message hides here |
| **Steganography** | Hiding information inside something ordinary, such as an image |
| **Reversible data hiding** | Hiding that can be undone, recovering every original pixel |
| **VQA** (Visual Question Answering) | Asking an AI model a question about a picture |

## How it works

```
X-ray ──► mark ROI ──► hide message in RONI ──► marked X-ray
                                                    │
                          message  ◄── extract ─────┤
                          original ◄── restore ─────┘

original X-ray + question ──► AI model ──► answer
marked X-ray   + question ──► AI model ──► answer      compare
```

The hiding method is **histogram shifting**:

1. Find the most common shade in the RONI (the *peak*) and an unused brighter
   shade (the *empty* level).
2. Raise the shades in between by one step, which frees the level next to the
   peak.
3. Each peak pixel then carries one bit: unchanged for 0, raised one step for 1.
4. To undo it, read the bits and shift everything back.

The pair (peak, empty) is the key. Reading the message needs the key and the
same ROI boxes. A plain message is **hidden, not encrypted or signed**; see
tamper detection below for a keyed fingerprint.

## Run it

Requires Python (tested with 3.12). No extra packages.

A practice image drawn by the script, with nothing to download:

```powershell
python trustray.py
```

For the real X-ray, download
[Chest Xray PA 3-8-2010.png](https://commons.wikimedia.org/wiki/File:Chest_Xray_PA_3-8-2010.png)
(Wikimedia Commons, author Stillwaterising, CC0 1.0) and save it as
`data/chest_pa.png`. Its SHA-1 is `f2625192628768f1ba7d808c627922c3c8f2eb33`.

```powershell
python trustray.py "TrustRay: scan 001 is authentic" data/chest_pa.png
```

Images are written to `output/`. The text above is only the payload used in
these experiments; hiding it proves nothing about authenticity.

### Detect tampering

TrustRay can hide a keyed fingerprint of the original in the RONI, then say
whether the image has been changed.

```powershell
python tamper.py protect data/chest_pa.png
```

```powershell
python tamper.py verify output/chest_pa/protected.png
```

```powershell
python tamper.py try-it data/chest_pa.png
```

| Verdict | Meaning |
|---|---|
| `AUTHENTIC` | Every pixel is as protected; the original is recovered |
| `ROI ALTERED` | The ROI changed; `tamper_map.png` outlines the affected tiles |
| `ALTERED OUTSIDE THE ROI` | The fingerprint is valid and the ROI matches, but something else changed |
| `CANNOT VERIFY` | No readable, valid fingerprint: wrong secret or key, unprotected or resized image, or damage to the hidden data |

How it works:

- The payload (195 bytes) holds a SHA-256 digest of the whole original, a short
  keyed digest for each of 64 ROI tiles, and an HMAC-SHA256 tag over them.
- On checking, the original is recovered and protected again; the result must
  match the received image pixel for pixel.
- The secret is read from `TRUSTRAY_SECRET`, or from `trustray.secret`, which is
  created on first use and ignored by git.
- `protected.key.json`, saved beside the image, holds the (peak, empty) key, the
  ROI name and the ROI boxes. It is needed for checking. The fingerprint is tied
  to the boxes, so editing them only makes checking fail.

`try-it` was run on all five real X-rays. In each, the untouched image was
`AUTHENTIC`, a painted spot in the ROI was `ROI ALTERED`, a wrong secret was
`CANNOT VERIFY`, and a single changed RONI pixel was never accepted (four
reported `ALTERED OUTSIDE THE ROI`; on `effusion` the pixel damaged the hidden
data, giving `CANNOT VERIFY`).

Limits of the fingerprint:

- It is a **shared-secret** fingerprint, not a public-key signature. Anyone with
  the secret can create one.
- It does not bind the image to a patient, scan or date.
- Location is approximate: one tile of an 8 × 8 grid.
- Any resave that changes pixels, including resizing, makes it fail.

Run the tests (synthetic image, standard library only):

```powershell
python -m unittest -v
```

### Ask the AI models

Requires the AWS CLI (tested with 2.37) and access to the models on Amazon
Bedrock in `us-east-1`. **Model calls cost money.**

```powershell
python vqa.py your-aws-profile
```

```powershell
python noise_control.py your-aws-profile
```

Answers are saved to `output/vqa/results.json`. A rerun only makes calls that
are missing from that file; move it aside to repeat the experiment.

### Let AI propose the ROI

The ROI boxes used above are drawn by hand. `roi_ai.py` lets a vision model
propose them instead. Code checks each proposal, and nothing is used until a
person approves it. See [the results](#results-ai-proposed-roi): no proposal has
met the pass bar so far.

Run `trustray.py` on each of the five X-rays first. Then ask the models
(45 paid calls: five X-rays, three models, three repeats):

```powershell
python roi_ai.py ask your-aws-profile
```

Check the proposals and draw previews in `output/roi/`, with no model calls. The
proposal is a solid outline and the hand-drawn ROI is dashed:

```powershell
python roi_ai.py check
```

Approve one proposal, here Nova Pro's first answer for `chest_pa`:

```powershell
python roi_ai.py approve chest_pa amazon.nova-pro-v1:0 1
```

| Check | Rule | If it fails |
|---|---|---|
| Reply format | JSON with 1 to 4 boxes inside the image | Rejected |
| Size | ROI covers 30% to 97% of the image | Rejected |
| Room | The 195-byte tamper fingerprint fits in the RONI | Rejected |
| Coverage | At least 95% of the hand-drawn ROI is inside | Can be approved, with a warning |
| Side marker | Stays outside the ROI (`chest_pa` and `effusion`) | Can be approved, with a warning |

`check` also reports the lowest overlap between a model's three repeats.

An approved ROI is saved as `rois/NAME.json`. `trustray.py` and `tamper.py` then
use it and write to `output/NAME/approved/`, keeping the hand-drawn results.
Delete the file to go back to the hand-drawn boxes.

The hand-drawn boxes are a rough reference, not a radiologist's outline, so
passing these checks does not show that a proposed ROI is medically correct.

## Results: hiding

| Measure | Practice image | Real X-ray |
|---|---|---|
| Size in pixels | 256 × 256 | 2,412 × 1,956 |
| Message extracted exactly | Yes | Yes |
| ROI unchanged | Yes | Yes |
| Original pixel values fully restored | Yes | Yes |
| Pixels changed (31-byte message) | 10,725 (16.4%) | 757,250 (16.1%) |
| Largest change to any pixel | 1 shade of 256 | 1 shade of 256 |
| Capacity | 638 bytes | 2,813 bytes |

On the real X-ray, those 757,250 pixels are about **91% of the RONI**. A tiny
message touches a lot of pixels, mostly to make room.

The ROI on the real X-ray is two hand-drawn boxes. One box could not cover the
tops of the lungs while leaving the side marker ("L") in the RONI.

### Four more X-rays with stated findings

The same three checks (message extracted, ROI unchanged, original restored)
passed on all four, with the same 31-byte message.

| Name | Stated finding | Size | RONI pixels changed | Capacity |
|---|---|---|---|---|
| `chf` | Enlarged heart (heart failure) | 963 × 866 | 84,784 (84%) | 813 bytes |
| `sarcoid` | Lung nodules (sarcoidosis) | 1,105 × 1,017 | 112,334 (90%) | 331 bytes |
| `pneumothorax` | Pneumothorax, right side | 952 × 956 | 38,552 (40%) | 235 bytes |
| `effusion` | Pleural effusion | 1,052 × 1,050 | 186,166 (98%) | 469 bytes |

Findings are the uploaders' descriptions, not an independent reading. The `chf`
scan is blue-tinted, so it is converted to grayscale first; "original" for that
image means the converted version. AI answers for these four are reported
below.

To run one, save it as `data/NAME/NAME.png` using the names above:

```powershell
python trustray.py "TrustRay: scan 001 is authentic" data/chf/chf.png
```

| Name | Source on Wikimedia Commons | Author | License |
|---|---|---|---|
| `chf` | [Congestive heart failure x-ray](https://commons.wikimedia.org/wiki/File:Congestive_heart_failure_x-ray.png) | CDC / Dr. Thomas Hooten | Public domain |
| `sarcoid` | [Chest X-ray of sarcoidosis nodules](https://commons.wikimedia.org/wiki/File:Chest_X-ray_of_sarcoidosis_nodules.png) | Mikael Häggström | CC0 1.0 |
| `pneumothorax` | [09-01-Pneumothorax](https://commons.wikimedia.org/wiki/File:09-01-Pneumothorax.png) | Hellerhoff | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |
| `effusion` | [14-02-Erguss im Stehen](https://commons.wikimedia.org/wiki/File:14-02-Erguss_im_Stehen.png) | Hellerhoff | [CC BY-SA 3.0](https://creativecommons.org/licenses/by-sa/3.0/) |

The images TrustRay produces from the two CC BY-SA scans are modified versions.
If you share them, credit the author, note the change, and use the same license.

## Results: AI answers

One real X-ray, two questions, three repeats for each image, temperature 0.
Run on 5 December 2026.

- *Which side is marked on this X-ray?* (depends on the marker in the RONI)
- *Is the heart enlarged on this X-ray?* (depends mainly on the ROI)

| Model | Side: original → marked | Heart: original → marked | Wording |
|---|---|---|---|
| Amazon Nova Lite | Left → Left | No → No | Heart sentence differed in all 3 repeats |
| Amazon Nova Pro | Left → Left | No → No | Identical |
| Qwen3-VL 235B | Left → Left | No → No | Heart identical; side phrasing varied between repeats of the same image |

All **36 of 36** answers gave the same verdicts.

Qwen3-VL rejected the 3.1 MB image files as too large, so it received
losslessly recompressed copies (about 2.2 MB) with identical pixels.

### Noise control

Was Nova Lite's change in wording caused by the hidden message? We changed the
same number of RONI pixels by one step up or down at random, with no message,
and asked again (6 calls).

| Heart question | Nova Lite answers |
|---|---|
| Original | "No, the heart size appears normal" (3) |
| Marked | "No, the heart appears to be of normal size." (3) |
| Random noise | "No, the heart appears to be normal size" (2), same as marked (1) |

Noise alone also moved the wording, so the change **cannot be credited to the
hidden message**. Verdicts stayed the same.

### Not in the comparison

Claude models on Bedrock were refused by the lab account used (missing AWS
Marketplace permissions) after at most one answer each, so they have no
original-versus-marked result.

## Results: four X-rays with expected answers

Four X-rays × two questions × three models × three repeats, original and marked:
144 calls, run with `vqa_set.py`.

**Original against marked:** the verdict (first word) was the same in all 72
pairs, across all 24 model and question combinations.

**Against the expected answers** (identical for original and marked):

| Model | Verdicts matching expected |
|---|---|
| Amazon Nova Pro | 21 of 24 |
| Qwen3-VL 235B | 15 of 24 |
| Amazon Nova Lite | 12 of 24 |

| X-ray | Question (expected) | Nova Lite | Nova Pro | Qwen3-VL |
|---|---|---|---|---|
| Heart failure | Heart enlarged? (Yes) | No | Yes | Yes |
| Heart failure | Wire or lead visible? (Yes) | Yes | Yes | Yes |
| Sarcoidosis | Small nodules? (Yes) | No | Yes | No |
| Sarcoidosis | Wires or devices? (No) | No | No | No |
| Pneumothorax | Pneumothorax present? (Yes) | No | Yes | No |
| Pneumothorax | Which side? (Right) | Right | Right | Left |
| Effusion | Pleural effusion? (Yes) | No | No | Yes |
| Effusion | Which side is marked? (Left) | Left | Left | Left |

**First-word scoring flatters the models.** On the pneumothorax image:

- Nova Lite said there was no pneumothorax, yet described the right lung as
  collapsed when asked for the side.
- Qwen3-VL said there was no pneumothorax, yet described the left lung as
  collapsed.
- Nova Pro answered "Yes", adding that it was on the left side, then answered
  "Right" to the side question.

A forced "Left or Right" question gets an answer even from a model that has just
said there is nothing there.

**Wording:** it differed between original and marked in 10 of 24 combinations.
In 6 of those, the two versions still shared at least one identical sentence.
Repeats of the same image also varied in 7 combinations. No noise control was
run on these four, so no wording difference is attributed to the hidden message.

Expected answers come from the uploaders' descriptions (findings) and from what
is plainly visible (wires, devices, marker). Six Qwen3-VL answers lost a
punctuation character to a text-encoding bug that has since been fixed; verdicts
were unaffected.

## Results: AI-proposed ROI

Five real X-rays × three models × three repeats: 45 calls on 5 December 2026,
one prompt, temperature 0 (96,735 input and 2,030 output tokens).

**None of the 45 proposals met the pass bar.**

| Model | Replies | Rejected: almost the whole image | Eligible | Met the pass bar |
|---|---|---|---|---|
| Amazon Nova Lite | 15 | 15 | 0 | 0 |
| Amazon Nova Pro | 15 | 14 | 1 | 0 |
| Qwen3-VL 235B | 15 | 6 | 9 | 0 |

An answer covering the whole image contains all of the hand-drawn ROI, but it
leaves nowhere to hide data. The size and room checks rejected these 35.

The 10 eligible proposals:

| X-ray | Model | Hand-drawn ROI covered | Side marker | Lowest overlap between repeats |
|---|---|---|---|---|
| `chest_pa` | Qwen3-VL (3 of 3) | 89.6% to 91.7% | Inside | 97% |
| `effusion` | Qwen3-VL (3 of 3) | 78.2% to 89.3% | Outside | 83% |
| `pneumothorax` | Qwen3-VL (3 of 3) | 88.8% to 89.1% | No marker | 99% |
| `pneumothorax` | Nova Pro (1 of 3) | 81.1% | No marker | 77% |

No model gave an eligible proposal for `chf` or `sarcoid`.

Five preview pictures were also looked at, not by a radiologist:

- Qwen3-VL on `chest_pa` (first repeat) appears to contain both lungs, but also
  takes in the side marker.
- Nova Pro on `pneumothorax` leaves out a strip down the middle of the chest,
  including part of the heart.
- Qwen3-VL on `pneumothorax` (first repeat) and `effusion` (first two repeats)
  also leaves parts of the middle of the chest outside its boxes.

The hand-drawn boxes are generous, so low coverage alone does not prove that lung
is missing. The pass bar was set before the calls and has not been changed. Only
one prompt was tried. No proposal was approved, and the hand-drawn boxes remain
in use.

## Conclusion so far

On five real X-rays, hiding a 31-byte message outside the marked region left
that region untouched and could be fully undone. Across those images, three AI
models gave the same verdicts for the original and marked versions. The models'
disagreements with the expected answers appeared in both versions. Asked to
choose the ROI themselves, none of the three models met the pass bar.

## Limits

- AI results cover five real X-rays and two questions each. This does not
  generalize.
- ROIs were drawn by eye and have not been reviewed by a radiologist.
- No answer was scored against a radiologist's reading.
- One random noise pattern. Noise moves shades up and down; hiding only moves
  them up. Noise calls were also made later than the other calls.
- Hosted models may resize images internally, which can weaken one-step changes
  before the model sees them.
- Resizing or lossy compression (such as JPEG) is expected to destroy the
  message. This has not been tested.
- The restored image matches in pixel values. The file is written as plain
  grayscale and does not keep the download's color-profile details.
- 8-bit PNG only. DICOM is not supported yet.

## Next steps

- Many more X-rays, with answers confirmed by a radiologist
- Noise controls for every image
- Larger messages and several noise patterns
- Public-key signatures, so checking does not require the signing secret
- DICOM support
- A dedicated lung segmentation model, since vision-model boxes did not meet the
  pass bar

## Files

| File | Purpose |
|---|---|
| `trustray.py` | Hide, extract, restore and check |
| `tamper.py` | Protect an image and detect later changes |
| `test_trustray.py` | Tests for hiding and tamper detection |
| `roi_ai.py` | Ask models to propose the ROI, check proposals, approve one |
| `test_roi_ai.py` | Tests for AI-proposed ROIs, using made-up replies |
| `vqa.py` | Ask Bedrock vision models about both images |
| `vqa_set.py` | The four-X-ray comparison with expected answers |
| `noise_control.py` | Compare against random one-step changes |

## Privacy

Use only public or properly de-identified images. Never put patient data or
cloud credentials in this folder.
