"""1.4.0: Citavi writes the cloud binding of a Word file as "CloudProjectKey=...; ProjectName=..."."""
import unittest

from citavi_bridge_mcp.safety import BridgeError
from test_v100_review import ChapterDiffCase


class CloudWordBinding(ChapterDiffCase):
    def body(self):
        return self.heading("Alpha") + "<w:p>" + self.field(self.A) + "</w:p>"

    def test_citavi_cloud_binding_is_accepted(self):
        value = f"CloudProjectKey={self.project_id}; ProjectName=Synthetic"
        self.assertEqual(self.diff(self.body(), project_id=value)["summary"]["chapter_assignments"], 1)

    def test_two_keys_are_refused(self):
        value = f"CloudProjectKey={self.project_id}; CloudProjectKey={'z' * len(self.project_id)}; ProjectName=Synthetic"
        with self.assertRaises(BridgeError) as caught:
            self.diff(self.body(), project_id=value)
        self.assertEqual(caught.exception.code, "word-project-binding-mismatch")

    def test_the_chapter_planner_refuses_two_bindings_and_another_case(self):
        from citavi_bridge_mcp.vendor.plan_word_chapters import binding_issue

        own, good = "abc123", "CloudProjectKey=abc123; ProjectName=S"
        self.assertEqual(binding_issue([good], own), "")
        for values in ([good, "CloudProjectKey=zzz999; ProjectName=S"], ["CloudProjectKey=ABC123; ProjectName=S"],
                       ["CloudProjectKey=abc123; CloudProjectKey=zzz999"], []):
            with self.subTest(values=values):
                self.assertNotEqual(binding_issue(values, own), "")

    def test_other_or_missing_key_is_refused_with_both_values(self):
        other = "z" * len(self.project_id)
        for value, found in ((f"CloudProjectKey={other}; ProjectName=Synthetic", other),
                             ("", ""),
                             (f"ProjectName={self.project_id}", f"ProjectName={self.project_id}"),
                             (f"CloudProjectKey={self.project_id}x; ProjectName=Synthetic", self.project_id + "x")):
            with self.subTest(value=value), self.assertRaises(BridgeError) as caught:
                self.diff(self.body(), project_id=value)
            self.assertEqual(caught.exception.code, "word-project-binding-mismatch")
            self.assertEqual(caught.exception.details["found_project"], found)
            self.assertEqual(caught.exception.details["expected_project"], self.project_id)


if __name__ == "__main__":
    unittest.main()
