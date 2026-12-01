import unittest
from unittest.mock import Mock, patch
from provider import Provider, ProviderError

class ProviderContract(unittest.TestCase):
    def setUp(self):
        self.p=Provider('fake-test-key'); self.p.session=Mock()
        self.p.session.request.return_value=Mock(status_code=200,content=b'{}',headers={})
    def result(self,data): self.p.session.request.return_value.json.return_value=data
    @patch('provider.time.sleep')
    def test_create_and_power(self,_):
        self.result({'deployment':{'id':'dep_example'}})
        self.assertEqual(self.p.create('bc-abc',128,25),'dep_example')
        a,k=self.p.session.request.call_args
        self.assertEqual(a,('POST','https://bot-hosting.net/api/v1/deployments'))
        self.assertEqual(k['json']['ramMB'],128)
        self.assertEqual(k['headers']['Authorization'],'Bearer fake-test-key')
        self.assertFalse(k['allow_redirects'])
        self.result({'ok':True}); self.p.power('dep_example','start')
        self.assertEqual(self.p.session.request.call_args.kwargs['json']['action'],'start')
    @patch('provider.time.sleep')
    def test_files_and_resources(self,_):
        self.result({'ok':True}); self.p.files('dep_example',[{'path':'/main.py','content':'print(1)','mode':'overwrite'}])
        self.assertTrue(self.p.session.request.call_args.args[1].endswith('/files/writeMany'))
        self.result({'state':'running','cpu':{'usedPercent':10}})
        self.assertEqual(self.p.resources('dep_example')['state'],'running')
    @patch('provider.time.sleep')
    def test_error(self,_):
        self.p.session.request.return_value.status_code=429
        self.p.session.request.return_value.headers={'Retry-After':'10'}
        with self.assertRaises(ProviderError) as err: self.p.resources('dep_example')
        self.assertEqual(err.exception.status,429)
        with self.assertRaises(ValueError): self.p.resources('../other')
