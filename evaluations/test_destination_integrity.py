import unittest
from orchestration.traveller_workflow import _check_destination_integrity

class DestinationIntegrityTests(unittest.TestCase):
    def test_country_context_for_requested_cities_is_allowed(self):
        result={"extracted_destinations":[
            {"name":"Switzerland","entity_type":"country"},
            {"name":"Lucerne","entity_type":"city","country_context":"Switzerland"},
            {"name":"Interlaken","entity_type":"city","country_context":"Switzerland"}] }
        self.assertEqual(_check_destination_integrity(result,"Lucerne and Interlaken","Chennai"),[])
    def test_unrequested_extra_place_is_rejected(self):
        result={"extracted_destinations":[{"name":"Goa","entity_type":"region"},{"name":"Chennai","entity_type":"city"}]}
        self.assertTrue(_check_destination_integrity(result,"Goa","Bengaluru"))
    def test_origin_substitution_is_rejected(self):
        result={"extracted_destinations":[{"name":"Chennai","entity_type":"city"}]}
        message=_check_destination_integrity(result,"Goa","Chennai")
        self.assertIn("starting city",message[0].lower())
    def test_country_only_expected_destination_is_allowed(self):
        result={"extracted_destinations":[{"name":"Switzerland","entity_type":"country"}]}
        self.assertEqual(_check_destination_integrity(result,"Switzerland",None),[])

if __name__ == "__main__": unittest.main(verbosity=2)
