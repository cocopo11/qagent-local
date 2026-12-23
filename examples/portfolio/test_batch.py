import unittest

from batch import count


class BatchTests(unittest.TestCase):
    def test_duplicates(self):
        self.assertEqual(count(["a", None, "a", "b"]), 2)

    def test_fresh_batch(self):
        self.assertEqual(count(["a", "b"]), 2)
        self.assertEqual(count(["a"]), 1)

    def test_empty(self):
        self.assertEqual(count([]), 0)

    def test_empty_string_is_not_none(self):
        self.assertEqual(count([None, "", ""]), 1)
