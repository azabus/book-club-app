import unittest
from subprocess import CompletedProcess
from unittest.mock import patch

import loadtest


class LoadVerificationTest(unittest.TestCase):
    def test_reports_missing_and_changed_votes(self):
        record = loadtest.Rec()
        record.accepted = {(1, 2): 3, (2, 3): 9, (3, 4): 5}
        responses = [
            CompletedProcess([], 0, stdout="1|2|3\n2|3|4\n"),
            CompletedProcess([], 0, stdout="0\n"),
        ]
        with patch("loadtest.subprocess.run", side_effect=responses):
            rows, report = loadtest.verify(record)
        self.assertEqual(rows, {(1, 2): 3, (2, 3): 4})
        self.assertEqual(report, {"accepted": 3, "lost": 2, "dup_pairs": 0})


if __name__ == "__main__":
    unittest.main()
