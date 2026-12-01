"""One controller, separate remote deployment per project. No subprocess or Docker."""
import os, time, json, logging, shlex, shutil
from db import STATE, tx, now
from provider import Provider, ProviderError
log=logging.getLogger('botcloud.worker')
POLL=max(10,int(os.getenv('BH_POLL_SECONDS','15')))
PUBLIC=os.getenv('PUBLIC_HOSTING_ENABLED','false').lower()=='true'

def set_fields(bid,**values):
    with tx(True) as c: c.execute('UPDATE bots SET '+','.join(k+'=?' for k in values)+' WHERE id=?',(*values.values(),bid))

def snapshot(bid):
    with tx() as c: return c.execute('SELECT bots.*,users.banned,users.role FROM bots JOIN users ON users.id=bots.user_id WHERE bots.id=?',(bid,)).fetchone()

def wanted(b):
    if b['desired']=='deleted': return 'deleted'
    if b['expires']<=now() or b['banned'] or (not PUBLIC and b['role']!='admin'): return 'stopped'
    return b['desired']

def collect_files(root):
    files=[]; size=0
    for p in sorted(root.rglob('*')):
        if p.is_file():
            if p.is_symlink(): raise ValueError('Unsupported symlink')
            content=p.read_text(encoding='utf-8'); size+=len(content.encode('utf-8'))
            if size>2*1024*1024 or len(files)>=100: raise ValueError('Text projects limited to 2 MiB and 100 files')
            files.append({'path':'/'+p.relative_to(root).as_posix(),'content':content,'mode':'overwrite'})
    return files

def stats_of(r):
    mem=r.get('memory',{}); cpu=r.get('cpu',{}); disk=r.get('disk',{})
    def mb(v): return round(v/1048576,1) if isinstance(v,(int,float)) else None
    return {'ram_mb':mb(mem.get('usedBytes')),'limit_mb':mb(mem.get('limitBytes')),'cpu_percent':cpu.get('usedPercent'),'cpu_limit':cpu.get('limitPercent'),'disk_mb':mb(disk.get('usedBytes')),'uptime_ms':r.get('uptimeMs')}

def reconcile(api,b):
    bid=b['id']; desired=wanted(b); rid=b['remote_id']; root=STATE/'projects'/bid
    if desired=='stopped' and b['desired']=='running':
        with tx(True) as c: c.execute("UPDATE bots SET desired='stopped',generation=generation+1 WHERE id=? AND generation=? AND desired='running'",(bid,b['generation']))
        b=snapshot(bid); desired=wanted(b)
    if b['create_pending'] and not rid:
        set_fields(bid,status='Needs admin review',remote_error='Creation outcome unknown. Check provider panel before retrying.'); return
    if desired=='deleted':
        if rid:
            try: api.delete(rid)
            except ProviderError as e:
                if e.status!=404: raise
        shutil.rmtree(root,ignore_errors=True); set_fields(bid,status='Deleted',remote_id='',logs='',stats='{}',remote_error='',observed_at=now()); return
    if not rid and desired!='running':
        if b['status']=='Provider error' and b['remote_error']: return
        set_fields(bid,status='Expired' if b['expires']<=now() else 'Stopped',remote_error='',observed_at=0); return
    if not rid:
        # Durable flag BEFORE the non-idempotent call; no automatic duplicate creation after a timeout/crash.
        files=collect_files(root)
        with tx(True) as c:
            if c.execute("UPDATE bots SET create_pending=1,status='Provisioning' WHERE id=? AND generation=? AND desired='running' AND create_pending=0",(bid,b['generation'])).rowcount!=1: return
        try: rid=api.create('bc-'+bid,b['ram'],b['cpu'])
        except ProviderError as e:
            if e.status in (400,401,403,404,409,422,429):
                set_fields(bid,create_pending=0)
                with tx(True) as c: c.execute("UPDATE bots SET desired='stopped' WHERE id=? AND generation=? AND desired='running'",(bid,b['generation']))
            raise
        set_fields(bid,remote_id=rid,create_pending=0)
        b=snapshot(bid); desired=wanted(b)
        if desired!='running': return
    r=api.resources(rid); state=str(r.get('state','unknown')).lower()
    if desired=='stopped':
        if state not in ('stopped','offline','exited'): api.power(rid,'stop')
        r=api.resources(rid); state=str(r.get('state','unknown')).lower()
        if state in ('stopped','offline','exited'):
            set_fields(bid,status='Expired' if b['expires']<=now() else 'Stopped',stats=json.dumps(stats_of(r)),observed_at=now(),remote_error=''); return
    elif desired=='running' and b['generation']!=b['applied_generation']:
        # Stop before syncing local source; never run it on this website server.
        if state not in ('stopped','offline','exited'):
            api.power(rid,'stop'); return
        files=collect_files(root)
        if files: api.files(rid,files)
        env=json.loads(b['env'])
        for item in api.env_list(rid):
            key=item.get('key')
            if key and not item.get('system') and key not in env: api.env_delete(rid,key)
        for key,value in env.items(): api.env_set(rid,key,value)
        entry=shlex.quote(b['entry']); command=('python -m pip install -r requirements.txt && ' if (root/'requirements.txt').is_file() else '')+'exec python -u '+entry
        api.startup(rid,b['entry'],command)
        # Respect a concurrent stop, delete, expiry or ban before starting.
        latest=snapshot(bid)
        if wanted(latest)!='running' or latest['generation']!=b['generation']: return
        api.power(rid,'start'); set_fields(bid,applied_generation=b['generation'])
        r=api.resources(rid); state=str(r.get('state','unknown')).lower()
    lines=api.logs(rid).get('lines',[])
    status={'running':'Running','stopped':'Exited' if desired=='running' else 'Stopped','offline':'Exited' if desired=='running' else 'Stopped','starting':'Starting','stopping':'Stopping','installing':'Installing','exited':'Exited'}.get(state,'Provider: '+state[:40])
    set_fields(bid,status=status,logs='\n'.join(str(x) for x in lines)[-24000:],stats=json.dumps(stats_of(r)),observed_at=now(),remote_error='')

def run_forever():
    api=Provider()
    while True:
        try:
            if not api.key: time.sleep(POLL); continue
            with tx() as c: ids=[r[0] for r in c.execute("SELECT id FROM bots WHERE desired!='deleted' OR status!='Deleted' ORDER BY created")]
            for bid in ids:
                try: reconcile(api,snapshot(bid))
                except Exception as e:
                    log.warning('Reconcile %s: %s',bid,type(e).__name__)
                    set_fields(bid,status='Provider error',remote_error=str(e)[:200] if isinstance(e,ProviderError) else 'Controller error; inspect server logs',stats='{}')
        except Exception: log.exception('Controller cycle failed')
        time.sleep(POLL)
