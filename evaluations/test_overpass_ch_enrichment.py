from __future__ import annotations
import sys, types, unittest
from pathlib import Path
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from agents import visitor_access_enrichment_agent_v1 as enrichment

class _Response:
    def raise_for_status(self): pass
    def json(self): return {"elements": []}

class _Client:
    def __init__(self, **kwargs): self.kwargs=kwargs; self.calls=[]
    def __enter__(self): return self
    def __exit__(self,*args): return False
    def post(self,url,**kwargs):
        self.calls.append((url,kwargs)); return _Response()

class HostedOverpassEnrichmentTests(unittest.TestCase):
    def test_enabled_hosted_provider_uses_api_key_header(self):
        created=[]
        def factory(**kwargs):
            client=_Client(**kwargs); created.append(client); return client
        with patch.object(enrichment,"OVERPASS_CH_ENABLED",True), \
             patch.object(enrichment,"OVERPASS_CH_API_KEY","test-key-not-real"):
            result=enrichment._request_overpass("[out:json];node(1);out;",client_factory=factory)
        self.assertEqual(result,{"elements":[]})
        self.assertEqual(created[0].calls[0][0],enrichment.OVERPASS_CH_URL)
        self.assertEqual(created[0].kwargs["headers"]["X-API-Key"],"test-key-not-real")

    def test_hosted_provider_disabled_does_not_send_key(self):
        created=[]
        def factory(**kwargs):
            client=_Client(**kwargs); created.append(client); return client
        with patch.object(enrichment,"OVERPASS_CH_ENABLED",False), \
             patch.object(enrichment,"OVERPASS_CH_API_KEY","test-key-not-real"):
            result=enrichment._request_overpass("[out:json];node(1);out;",client_factory=factory)
        self.assertEqual(result,{"elements":[]})
        self.assertEqual(created[0].calls[0][0],enrichment.OVERPASS_URLS[0])
        self.assertNotIn("X-API-Key",created[0].kwargs["headers"])

if __name__=="__main__": unittest.main(verbosity=2)
