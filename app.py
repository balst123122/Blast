import os, re, json, uuid, secrets, shutil, zipfile, stat
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath
from functools import wraps
from urllib.parse import urlparse
import requests
from flask import Flask, render_template, request, redirect, url_for, session, g, abort, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from db import STATE, tx, now, init, credit, audit

app=Flask(__name__)
secret=os.getenv('SECRET_KEY','')
if len(secret)<32 or secret.startswith('REPLACE_'): raise RuntimeError('Set SECRET_KEY to at least 32 random characters')
app.config.update(SECRET_KEY=secret, MAX_CONTENT_LENGTH=12*1024*1024, SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SECURE=os.getenv('COOKIE_SECURE','true')=='true', SESSION_COOKIE_SAMESITE='Lax')
init()
PUBLIC_ENABLED=os.getenv('PUBLIC_HOSTING_ENABLED','false').lower()=='true'
PUBLIC=os.getenv('PUBLIC_URL','http://localhost:8080').rstrip('/')
STORE=os.getenv('SSL_STORE_ID',''); PASS=os.getenv('SSL_STORE_PASSWORD','')
GATEWAY='https://securepay.sslcommerz.com' if os.getenv('SSL_LIVE')=='true' else 'https://sandbox.sslcommerz.com'
MANUAL={k:v for k,v in {'bKash':os.getenv('BKASH_NUMBER'),'Nagad':os.getenv('NAGAD_NUMBER'),'Rocket':os.getenv('ROCKET_NUMBER')}.items() if v}
@app.context_processor
def flags(): return {'public_enabled':PUBLIC_ENABLED,'provider_configured':bool(os.getenv('BH_API_KEY'))}
@app.template_filter('money')
def money(x): return f'{x/100:,.2f}'
@app.template_filter('date')
def date(x):
    from datetime import datetime, timezone, timedelta
    return datetime.fromtimestamp(x,timezone(timedelta(hours=6))).strftime('%d %b %Y %H:%M')
@app.before_request
def before():
    g.user=None
    if session.get('uid'):
        with tx() as c: g.user=c.execute('SELECT * FROM users WHERE id=?',(session['uid'],)).fetchone()
        if not g.user or g.user['banned']: session.clear(); g.user=None
    if 'csrf' not in session: session['csrf']=secrets.token_urlsafe(32)
    if request.method=='POST' and request.endpoint not in ('payment_notify','payment_return'):
        if not secrets.compare_digest(session['csrf'],request.form.get('csrf','')): abort(400,'Invalid CSRF token')
@app.after_request
def headers(r):
    r.headers['X-Content-Type-Options']='nosniff'; r.headers['X-Frame-Options']='DENY'; r.headers['Referrer-Policy']='same-origin'; r.headers['Cache-Control']='no-store'
    r.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self' https://*.sslcommerz.com"
    return r

def login_required(f):
    @wraps(f)
    def wrapper(*a,**k):
        if not g.user: return redirect(url_for('login'))
        return f(*a,**k)
    return wrapper

def admin_required(f):
    @wraps(f)
    @login_required
    def wrapper(*a,**k):
        if g.user['role']!='admin': abort(403)
        return f(*a,**k)
    return wrapper

def amount(s,minimum=20,maximum=50000):
    try:
        v=Decimal(s)
        if not v.is_finite() or v<minimum or v>maximum or v!=v.quantize(Decimal('.01')): raise ValueError()
        return int(v*100)
    except (InvalidOperation,ValueError,TypeError): raise ValueError(f'Amount must be ৳{minimum}–৳{maximum}, up to two decimals')

def fail(msg,endpoint='dashboard',**kw): flash(str(msg),'error'); return redirect(url_for(endpoint,**kw))
def rate(key,limit=12,seconds=600):
    with tx(True) as c:
        c.execute('DELETE FROM attempts WHERE until<=?',(now(),))
        r=c.execute('SELECT count FROM attempts WHERE key=?',(key,)).fetchone()
        if r and r['count']>=limit: abort(429)
        c.execute('INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1',(key,now()+seconds))
@app.get('/health')
def health():
    with tx() as c: c.execute('SELECT 1').fetchone()
    return 'OK'
