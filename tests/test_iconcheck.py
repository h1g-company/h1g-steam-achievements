import unittest
from unittest.mock import patch
import iconcheck

APP = 3384600
PATH = str(APP) + "/" + "a" * 40 + ".jpg"
OLD = iconcheck.BASES[3] + PATH
NEW = iconcheck.BASES[0] + PATH


class IconChecks(unittest.TestCase):
    @patch("iconcheck.probe")
    def test_fallback_only_if_original_fails(self, probe):
        probe.side_effect = ["http_404", "ok"]
        rows = [{"name": "A", "icon": OLD, "icongray": OLD}]
        report = iconcheck.validate(APP, rows)
        self.assertEqual(rows[0]["icon"], NEW)
        self.assertEqual(rows[0]["icongray"], NEW)
        self.assertEqual(report["checked_urls"], 1)
        self.assertEqual(report["rewritten_fields"], 2)
        self.assertEqual(report["unresolved_fields"], 0)
        self.assertEqual(probe.call_count, 2)

    @patch("iconcheck.probe", return_value="ok")
    def test_good_legacy_preserved(self, probe):
        self.assertEqual(iconcheck.resolve(APP, OLD), (OLD, None))
        probe.assert_called_once_with(OLD)

    @patch("iconcheck.probe", return_value="http_404")
    def test_missing_preserved_and_reported(self, probe):
        result, problem = iconcheck.resolve(APP, OLD)
        self.assertEqual(result, OLD)
        self.assertEqual(problem["reason"], "not_found_or_not_image")

    @patch("iconcheck.probe", return_value="http_429")
    def test_rate_limit_not_missing(self, probe):
        result, problem = iconcheck.resolve(APP, OLD)
        self.assertEqual(result, OLD)
        self.assertEqual(problem["reason"], "unverified")
        probe.assert_called_once_with(OLD)

    def test_hash_comparison_ignores_cdn(self):
        report = iconcheck.compare_schema(APP,
            [{"name": "A", "icon": OLD, "icongray": OLD}],
            [{"name": "A", "icon": NEW, "icongray": NEW}])
        self.assertEqual(report["same_hash"], 2)
        self.assertEqual(report["changed_hash"], 0)

    def test_untrusted_url_is_not_requested(self):
        self.assertEqual(iconcheck.candidates(APP, "https://example.com/" + PATH), [])
        self.assertEqual(iconcheck.candidates(APP + 1, OLD), [])

    def test_header_excludes_html(self):
        self.assertTrue(iconcheck._image_header(b"\xff\xd8\xff"))
        self.assertFalse(iconcheck._image_header(b"<html>error</html>"))


if __name__ == "__main__":
    unittest.main()
