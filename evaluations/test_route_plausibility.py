from __future__ import annotations
import sys, types, unittest
from unittest.mock import patch
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
try:
 import sarvamai
except ImportError:
 stub=types.ModuleType("sarvamai")
 class _Unused:
  def __init__(self,*a,**k): raise AssertionError("Offline test attempted Sarvam")
 stub.SarvamAI=_Unused; sys.modules["sarvamai"]=stub
from agents import travel_research_agent_v1 as agent

class RoutePlausibilityTests(unittest.TestCase):
 def test_rejects_impossible_walking_speed(self):
  issue=agent.route_plausibility_issue(22.55,163,"walking")
  self.assertIsNotNone(issue); self.assertIn("8.3 km/h",issue)
 def test_accepts_normal_walking_speed(self):
  self.assertIsNone(agent.route_plausibility_issue(2.0,30,"walking"))
 def test_rejects_invalid_zero_duration(self):
  self.assertIsNotNone(agent.route_plausibility_issue(2.0,0,"walking"))
 def test_rejects_implausible_driving_speed(self):
  self.assertIsNotNone(agent.route_plausibility_issue(250,40,"driving"))
 def test_accepts_normal_driving_speed(self):
  self.assertIsNone(agent.route_plausibility_issue(30,35,"driving"))
 def test_sequential_router_marks_implausible_walk_unavailable(self):
  plan={"itinerary":[{"day":1,"destination":"Luzern","activities":[{"place_name":"Remote viewpoint","destination":"Luzern"}]}]}
  research={"destination_results":[{"destination":{"name":"Luzern","latitude":47.0,"longitude":8.0},"research":{"results":[{"name":"Remote viewpoint","latitude":47.2,"longitude":8.2,"suggested_mode":"walking"}]}}]}
  with patch.object(agent,"calculate_route",return_value={"distance_km":22.55,"duration_minutes":163}):
   result=agent.calculate_sequential_itinerary_routes(plan,research)
  route=result["itinerary"][0]["activities"][0]["sequential_route"]
  self.assertEqual(route["status"],"unavailable")
  self.assertIn("above the 7.0 km/h sanity limit",route["reason"])

if __name__=="__main__": unittest.main(verbosity=2)
