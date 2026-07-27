import unittest
from unittest.mock import MagicMock

from google_sheets_sync import job_to_row, sync_job


class GoogleSheetsSyncTests(unittest.TestCase):
    def test_job_to_row_matches_tracker_schema(self):
        row = job_to_row({
            "company": "Example AI",
            "url": "https://jobs.example.ai/role/123",
            "title": "Growth Intern",
            "category": "growth",
            "location": "Toronto",
            "status": "applied",
            "created_at": "2026-07-20 10:00:00",
            "notes": "Referral from Sam",
            "source": "ashby",
            "score": 0.91,
        })
        self.assertEqual(len(row), 15)
        self.assertEqual(row[0], "Example AI")
        self.assertEqual(row[5], "https://jobs.example.ai/role/123")
        self.assertEqual(row[6], "Internship")
        self.assertEqual(row[8], "Applied")
        self.assertEqual(row[9], "2026-07-20")
        self.assertTrue(row[10])

    def test_sync_updates_existing_url(self):
        service = MagicMock()
        values = service.spreadsheets.return_value.values.return_value
        values.get.return_value.execute.return_value = {
            "values": [["Example", "", "", "", "Role", "https://example.com/job"]]
        }
        values.update.return_value.execute.return_value = {}
        result = sync_job(
            {"url": "https://example.com/job", "status": "saved", "title": "Role"},
            service=service,
        )
        self.assertEqual(result["range"], "'Companies & Roles'!A4:O4")
        values.update.assert_called_once()


if __name__ == "__main__":
    unittest.main()
