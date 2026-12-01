import io, os, tempfile, unittest, zipfile
from unittest.mock import patch, Mock
from pathlib import Path

TEMP=tempfile.TemporaryDirectory()
os.environ.update(PUBLIC_HOSTING_ENABLED='true',STATE_DIR=TEMP.name, SECRET_KEY='test-secret-only-'+'a'*48, ADMIN_EMAIL='admin@example.com',ADMIN_PASSWORD='test-admin-123456',COOKIE_SECURE='false',BKASH_NUMBER='01234567890',SSL_STORE_ID='test-store',SSL_STORE_PASSWORD='test-password')
from app import app, extract
from db import tx, now
from werkzeug.datastructures import FileStorage

class Smoke(unittest.TestCase):
    def setUp(self): self.client=app.test_client()
    def post(self,path,data):
        with self.client.session_transaction() as s: token=s.get('csrf','')
        if not token:
            self.client.get('/')
            with self.client.session_transaction() as s: token=s['csrf']
        return self.client.post(path,data={**data,'csrf':token})
    def test_flow(self):
        self.assertEqual(self.client.get('/').status_code,200)
        self.client.get('/register'); self.assertEqual(self.post('/register',{'email':'user@example.com','password':'test-password123'}).status_code,302)
        self.assertEqual(self.client.get('/dashboard').status_code,200)
        self.assertEqual(self.client.get('/admin').status_code,403)
        self.assertEqual(self.client.post('/logout').status_code,400)
        self.assertEqual(self.post('/bots',{'name':'test','plan':'free','entry':'main.py','project':(io.BytesIO(b'print(1)'), 'main.py')}).status_code,302)
        with tx() as c: b=c.execute('SELECT * FROM bots WHERE name=\'test\'').fetchone(); bid=b['id']; uid=b['user_id']
        self.assertEqual(self.client.get('/bots/'+bid).status_code,200)
        self.assertEqual(self.client.get('/api/bots/'+bid).json['status'],'Stopped')
        self.post('/bots/'+bid+'/action',{'action':'start'})
        self.assertEqual(self.client.get('/api/bots/'+bid).json['desired'],'running')
        self.assertEqual(self.post('/wallet',{'method':'bKash','amount':'50','reference':'TXN12345'}).status_code,302)
        self.assertEqual(self.client.get('/wallet').status_code,200)
        self.post('/logout',{}); self.client.get('/login'); self.post('/login',{'email':'admin@example.com','password':'test-admin-123456'})
        self.assertEqual(self.client.get('/admin').status_code,200)
        with tx() as c: pid=c.execute("SELECT id FROM payments WHERE reference='TXN12345'").fetchone()[0]
        self.post('/admin/action',{'id':pid,'action':'approve'}); self.post('/admin/action',{'id':pid,'action':'approve'})
        with tx() as c: self.assertEqual(c.execute('SELECT balance FROM users WHERE id=?',(uid,)).fetchone()[0],5000)
        with tx(True) as c: c.execute("INSERT INTO payments(id,user_id,amount,method,created) VALUES('gateway-test',?,2000,'SSLCommerz',?)",(uid,now()))
        response=Mock(); response.json.return_value={'status':'VALID','currency':'BDT','risk_level':'0','tran_id':'gateway-test','amount':'20.00','bank_tran_id':'BANK123'}
        with patch('app.requests.get',return_value=response):
            for _ in range(2): self.assertEqual(self.client.post('/payment/ipn',data={'val_id':'valid123'}).status_code,200)
        with tx() as c: self.assertEqual(c.execute('SELECT balance FROM users WHERE id=?',(uid,)).fetchone()[0],7000)
    def test_zip_traversal(self):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as z: z.writestr('../escape.py','x')
        stream.seek(0)
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError): extract(FileStorage(stream=stream,filename='bad.zip'),Path(d))
if __name__=='__main__': unittest.main()
