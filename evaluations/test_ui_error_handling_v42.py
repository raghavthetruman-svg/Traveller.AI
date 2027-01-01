import unittest
from ui.error_handling import workflow_error_message, user_facing_error_message, technical_error_summary

class TravellerUIErrorHandlingV42Tests(unittest.TestCase):
    def test_timeout_does_not_expose_raw_exception(self):
        msg=workflow_error_message({"status":"failed","stage":"research","error_category":"timeout","error":"MCPTimeoutError: private detail"})
        self.assertIn("taking longer than expected",msg); self.assertNotIn("private detail",msg)
    def test_connection_has_actionable_guidance(self):
        self.assertIn("check your connection",user_facing_error_message(category="connection"))
    def test_research_failure_does_not_claim_completion(self):
        msg=user_facing_error_message(stage="research"); self.assertIn("No incomplete itinerary",msg)
    def test_access_uncertainty_is_not_promoted(self):
        self.assertIn("unverified access will not be assumed",user_facing_error_message(stage="visitor_access_enrichment"))
    def test_rag_failure_is_non_blocking(self):
        msg=user_facing_error_message(stage="travel_knowledge"); self.assertIn("can continue",msg)
    def test_destination_integrity_is_safety_oriented(self):
        self.assertIn("stopped for your protection",user_facing_error_message(stage="destination_integrity"))
    def test_unknown_stage_has_generic_message(self):
        self.assertIn("could not complete this step",user_facing_error_message(stage="unknown"))
    def test_clarification_has_non_error_message(self):
        self.assertIn("more information is needed",workflow_error_message({"status":"needs_clarification"}))
    def test_technical_summary_is_separate(self):
        error=RuntimeError("secret database detail"); self.assertEqual(technical_error_summary(error),"RuntimeError: secret database detail")
        self.assertNotIn("secret database",user_facing_error_message(stage="workflow"))

if __name__ == "__main__": unittest.main()
