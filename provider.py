"""Bot-Hosting.net public beta REST API. No local execution of customer code."""
import os, re, time
from urllib.parse import quote
import requests
BASE='https://bot-hosting.net/api/v1'
class ProviderError(Exception):
    def __init__(self, message, status=None):
        super().__init__(message); self.status=status
class Provider:
    def __init__(self,key=None):
        self.key=key or os.getenv('BH_API_KEY',''); self.session=requests.Session(); self.next_call=0
    def call(self,method,path,body=None,params=None):
        if not self.key: raise ProviderError('Provider API key is not configured')
        if not path.startswith('/') or path.startswith('//'): raise ValueError('Invalid API path')
        time.sleep(max(0,self.next_call-time.monotonic())); self.next_call=time.monotonic()+0.65
        try:
            r=self.session.request(method,BASE+path,json=body,params=params,headers={'Authorization':'Bearer '+self.key},timeout=(5,45),allow_redirects=False)
        except requests.RequestException as e: raise ProviderError('Provider connection failed; outcome may be unknown') from e
        if r.status_code==429:
            try: delay=max(5,min(300,int(r.headers.get('Retry-After','30'))))
            except ValueError: delay=30
            self.next_call=time.monotonic()+delay
        if not 200<=r.status_code<300: raise ProviderError(f'Provider HTTP {r.status_code}; inspect provider panel',r.status_code)
        if not r.content: return {}
        try: result=r.json()
        except ValueError as e: raise ProviderError('Invalid provider response') from e
        if not isinstance(result,dict) or result.get('ok') is False: raise ProviderError('Provider rejected operation')
        return result
    @staticmethod
    def path(rid):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,120}',rid): raise ValueError('Invalid deployment ID')
        return '/deployments/'+rid
    def create(self,name,ram,cpu):
        r=self.call('POST','/deployments',{'name':name,'source':'blank','runtime':'python','ramMB':ram,'cpuPct':cpu,'storageMB':512})
        d=r.get('deployment',r); rid=d.get('id',''); self.path(rid); return rid
    def power(self,rid,action): return self.call('POST',self.path(rid)+'/power',{'action':action,'waitSeconds':0})
    def resources(self,rid): return self.call('GET',self.path(rid)+'/resources')
    def logs(self,rid): return self.call('GET',self.path(rid)+'/logs',params={'size':100,'waitSeconds':0})
    def startup(self,rid,entry,command): return self.call('PATCH',self.path(rid)+'/startup',{'entryFile':entry,'startCommand':command})
    def files(self,rid,files): return self.call('POST',self.path(rid)+'/files/writeMany',{'files':files})
    def env_list(self,rid): return self.call('GET',self.path(rid)+'/env').get('variables',[])
    def env_set(self,rid,key,value): return self.call('POST',self.path(rid)+'/env',{'key':key,'value':value,'secret':True})
    def env_delete(self,rid,key): return self.call('DELETE',self.path(rid)+'/env/'+quote(key,safe=''))
    def delete(self,rid): return self.call('DELETE',self.path(rid))
