"""Offline tests for AI-proposed ROIs, using made-up model replies."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import roi_ai
import tamper
import trustray

HAND = trustray.ROIS["synthetic"]
SIZE = trustray.SIZE


def reply(boxes):
    return json.dumps({"boxes": boxes})


GOOD = reply([[180, 150, 820, 870]])


class ParsingTests(unittest.TestCase):
    def test_accepts_plain_and_wrapped_json(self):
        wrapped = f"Here you go:\n```json\n{GOOD}\n```"
        self.assertEqual(roi_ai.parse_reply(GOOD), roi_ai.parse_reply(wrapped))

    def test_rejects_bad_replies(self):
        bad = ["I cannot help with that.", "{not json}", '{"area": []}',
               reply([]), reply([[0, 0, 10, 10]] * 5), reply([[0, 0, 10]]),
               reply([[0, 0, "10", 10]]), reply([[0, 0, True, 10]]),
               reply([[0, 0, 1001, 10]]), reply([[-1, 0, 10, 10]]),
               reply([[500, 0, 400, 10]]), '{"boxes": [[0, 0, NaN, 10]]}',
               '{"boxes": "all"}', '{"boxes": [[0,0,1,1]]} {"boxes": []}']
        for text in bad:
            with self.assertRaises(ValueError, msg=text):
                roi_ai.parse_reply(text)

    def test_pixels_round_outward(self):
        self.assertEqual(roi_ai.to_pixels([[1, 1, 999, 999]], SIZE, SIZE),
                         [(0, 0, 256, 256)])


class MeasureTests(unittest.TestCase):
    def test_overlapping_boxes_are_counted_once(self):
        boxes = [(0, 0, 10, 10), (5, 0, 15, 10)]
        self.assertEqual(roi_ai.area(boxes, 20), 150)
        self.assertEqual(roi_ai.common_area(boxes, [(10, 0, 30, 5)], 20), 25)

    def test_identical_proposals_agree_fully(self):
        self.assertEqual(roi_ai.agreement([HAND, HAND], SIZE), 1.0)
        self.assertIsNone(roi_ai.agreement([HAND], SIZE))


class AssessTests(unittest.TestCase):
    def setUp(self):
        self.image = trustray.make_xray()

    def test_hand_roi_meets_the_bar(self):
        report = roi_ai.assess(self.image, HAND, HAND, marker=(230, 5, 250, 25))
        self.assertTrue(report["meets_bar"], report)
        self.assertEqual(report["coverage"], 1.0)

    def test_too_small_and_too_large_are_rejected(self):
        for boxes in [[(0, 0, 20, 20)], [(0, 0, SIZE, SIZE)]]:
            self.assertFalse(roi_ai.assess(self.image, boxes)["eligible"])

    def test_no_room_for_fingerprint_is_rejected(self):
        report = roi_ai.assess(self.image, [(0, 0, SIZE, 245)])
        self.assertFalse(report["eligible"])
        self.assertIn("no room", report["reasons"][0])

    def test_marker_inside_or_poor_coverage_misses_the_bar(self):
        inside = roi_ai.assess(self.image, HAND, HAND, marker=(100, 100, 110, 110))
        self.assertTrue(inside["eligible"])
        self.assertFalse(inside["meets_bar"])
        narrow = roi_ai.assess(self.image, [(48, 40, 150, 220)], HAND)
        self.assertFalse(narrow["meets_bar"])


class WorkflowTests(unittest.TestCase):
    """Ask (with a stand-in model), approve, then protect and verify."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.image = trustray.make_xray()
        picture = self.root / "original.png"
        trustray.save_png(picture, self.image)
        for target, name, value in [
                (roi_ai, "REPLIES", self.root / "replies.json"),
                (roi_ai, "CASES", ["synthetic"]),
                (roi_ai, "source_image", lambda case: picture),
                (trustray, "ROI_DIR", self.root / "rois")]:
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.calls = 0

    def fake_ask(self, answer):
        def ask(*_):
            self.calls += 1
            return {"answer": answer}
        return ask

    def quietly(self, function, *args, **kwargs):
        with contextlib.redirect_stdout(io.StringIO()):
            return function(*args, **kwargs)

    def test_asking_again_makes_no_new_calls(self):
        self.quietly(roi_ai.run_ask, "none", self.fake_ask(GOOD))
        first = self.calls
        self.assertEqual(first, len(roi_ai.vqa.MODELS) * roi_ai.REPEATS)
        self.quietly(roi_ai.run_ask, "none", self.fake_ask(GOOD))
        self.assertEqual(self.calls, first)

    def test_nothing_changes_until_a_person_approves(self):
        self.quietly(roi_ai.run_ask, "none", self.fake_ask(GOOD))
        self.quietly(roi_ai.run_check)
        self.assertEqual(trustray.roi_for("synthetic"), (HAND, False))
        model = next(iter(roi_ai.vqa.MODELS))
        self.quietly(roi_ai.approve, "synthetic", model, 1)
        boxes, approved = trustray.roi_for("synthetic")
        self.assertTrue(approved)
        self.assertNotEqual(boxes, HAND)

        protected, key = tamper.protect(self.image, boxes, b"test")
        self.assertEqual(tamper.verify(protected, boxes, key, b"test")[0],
                         tamper.AUTHENTIC)
        self.assertEqual(tamper.verify(protected, HAND, key, b"test")[0],
                         tamper.UNVERIFIABLE)

    def test_rejected_proposal_cannot_be_approved(self):
        self.quietly(roi_ai.run_ask, "none", self.fake_ask("no idea"))
        model = next(iter(roi_ai.vqa.MODELS))
        with self.assertRaises(SystemExit):
            roi_ai.approve("synthetic", model, 1)
        self.assertFalse((self.root / "rois").exists())

    def test_unapproved_or_broken_files(self):
        trustray.ROI_DIR.mkdir()
        path = trustray.ROI_DIR / "synthetic.json"
        data = {"size": [SIZE, SIZE], "boxes": [[0, 0, 10, 10]], "approved": False}
        path.write_text(json.dumps(data), encoding="utf-8")
        self.assertEqual(trustray.roi_for("synthetic"), (HAND, False))
        data.update(approved=True, boxes=[[0, 0, 999, 10]])
        path.write_text(json.dumps(data), encoding="utf-8")
        with self.assertRaises(ValueError):
            trustray.roi_for("synthetic")


if __name__ == "__main__":
    unittest.main()