@app.get('/')
def home(): return redirect(url_for('dashboard')) if g.user else render_template('home.html')
@app.route('/register',methods=['GET','POST'])
def register():
    if not PUBLIC_ENABLED: return fail('Public registration is disabled. Provider approval required.','login')
    if request.method=='POST':
        rate('reg:'+str(request.remote_addr),8,3600)
        e=request.form.get('email','').strip().lower(); p=request.form.get('password','')
        if not re.fullmatch(r'[^@\s]{1,80}@[^@\s]{1,120}\.[^@\s]{1,20}',e) or not 12<=len(p)<=128: return fail('Valid email and password of 12–128 characters required','register')
        if e==os.getenv('ADMIN_EMAIL','').lower(): return fail('Registration unavailable for this address','register')
        try:
            with tx(True) as c: uid=c.execute('INSERT INTO users(email,password,created) VALUES(?,?,?)',(e,generate_password_hash(p),now())).lastrowid
        except __import__('sqlite3').IntegrityError: return fail('Email already registered','register')
        session.clear(); session['uid']=uid; return redirect(url_for('dashboard'))
    return render_template('auth.html',mode='register')
@app.route('/login',methods=['GET','POST'])
def login():
    if request.method=='POST':
        e=request.form.get('email','').strip().lower(); p=request.form.get('password','')
        rate('login:'+str(request.remote_addr)+':'+e[:200]); rate('ip:'+str(request.remote_addr),100)
        with tx() as c: u=c.execute('SELECT * FROM users WHERE email=?',(e,)).fetchone()
        if not u or u['banned'] or len(p)>128 or not check_password_hash(u['password'],p): return fail('Invalid login','login')
        session.clear(); session['uid']=u['id']; return redirect(url_for('dashboard'))
    return render_template('auth.html',mode='login')
@app.post('/logout')
def logout(): session.clear(); return redirect(url_for('home'))
@app.get('/dashboard')
@login_required
def dashboard():
    with tx() as c:
        bots=c.execute("SELECT * FROM bots WHERE user_id=? AND desired!='deleted' ORDER BY created DESC",(g.user['id'],)).fetchall(); plans=c.execute('SELECT * FROM plans ORDER BY price').fetchall()
    return render_template('dashboard.html',bots=bots,plans=plans)

def safe_relative(s):
    if not s or len(s)>240 or '\\' in s or '\x00' in s: raise ValueError('Invalid file path')
    p=PurePosixPath(s)
    if p.is_absolute() or any(x in ('..','.') for x in p.parts) or not p.parts: raise ValueError('Invalid file path')
    return p

def extract(upload,dest):
    if not upload or not upload.filename: raise ValueError('Choose a .py or .zip file')
    if upload.filename.lower().endswith('.py'):
        data=upload.read(2*1024*1024+1)
        if len(data)>2*1024*1024: raise ValueError('Python file too large')
        (dest/'main.py').write_bytes(data); return
    if not upload.filename.lower().endswith('.zip'): raise ValueError('Only .py and .zip accepted')
    with zipfile.ZipFile(upload.stream) as z:
        infos=z.infolist()
        if len(infos)>500 or sum(i.file_size for i in infos)>30*1024*1024: raise ValueError('ZIP limit: 500 entries / 30 MB extracted')
        seen=set()
        for i in infos:
            p=safe_relative(i.filename); kind=stat.S_IFMT(i.external_attr>>16)
            if kind not in (0,stat.S_IFREG,stat.S_IFDIR) or str(p) in seen: raise ValueError('Unsupported or duplicate ZIP entry')
            seen.add(str(p)); target=dest.joinpath(*p.parts)
            if i.is_dir(): target.mkdir(parents=True,exist_ok=True); continue
            target.parent.mkdir(parents=True,exist_ok=True)
            with z.open(i) as src,target.open('xb') as out: shutil.copyfileobj(src,out)
