"""1.4.0: the adapter does not know which categories exist, so only the bridge counts new ones."""
import unittest

from citavi_bridge_mcp import write_proposals as proposals


class CategoryLimits(unittest.TestCase):
    def test_paths_with_shared_or_existing_parents_reach_the_bridge(self):
        paths = [["Teil", "Abschnitt", "Paragraf", f"Kapitel {n}"] for n in range(60)]
        self.assertEqual(proposals.build_create_categories_proposal(paths).count("<path>"), 60)

    def test_limits_are_published_per_operation(self):
        limits = proposals.WRITE_PROPOSAL_SCHEMAS["limits"]
        self.assertEqual(limits["create-categories"]["new_categories_per_plan"], 100)
        for operation in ("assign-categories-batch", "assign-groups", "assign-keywords"):
            self.assertEqual(limits[operation]["references_per_plan"], 100)
        self.assertEqual(limits["assign-categories-batch"]["categories_per_reference"], 50)


if __name__ == "__main__":
    unittest.main()
