import os, sqlite3, time
from pathlib import Path
from contextlib import contextmanager
from werkzeug.security import generate_password_hash

STATE = Path(os.environ.get('STATE_DIR', './state')).resolve()
SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user', balance INTEGER NOT NULL DEFAULT 0 CHECK(balance>=0), banned INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS plans(id TEXT PRIMARY KEY, name TEXT NOT NULL, price INTEGER NOT NULL, ram INTEGER NOT NULL, cpu INTEGER NOT NULL, slots INTEGER NOT NULL, days INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS bots(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), name TEXT NOT NULL, plan TEXT NOT NULL REFERENCES plans(id), entry TEXT NOT NULL, env TEXT NOT NULL DEFAULT '{}', ram INTEGER NOT NULL, cpu INTEGER NOT NULL, expires INTEGER NOT NULL, desired TEXT NOT NULL DEFAULT 'stopped', generation INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'Stopped', logs TEXT NOT NULL DEFAULT '', stats TEXT NOT NULL DEFAULT '{}', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS payments(id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), amount INTEGER NOT NULL CHECK(amount>0), method TEXT NOT NULL, reference TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending', created INTEGER NOT NULL, validation TEXT UNIQUE);
CREATE UNIQUE INDEX IF NOT EXISTS manual_ref ON payments(method,reference) WHERE method!='SSLCommerz';
CREATE TABLE IF NOT EXISTS ledger(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), delta INTEGER NOT NULL, note TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tickets(id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id), subject TEXT NOT NULL, message TEXT NOT NULL, reply TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'open', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, actor INTEGER NOT NULL, action TEXT NOT NULL, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY, count INTEGER NOT NULL, until INTEGER NOT NULL);
'''
def connect():
    c=sqlite3.connect(STATE/'cloud.sqlite3', timeout=20, isolation_level=None)
    c.row_factory=sqlite3.Row
    c.execute('PRAGMA foreign_keys=ON')
    c.execute('PRAGMA busy_timeout=20000')
    return c
@contextmanager
def tx(write=False):
    c=connect()
    try:
        c.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
        yield c
        c.commit()
    except Exception:
        c.rollback(); raise
    finally: c.close()
def now(): return int(time.time())
def init():
    STATE.mkdir(parents=True,exist_ok=True)
    (STATE/'projects').mkdir(exist_ok=True)
    c=connect()
    try:
        c.execute('PRAGMA journal_mode=WAL'); c.executescript(SCHEMA)
        cols={r[1] for r in c.execute('PRAGMA table_info(bots)')}
        for key, decl in {'remote_id':"TEXT NOT NULL DEFAULT ''",'create_pending':'INTEGER NOT NULL DEFAULT 0','applied_generation':'INTEGER NOT NULL DEFAULT -1','observed_at':'INTEGER NOT NULL DEFAULT 0','remote_error':"TEXT NOT NULL DEFAULT ''"}.items():
            if key not in cols: c.execute(f'ALTER TABLE bots ADD COLUMN {key} {decl}')
        c.execute("CREATE UNIQUE INDEX IF NOT EXISTS remote_unique ON bots(remote_id) WHERE remote_id!=''")
        c.executemany('INSERT OR IGNORE INTO plans VALUES(?,?,?,?,?,?,?)', [('free','Free',0,128,25,1,30),('premium','Premium',5000,512,50,3,30),('pro','Pro',15000,1024,100,5,30)])
    finally: c.close()
    email=os.getenv('ADMIN_EMAIL','').strip().lower(); pw=os.getenv('ADMIN_PASSWORD','')
    if email and len(pw)>=12 and not pw.startswith('REPLACE_'):
        with tx(True) as c:
            old=c.execute('SELECT role FROM users WHERE email=?',(email,)).fetchone()
            if old and old['role']!='admin': raise RuntimeError('Admin email already belongs to a normal user')
            if not old: c.execute('INSERT INTO users(email,password,role,created) VALUES(?,?,\'admin\',?)',(email,generate_password_hash(pw),now()))
def credit(c, uid, delta, note):
    if c.execute('UPDATE users SET balance=balance+? WHERE id=? AND balance+?>=0',(delta,uid,delta)).rowcount!=1: raise ValueError('Insufficient balance')
    c.execute('INSERT INTO ledger(user_id,delta,note,created) VALUES(?,?,?,?)',(uid,delta,note,now()))
def audit(c, actor, action): c.execute('INSERT INTO audit(actor,action,created) VALUES(?,?,?)',(actor,action,now()))