@app.post('/bots')
@login_required
def create_bot():
    if not PUBLIC_ENABLED and g.user['role']!='admin': abort(403)
    rate('upload:'+str(g.user['id']),15,3600)
    bid=uuid.uuid4().hex; dest=STATE/'projects'/bid; name=request.form.get('name','').strip(); pid=request.form.get('plan',''); entry=request.form.get('entry','main.py').strip()
    try:
        if not 1<=len(name)<=60: raise ValueError('Name must be 1–60 characters')
        path=safe_relative(entry)
        if not re.fullmatch(r'[A-Za-z0-9_./-]+',str(path)) or path.suffix!='.py': raise ValueError('Entry point must be Python')
        dest.mkdir(mode=0o755); extract(request.files.get('project'),dest)
        if not dest.joinpath(*path.parts).is_file(): raise ValueError('Entry point not found; check ZIP structure')
        from worker import collect_files
        collect_files(dest)
        with tx(True) as c:
            p=c.execute('SELECT * FROM plans WHERE id=?',(pid,)).fetchone()
            if not p: raise ValueError('Unknown plan')
            n=c.execute("SELECT COUNT(*) FROM bots WHERE user_id=? AND plan=? AND desired!='deleted'",(g.user['id'],pid)).fetchone()[0]
            if n>=p['slots']: raise ValueError('Plan slot limit reached')
            total=c.execute("SELECT COUNT(*) FROM bots WHERE user_id=? AND desired!='deleted'",(g.user['id'],)).fetchone()[0]
            if total>=10: raise ValueError('Account bot limit reached')
            if c.execute("SELECT COUNT(*) FROM bots WHERE desired!='deleted' OR status!='Deleted'").fetchone()[0]>=int(os.getenv('MAX_PROJECTS','3')): raise ValueError('Server project limit reached')
            if p['price'] and (not PUBLIC_ENABLED or not os.getenv('BH_API_KEY')): raise ValueError('Paid hosting unavailable until configured')
            if p['price']: credit(c,g.user['id'],-p['price'],'Deploy '+bid)
            c.execute('INSERT INTO bots(id,user_id,name,plan,entry,ram,cpu,expires,created) VALUES(?,?,?,?,?,?,?,?,?)',(bid,g.user['id'],name,pid,str(path),p['ram'],p['cpu'],now()+p['days']*86400,now()))
    except (ValueError,OSError,zipfile.BadZipFile,RuntimeError,UnicodeError) as e:
        shutil.rmtree(dest,ignore_errors=True); return fail(e)
    flash('Bot created. Add environment variables if needed, then Start.'); return redirect(url_for('bot_detail',bid=bid))
def get_bot(c,bid,admin=False):
    b=c.execute("SELECT * FROM bots WHERE id=? AND desired!='deleted'",(bid,)).fetchone()
    if not b or (not admin and b['user_id']!=g.user['id']): abort(404)
    return b
@app.get('/bots/<bid>')
@login_required
def bot_detail(bid):
    with tx() as c: b=get_bot(c,bid)
    root=STATE/'projects'/bid; files=sorted(str(p.relative_to(root)) for p in root.rglob('*') if p.is_file()) if root.exists() else []
    return render_template('bot.html',bot=b,files=files,env=b['env'])
@app.get('/api/bots/<bid>')
@login_required
def bot_status(bid):
    with tx() as c: b=get_bot(c,bid)
    return jsonify(status=b['status'],desired=b['desired'],logs=b['logs'],stats=json.loads(b['stats']),expires=b['expires'],observed_at=b['observed_at'],error=b['remote_error'])
@app.post('/bots/<bid>/action')
@login_required
def bot_action(bid):
    action=request.form.get('action','')
    try:
        with tx(True) as c:
            b=get_bot(c,bid)
            if action=='renew':
                if not PUBLIC_ENABLED and g.user['role']!='admin': abort(403)
                p=c.execute('SELECT * FROM plans WHERE id=?',(b['plan'],)).fetchone()
                if b['expires']>now()+31*86400: raise ValueError('Renewal not yet needed')
                if p['price'] and (not PUBLIC_ENABLED or not os.getenv('BH_API_KEY')): raise ValueError('Paid hosting unavailable until configured')
                if p['price']: credit(c,g.user['id'],-p['price'],'Renew '+bid)
                c.execute('UPDATE bots SET expires=? WHERE id=?',(max(now(),b['expires'])+p['days']*86400,bid))
            elif action in ('start','stop','restart','delete'):
                if action in ('start','restart') and not PUBLIC_ENABLED and g.user['role']!='admin': abort(403)
                if action in ('start','restart') and b['expires']<=now(): raise ValueError('Renew hosting first')
                desired={'start':'running','restart':'running','stop':'stopped','delete':'deleted'}[action]
                c.execute("UPDATE bots SET desired=?,generation=generation+1,status=?,remote_error='' WHERE id=?",(desired,'Queued',bid))
            else: abort(400)
    except ValueError as e: return fail(e,'bot_detail',bid=bid)
    return redirect(url_for('dashboard') if action=='delete' else url_for('bot_detail',bid=bid))
