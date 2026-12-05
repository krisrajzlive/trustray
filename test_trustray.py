"""Tests on the synthetic image. Run: python -m unittest -v"""
import random
import unittest

import tamper
import trustray

SECRET = b"test-only secret"
ROI = trustray.ROIS["synthetic"]


class HidingTests(unittest.TestCase):
    def test_round_trip_keeps_roi_and_restores_original(self):
        original = trustray.make_xray()
        for message in ["", "a", "héllo ✓ 扫描", "x" * 300]:
            marked, key = trustray.hide(original, ROI, message)
            found, restored = trustray.reveal(marked, ROI, key)
            self.assertEqual(found, message)
            self.assertEqual(restored, original)
            self.assertTrue(trustray.roi_unchanged(original, marked, ROI))

    def test_too_long_message_is_rejected(self):
        with self.assertRaises(ValueError):
            trustray.hide(trustray.make_xray(), ROI, "x" * 5000)


class TamperTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original = trustray.make_xray()
        cls.protected, cls.key = tamper.protect(cls.original, ROI, SECRET)

    def check(self, image, secret=SECRET, key=None):
        return tamper.verify(image, ROI, key or self.key, secret)

    def edited(self, x, y, step=1):
        image = [row[:] for row in self.protected]
        image[y][x] = (image[y][x] + step) % 256
        return image

    def test_untouched_image_is_authentic_and_recoverable(self):
        verdict, altered, restored = self.check(self.protected)
        self.assertEqual(verdict, tamper.AUTHENTIC)
        self.assertEqual(altered, [])
        self.assertEqual(restored, self.original)

    def test_one_roi_pixel_is_located(self):
        for x, y in [(48, 40), (128, 130), (207, 219)]:
            verdict, altered, _ = self.check(self.edited(x, y))
            self.assertEqual(verdict, tamper.ROI_ALTERED)
            self.assertEqual(len(altered), 1)
            left, top, right, bottom = altered[0]
            self.assertTrue(left <= x < right and top <= y < bottom)

    def test_painted_spot_is_found(self):
        verdict, altered, _ = self.check(tamper.add_spot(self.protected, 90, 125, 10))
        self.assertEqual(verdict, tamper.ROI_ALTERED)
        self.assertGreaterEqual(len(altered), 1)

    def test_any_changed_pixel_is_never_authentic(self):
        rng = random.Random(1)
        outside = list(trustray.roni_pixels(self.protected, ROI))
        positions = rng.sample(outside, 150) + [outside[0], outside[-1]]
        positions += [(rng.randrange(256), rng.randrange(256)) for _ in range(50)]
        for x, y in positions:
            for step in (1, -1):
                verdict = self.check(self.edited(x, y, step))[0]
                self.assertNotEqual(verdict, tamper.AUTHENTIC, (x, y, step))

    def test_wrong_secret_cannot_verify(self):
        self.assertEqual(self.check(self.protected, secret=b"other")[0],
                         tamper.UNVERIFIABLE)

    def test_wrong_key_cannot_verify(self):
        peak, empty = self.key
        self.assertEqual(self.check(self.protected, key=(peak + 1, empty))[0],
                         tamper.UNVERIFIABLE)

    def test_cropped_and_unprotected_images_cannot_verify(self):
        cropped = [row[:200] for row in self.protected[:200]]
        self.assertEqual(self.check(cropped)[0], tamper.UNVERIFIABLE)
        self.assertEqual(self.check(self.original)[0], tamper.UNVERIFIABLE)


if __name__ == "__main__":
    unittest.main()