@app.post('/bots/<bid>/env')
@login_required
def bot_env(bid):
    try:
        d=json.loads(request.form.get('env','{}'))
        if not isinstance(d,dict) or len(d)>40 or any(not isinstance(k,str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,79}',k) or k.upper().startswith(('BH_','SSL_','ADMIN_','LD_','PYTHON')) or k.upper() in ('PATH','HOME','SERVER_PORT','SECRET_KEY','STATE_DIR') or not isinstance(v,str) or len(v)>4000 or '\x00' in v for k,v in d.items()): raise ValueError('Invalid environment JSON')
        with tx(True) as c:
            b=get_bot(c,bid)
            if b['desired']!='stopped' or b['status'] not in ('Stopped','Exited','Expired'): raise ValueError('Stop bot and wait before editing')
            c.execute('UPDATE bots SET env=?,generation=generation+1 WHERE id=?',(json.dumps(d),bid))
    except (ValueError,TypeError) as e: return fail(e,'bot_detail',bid=bid)
    flash('Environment saved'); return redirect(url_for('bot_detail',bid=bid))
@app.route('/bots/<bid>/file',methods=['GET','POST'])
@login_required
def bot_file(bid):
    with tx() as c: b=get_bot(c,bid)
    try:
        p=safe_relative(request.values.get('path','')); f=(STATE/'projects'/bid).joinpath(*p.parts)
        if not f.is_file() or f.is_symlink() or f.stat().st_size>256*1024: raise ValueError('Only existing text files up to 256 KB can be edited')
        if request.method=='POST':
            data=request.form.get('content','').encode()
            if len(data)>256*1024: raise ValueError('File too large')
            with tx(True) as c:
                b=get_bot(c,bid)
                if b['desired']!='stopped' or b['status'] not in ('Stopped','Exited','Expired'): raise ValueError('Stop bot and wait before editing')
                root=STATE/'projects'/bid
                if sum(x.stat().st_size for x in root.rglob('*') if x.is_file())-f.stat().st_size+len(data)>2*1024*1024: raise ValueError('Project storage limit reached')
                temp=f.with_name('.edit-'+uuid.uuid4().hex); temp.write_bytes(data); temp.replace(f)
            flash('File saved'); return redirect(url_for('bot_detail',bid=bid))
        return render_template('file.html',bot=b,path=str(p),content=f.read_text(encoding='utf-8'))
    except (ValueError,OSError,UnicodeError) as e: return fail(e,'bot_detail',bid=bid)
@app.route('/wallet',methods=['GET','POST'])
@login_required
def wallet():
    if request.method=='POST' and not PUBLIC_ENABLED: return fail('Deposits disabled in private test mode','wallet')
    if request.method=='POST':
        rate('deposit:'+str(g.user['id']),15,3600)
        try:
            cents=amount(request.form.get('amount','')); method=request.form.get('method',''); ref=request.form.get('reference','').strip(); pid=uuid.uuid4().hex[:28]
            if method=='SSLCommerz':
                if not all(request.form.get(k,'').strip() for k in ('phone','address','city')): raise ValueError('Customer details required')
                if not STORE or not PASS: raise ValueError('Automatic gateway not configured')
            elif method not in MANUAL or not re.fullmatch(r'[A-Za-z0-9_.-]{5,120}',ref): raise ValueError('Select a configured method and valid transaction ID')
            with tx(True) as c:
                c.execute('INSERT INTO payments(id,user_id,amount,method,reference,created) VALUES(?,?,?,?,?,?)',(pid,g.user['id'],cents,method,ref,now()))
            if method=='SSLCommerz':
                params={'store_id':STORE,'store_passwd':PASS,'total_amount':f'{cents/100:.2f}','currency':'BDT','tran_id':pid,'success_url':PUBLIC+'/payment/return','fail_url':PUBLIC+'/payment/return','cancel_url':PUBLIC+'/payment/return','ipn_url':PUBLIC+'/payment/ipn','cus_name':g.user['email'].split('@')[0],'cus_email':g.user['email'],'cus_add1':request.form.get('address','')[:100],'cus_city':request.form.get('city','')[:50],'cus_country':'Bangladesh','cus_phone':request.form.get('phone',''),'shipping_method':'NO','product_name':'Bot Cloud wallet','product_category':'Hosting','product_profile':'non-physical-goods','num_of_item':1}
                r=requests.post(GATEWAY+'/gwprocess/v4/api.php',data=params,timeout=15); r.raise_for_status(); result=r.json(); link=result.get('GatewayPageURL',''); u=urlparse(link)
                if result.get('status')!='SUCCESS' or u.scheme!='https' or not (u.hostname=='sslcommerz.com' or (u.hostname or '').endswith('.sslcommerz.com')): raise ValueError('Gateway could not initiate payment')
                return redirect(link,303)
            flash('Deposit submitted. Admin will verify the transfer.')
        except (ValueError,requests.RequestException,__import__('sqlite3').IntegrityError) as e: return fail('Deposit could not be submitted. Check details or contact support.','wallet')
        return redirect(url_for('wallet'))
    with tx() as c:
        payments=c.execute('SELECT * FROM payments WHERE user_id=? ORDER BY created DESC LIMIT 100',(g.user['id'],)).fetchall(); ledger=c.execute('SELECT * FROM ledger WHERE user_id=? ORDER BY id DESC LIMIT 100',(g.user['id'],)).fetchall()
    return render_template('wallet.html',manual=MANUAL if PUBLIC_ENABLED else {},auto=bool(PUBLIC_ENABLED and STORE and PASS),payments=payments,ledger=ledger)
def verify_payment(val):
    if not PUBLIC_ENABLED: return False
    if not STORE or not PASS or not re.fullmatch(r'[A-Za-z0-9_-]{1,100}',val): return False
    r=requests.get(GATEWAY+'/validator/api/validationserverAPI.php',params={'val_id':val,'store_id':STORE,'store_passwd':PASS,'v':1,'format':'json'},timeout=15); r.raise_for_status(); v=r.json()
    if v.get('status') not in ('VALID','VALIDATED') or v.get('currency')!='BDT' or str(v.get('risk_level',''))!='0' or not v.get('tran_id'): return False
    paid=amount(str(v.get('amount','')))
    with tx(True) as c:
        p=c.execute("SELECT * FROM payments WHERE id=? AND method='SSLCommerz'",(v['tran_id'],)).fetchone()
        if not p or p['amount']!=paid: return False
        if p['status']=='approved': return p['validation']==val
        if p['status']!='pending': return False
        if c.execute('SELECT 1 FROM payments WHERE validation=?',(val,)).fetchone(): return False
        c.execute("UPDATE payments SET status='approved',validation=?,reference=? WHERE id=?",(val,str(v.get('bank_tran_id',''))[:120],p['id']))
        credit(c,p['user_id'],paid,'Verified gateway '+p['id']); return True
@app.post('/payment/ipn')
def payment_notify():
    try: return ('OK',200) if verify_payment(request.form.get('val_id','')) else ('Not verified',400)
    except (requests.RequestException,ValueError): return 'Validation unavailable',503
@app.route('/payment/return',methods=['GET','POST'])
def payment_return():
    if request.method=='POST' and request.form.get('val_id'):
        try: verify_payment(request.form['val_id'])
        except (requests.RequestException,ValueError): pass
    return render_template('return.html')
@app.route('/support',methods=['GET','POST'])
@login_required
def support():
    if request.method=='POST':
        rate('ticket:'+str(g.user['id']),10,3600)
        s=request.form.get('subject','').strip(); m=request.form.get('message','').strip()
        if not 1<=len(s)<=100 or not 1<=len(m)<=4000: return fail('Invalid ticket','support')
        with tx(True) as c: c.execute('INSERT INTO tickets(user_id,subject,message,created) VALUES(?,?,?,?)',(g.user['id'],s,m,now()))
        return redirect(url_for('support'))
    with tx() as c: tickets=c.execute('SELECT * FROM tickets WHERE user_id=? ORDER BY id DESC LIMIT 100',(g.user['id'],)).fetchall()
    return render_template('support.html',tickets=tickets)
@app.get('/admin')
@admin_required
def admin():
    with tx() as c:
        users=c.execute('SELECT * FROM users ORDER BY id DESC LIMIT 200').fetchall(); bots=c.execute("SELECT bots.*,users.email FROM bots JOIN users ON users.id=bots.user_id WHERE desired!='deleted' OR status!='Deleted' ORDER BY created DESC LIMIT 200").fetchall(); payments=c.execute('SELECT payments.*,users.email FROM payments JOIN users ON users.id=payments.user_id ORDER BY created DESC LIMIT 200').fetchall(); plans=c.execute('SELECT * FROM plans ORDER BY price').fetchall(); tickets=c.execute('SELECT tickets.*,users.email FROM tickets JOIN users ON users.id=tickets.user_id ORDER BY tickets.id DESC LIMIT 100').fetchall(); logs=c.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 50').fetchall()
        totals=[c.execute(q).fetchone()[0] for q in ['SELECT COUNT(*) FROM users',"SELECT COUNT(*) FROM bots WHERE desired!='deleted'","SELECT COUNT(*) FROM bots WHERE status='Running'","SELECT COALESCE(SUM(amount),0) FROM payments WHERE status='approved'"]]
    return render_template('admin.html',users=users,bots=bots,payments=payments,plans=plans,tickets=tickets,logs=logs,totals=totals)
@app.post('/admin/action')
@admin_required
def admin_action():
    a=request.form.get('action',''); target=request.form.get('id','')
    try:
        with tx(True) as c:
            if a in ('approve','reject'):
                p=c.execute('SELECT * FROM payments WHERE id=?',(target,)).fetchone()
                if not p or p['method']=='SSLCommerz' or p['status']!='pending': raise ValueError('Only pending manual deposits can be reviewed')
                if a=='approve': credit(c,p['user_id'],p['amount'],'Manual approved '+target)
                c.execute('UPDATE payments SET status=? WHERE id=?',('approved' if a=='approve' else 'rejected',target))
            elif a in ('ban','unban','credit','debit'):
                u=c.execute('SELECT * FROM users WHERE id=?',(target,)).fetchone()
                if not u or u['role']=='admin': raise ValueError('Cannot modify admin account')
                if a in ('credit','debit'): credit(c,u['id'],amount(request.form.get('amount',''),1)*(1 if a=='credit' else -1),'Admin adjustment')
                else:
                    c.execute('UPDATE users SET banned=? WHERE id=?',(int(a=='ban'),u['id']))
                    if a=='ban': c.execute("UPDATE bots SET desired='stopped',generation=generation+1 WHERE user_id=? AND desired!='deleted'",(u['id'],))
            elif a in ('stop','delete'):
                b=get_bot(c,target,True); c.execute('UPDATE bots SET desired=?,generation=generation+1 WHERE id=?',('stopped' if a=='stop' else 'deleted',b['id']))
            elif a=='recover_create':
                # Only admin can resolve uncertain provisioning after checking the provider panel.
                b=c.execute('SELECT * FROM bots WHERE id=?',(target,)).fetchone()
                if not b or b['status']!='Needs admin review' or not b['create_pending'] or b['remote_id']: raise ValueError('No uncertain creation to resolve')
                rid=request.form.get('remote_id','').strip()
                if rid:
                    from provider import Provider
                    Provider.path(rid)
                    # Require the exact generated deployment name and ownership before linking.
                    details=Provider().call('GET',Provider.path(rid))
                    details=details.get('deployment',details)
                    if details.get('name')!='bc-'+target or details.get('owned') is not True: raise ValueError('Deployment name or ownership mismatch')
                elif request.form.get('confirmed_absent')!='yes': raise ValueError('Confirm no matching deployment exists')
                c.execute("UPDATE bots SET remote_id=?,create_pending=0,desired=CASE WHEN desired='deleted' THEN 'deleted' ELSE 'stopped' END,status='Queued',remote_error='' WHERE id=?",(rid,target))
            elif a=='plan':
                price=amount(request.form.get('price',''),0,50000); ram=int(request.form['ram']); cpu=int(request.form['cpu']); slots=int(request.form['slots']); days=int(request.form['days'])
                if not 64<=ram<=2048 or not 10<=cpu<=200 or not 1<=slots<=10 or not 1<=days<=365 or (target=='free' and price!=0) or (target!='free' and price<100): raise ValueError('Plan values out of range')
                c.execute('UPDATE plans SET price=?,ram=?,cpu=?,slots=?,days=? WHERE id=?',(price,ram,cpu,slots,days,target))
            elif a=='reply':
                reply=request.form.get('reply','').strip()
                if not 1<=len(reply)<=4000: raise ValueError('Invalid reply')
                c.execute("UPDATE tickets SET reply=?,status='closed' WHERE id=?",(reply,target))
            else: abort(400)
            audit(c,g.user['id'],a+' '+target)
        flash('Action completed')
    except (ValueError,KeyError,__import__('sqlite3').IntegrityError) as e: flash(str(e),'error')
    except Exception:
        app.logger.exception('Admin operation failed'); flash('Admin operation failed; inspect server logs','error')
    return redirect(url_for('admin'))
