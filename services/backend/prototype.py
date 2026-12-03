"""Integrated book club prototype; PostgreSQL deployment, SQLite offline fallback."""
import os, sqlite3, uuid, secrets, hashlib, hmac, base64, time, json
from pathlib import Path
from contextlib import contextmanager, asynccontextmanager
from datetime import datetime, timezone
from fastapi import FastAPI, APIRouter, HTTPException, Header, Depends
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

DSN = os.getenv('DSN', '')
SQLITE_PATH = os.getenv('SQLITE_PATH', str(Path(__file__).resolve().parents[2] / 'prototype.sqlite3'))
SECRET = os.getenv('SESSION_SECRET') or secrets.token_hex(32)
DEMO_PASSWORD = os.getenv('DEMO_PASSWORD', 'BookClub2026!')
UI = Path(os.getenv('PROTOTYPE_UI', str(Path(__file__).resolve().parents[1] / 'frontend' / 'prototype.html')))
SCHEMA = '''
CREATE TABLE IF NOT EXISTS bc_users (id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT UNIQUE NOT NULL, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bc_clubs (id TEXT PRIMARY KEY, name TEXT NOT NULL, invite TEXT UNIQUE NOT NULL, chat TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS bc_members (club TEXT REFERENCES bc_clubs(id), usr TEXT REFERENCES bc_users(id), role TEXT NOT NULL CHECK(role IN ('organizer','member')), PRIMARY KEY(club,usr));
CREATE TABLE IF NOT EXISTS bc_books (id TEXT PRIMARY KEY, title TEXT NOT NULL, author TEXT NOT NULL, UNIQUE(title,author));
CREATE TABLE IF NOT EXISTS bc_polls (id TEXT PRIMARY KEY, club TEXT NOT NULL REFERENCES bc_clubs(id), title TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('open','closed')), winner TEXT REFERENCES bc_books(id));
CREATE TABLE IF NOT EXISTS bc_options (poll TEXT REFERENCES bc_polls(id), book TEXT REFERENCES bc_books(id), PRIMARY KEY(poll,book));
CREATE TABLE IF NOT EXISTS bc_votes (poll TEXT NOT NULL, usr TEXT REFERENCES bc_users(id), book TEXT NOT NULL, PRIMARY KEY(poll,usr), FOREIGN KEY(poll,book) REFERENCES bc_options(poll,book));
CREATE TABLE IF NOT EXISTS bc_meetings (poll TEXT PRIMARY KEY REFERENCES bc_polls(id), date TEXT NOT NULL, place TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS bc_reviews (id TEXT PRIMARY KEY, usr TEXT NOT NULL REFERENCES bc_users(id), book TEXT NOT NULL REFERENCES bc_books(id), body TEXT NOT NULL, photo TEXT NOT NULL DEFAULT '', UNIQUE(usr,book));
CREATE TABLE IF NOT EXISTS bc_publications (review TEXT REFERENCES bc_reviews(id), club TEXT REFERENCES bc_clubs(id), PRIMARY KEY(review,club));
'''
class DB:
    def __init__(self, conn): self.conn = conn
    def q(self, sql, *args):
        return self.conn.execute(sql.replace('?', '%s') if DSN else sql, args)
    def one(self, sql, *args):
        row = self.q(sql,*args).fetchone(); return dict(row) if row is not None else None
    def all(self, sql, *args): return [dict(r) for r in self.q(sql,*args).fetchall()]

@contextmanager
def db(write=False):
    if DSN:
        import psycopg
        from psycopg.rows import dict_row
        conn = psycopg.connect(DSN, row_factory=dict_row, connect_timeout=15)
    else:
        conn = sqlite3.connect(SQLITE_PATH, timeout=15); conn.row_factory=sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
    try:
        if write and not DSN: conn.execute('BEGIN IMMEDIATE')
        yield DB(conn); conn.commit()
    except BaseException:
        conn.rollback(); raise
    finally: conn.close()

def uid(): return uuid.uuid4().hex

def pw_hash(pw, salt=None):
    salt = salt or secrets.token_hex(16)
    return salt + ':' + hashlib.pbkdf2_hmac('sha256',pw.encode(),bytes.fromhex(salt),160000).hex()

def init_db():
    with db(True) as d:
        if DSN: d.q('SELECT pg_advisory_xact_lock(719862)')
        for sql in SCHEMA.split(';'):
            if sql.strip(): d.q(sql)
        for i,n,e in [('anna','Анна','anna@demo.test'),('maria','Мария','maria@demo.test'),('olga','Ольга','olga@demo.test')]:
            d.q('INSERT INTO bc_users VALUES (?,?,?,?) ON CONFLICT DO NOTHING',i,n,e,pw_hash(DEMO_PASSWORD))
        for i,n,invite in [('gothic','Готические чтения','GOTHIC26'),('winter','Зимняя библиотека','WINTER26')]:
            d.q('INSERT INTO bc_clubs(id,name,invite) VALUES (?,?,?) ON CONFLICT DO NOTHING',i,n,invite)
        for c,u,r in [('gothic','anna','organizer'),('gothic','maria','member'),('winter','maria','organizer'),('winter','anna','member'),('winter','olga','member')]:
            d.q('INSERT INTO bc_members VALUES (?,?,?) ON CONFLICT DO NOTHING',c,u,r)

def fail(code,msg): raise HTTPException(code,msg)
def make_token(user):
    payload=f'{user}.{int(time.time())+43200}'; return payload+'.'+hmac.new(SECRET.encode(),payload.encode(),hashlib.sha256).hexdigest()
def auth(authorization: str = Header(default='')):
    try:
        token=authorization.removeprefix('Bearer '); user,expiry,sig=token.split('.')
        if int(expiry)<time.time() or not hmac.compare_digest(sig,hmac.new(SECRET.encode(),f'{user}.{expiry}'.encode(),hashlib.sha256).hexdigest()): raise ValueError()
        return user
    except (ValueError,TypeError): fail(401,'Войдите в аккаунт')
def member(d,c,u,organizer=False):
    row=d.one('SELECT role FROM bc_members WHERE club=? AND usr=?',c,u)
    if not row or (organizer and row['role']!='organizer'): fail(403,'Недостаточно прав в клубе')
    return row['role']
def poll(d,p,u,organizer=False,lock=False):
    row=d.one('SELECT * FROM bc_polls WHERE id=?'+(' FOR UPDATE' if lock and DSN else ''),p)
    if not row: fail(404,'Голосование не найдено')
    member(d,row['club'],u,organizer); return row

def options(d,p): return d.all('''SELECT b.id,b.title,b.author,(SELECT COUNT(*) FROM bc_votes v WHERE v.poll=? AND v.book=b.id) AS votes FROM bc_options o JOIN bc_books b ON b.id=o.book WHERE o.poll=? ORDER BY b.title,b.id''',p,p)
def book_id(d,title,author):
    title,author=title.strip(),author.strip()
    if not title or not author: fail(422,'Укажите название и автора')
    d.q('INSERT INTO bc_books VALUES (?,?,?) ON CONFLICT(title,author) DO NOTHING',uid(),title,author)
    return d.one('SELECT id FROM bc_books WHERE title=? AND author=?',title,author)['id']

router=APIRouter(prefix='/api')
class Login(BaseModel): email:str=Field(max_length=120); password:str=Field(max_length=128)
class Register(Login): name:str=Field(min_length=1,max_length=80); password:str=Field(min_length=8,max_length=128)
class Club(BaseModel): name:str=Field(min_length=1,max_length=100); chat:str=Field(default='',max_length=500)
class Join(BaseModel): invite:str=Field(min_length=1,max_length=80)
class Book(BaseModel): title:str=Field(min_length=1,max_length=150); author:str=Field(min_length=1,max_length=120)
class Poll(BaseModel): title:str=Field(min_length=1,max_length=100); books:list[Book]=Field(min_length=2,max_length=6)
class Choice(BaseModel): book:str
class Meeting(BaseModel): date:str=Field(min_length=1,max_length=40); place:str=Field(min_length=1,max_length=160)
class Review(BaseModel): body:str=Field(min_length=1,max_length=3000); photo:str=Field(default='',max_length=700000); publish:bool=True

@router.post('/login')
def login(x:Login):
    with db() as d: u=d.one('SELECT * FROM bc_users WHERE email=?',x.email.strip().lower())
    if not u or not hmac.compare_digest(u['password'],pw_hash(x.password,u['password'].split(':')[0])): fail(401,'Неверный email или пароль')
    return {'token':make_token(u['id']),'name':u['name']}
@router.post('/register',status_code=201)
def register(x:Register):
    email=x.email.strip().lower(); name=x.name.strip()
    if '@' not in email or not name: fail(422,'Введите имя и email')
    u=uid()
    with db(True) as d:
        if not d.q('INSERT INTO bc_users VALUES (?,?,?,?) ON CONFLICT(email) DO NOTHING',u,name,email,pw_hash(x.password)).rowcount: fail(409,'Email уже занят')
    return {'token':make_token(u),'name':name}
@router.get('/me')
def me(u=Depends(auth)):
    with db() as d:
        row=d.one('SELECT id,name,email FROM bc_users WHERE id=?',u)
        if not row: fail(401,'Аккаунт не найден')
        return row
@router.get('/clubs')
def clubs(u=Depends(auth)):
    with db() as d: return d.all('SELECT c.*,m.role FROM bc_clubs c JOIN bc_members m ON m.club=c.id WHERE m.usr=? ORDER BY c.name',u)
@router.post('/clubs',status_code=201)
def create_club(x:Club,u=Depends(auth)):
    c=uid(); name=x.name.strip()
    if not name or (x.chat and not x.chat.startswith('https://')): fail(422,'Название обязательно; ссылка должна начинаться с https://')
    with db(True) as d:
        d.q('INSERT INTO bc_clubs VALUES (?,?,?,?)',c,name,secrets.token_hex(5).upper(),x.chat)
        d.q('INSERT INTO bc_members VALUES (?,?,?)',c,u,'organizer')
    return {'id':c}
@router.post('/join')
def join(x:Join,u=Depends(auth)):
    with db(True) as d:
        c=d.one('SELECT id FROM bc_clubs WHERE invite=?',x.invite.strip().upper())
        if not c: fail(404,'Код приглашения не найден')
        d.q('INSERT INTO bc_members VALUES (?,?,?) ON CONFLICT DO NOTHING',c['id'],u,'member')
        return c
@router.get('/clubs/{c}')
def club(c:str,u=Depends(auth)):
    with db() as d:
        role=member(d,c,u); data=d.one('SELECT * FROM bc_clubs WHERE id=?',c); data['role']=role
        data['polls']=d.all('''SELECT p.*,b.title AS book_title,b.author AS book_author,m.date,m.place FROM bc_polls p LEFT JOIN bc_books b ON b.id=p.winner LEFT JOIN bc_meetings m ON m.poll=p.id WHERE p.club=? ORDER BY p.status DESC,p.title,p.id''',c)
        for p in data['polls']:
            p['options']=options(d,p['id']); v=d.one('SELECT book FROM bc_votes WHERE poll=? AND usr=?',p['id'],u); p['my_vote']=v['book'] if v else None
        data['reviews']=d.all('''SELECT r.id,r.body,r.photo,b.title,b.author,u.name FROM bc_publications p JOIN bc_reviews r ON r.id=p.review JOIN bc_books b ON b.id=r.book JOIN bc_users u ON u.id=r.usr WHERE p.club=? ORDER BY b.title,u.name''',c)
        return data
@router.post('/clubs/{c}/polls',status_code=201)
def create_poll(c:str,x:Poll,u=Depends(auth)):
    p=uid()
    with db(True) as d:
        member(d,c,u,True)
        if not x.title.strip(): fail(422,'Введите название голосования')
        ids=[book_id(d,b.title,b.author) for b in x.books]
        if len(set(ids))!=len(ids): fail(422,'Варианты должны отличаться')
        d.q('INSERT INTO bc_polls VALUES (?,?,?,?,?)',p,c,x.title.strip(),'open',None)
        for b in ids: d.q('INSERT INTO bc_options VALUES (?,?)',p,b)
    return {'id':p}
@router.post('/polls/{p}/vote')
def vote(p:str,x:Choice,u=Depends(auth)):
    with db(True) as d:
        row=poll(d,p,u,lock=True)
        if row['status']!='open': fail(409,'Голосование закрыто')
        if not d.one('SELECT book FROM bc_options WHERE poll=? AND book=?',p,x.book): fail(422,'Нет такого варианта')
        added=d.q('INSERT INTO bc_votes VALUES (?,?,?) ON CONFLICT(poll,usr) DO NOTHING',p,u,x.book).rowcount
        v=d.one('SELECT book FROM bc_votes WHERE poll=? AND usr=?',p,u)
        return {'status':'accepted' if added else 'already','book':v['book']}
@router.post('/polls/{p}/close')
def close(p:str,x:Choice,u=Depends(auth)):
    with db(True) as d:
        row=poll(d,p,u,True,True)
        if row['status']!='open': fail(409,'Голосование уже закрыто')
        opts=options(d,p); high=max(o['votes'] for o in opts)
        if high==0: fail(409,'Нет голосов')
        if x.book not in [o['id'] for o in opts if o['votes']==high]: fail(422,'Выберите вариант с максимальным числом голосов')
        d.q("UPDATE bc_polls SET status='closed',winner=? WHERE id=?",x.book,p)
        return {'winner':x.book}
@router.put('/polls/{p}/meeting')
def meeting(p:str,x:Meeting,u=Depends(auth)):
    try:
        dt=datetime.fromisoformat(x.date)
        if dt.tzinfo is None: raise ValueError()
        date=dt.astimezone(timezone.utc).isoformat()
    except ValueError: fail(422,'Дата должна содержать часовой пояс')
    if not x.place.strip(): fail(422,'Введите место')
    with db(True) as d:
        row=poll(d,p,u,True,True)
        if row['status']!='closed': fail(409,'Сначала завершите голосование')
        d.q('INSERT INTO bc_meetings VALUES (?,?,?) ON CONFLICT(poll) DO UPDATE SET date=excluded.date,place=excluded.place',p,date,x.place.strip())
    return {'date':date,'place':x.place.strip()}
def validate_photo(photo):
    if not photo:return
    try:
        prefix,data=photo.split(',',1); raw=base64.b64decode(data,validate=True)
        if len(raw)>512*1024 or not ((prefix=='data:image/png;base64' and raw.startswith(b'\x89PNG\r\n\x1a\n')) or (prefix=='data:image/jpeg;base64' and raw.startswith(b'\xff\xd8\xff')) or (prefix=='data:image/webp;base64' and raw[:4]==b'RIFF' and raw[8:12]==b'WEBP')): raise ValueError()
    except ValueError: fail(422,'Фото: PNG/JPEG/WebP до 512 КБ')
@router.put('/polls/{p}/review')
def review(p:str,x:Review,u=Depends(auth)):
    validate_photo(x.photo)
    if not x.body.strip(): fail(422,'Введите текст рецензии')
    with db(True) as d:
        row=poll(d,p,u)
        if row['status']!='closed' or not d.one('SELECT poll FROM bc_meetings WHERE poll=?',p): fail(409,'Сначала назначьте встречу')
        d.q('INSERT INTO bc_reviews VALUES (?,?,?,?,?) ON CONFLICT(usr,book) DO UPDATE SET body=excluded.body,photo=excluded.photo',uid(),u,row['winner'],x.body.strip(),x.photo)
        r=d.one('SELECT id FROM bc_reviews WHERE usr=? AND book=?',u,row['winner'])['id']
        if x.publish: d.q('INSERT INTO bc_publications VALUES (?,?) ON CONFLICT DO NOTHING',r,row['club'])
        else: d.q('DELETE FROM bc_publications WHERE review=? AND club=?',r,row['club'])
        return {'id':r,'published':x.publish}
@router.get('/tracker')
def tracker(u=Depends(auth)):
    with db() as d:
        rows=d.all('SELECT r.id,r.body,r.photo,b.title,b.author FROM bc_reviews r JOIN bc_books b ON b.id=r.book WHERE r.usr=? ORDER BY b.title',u)
        for r in rows:r['clubs']=d.all('SELECT c.name,c.id FROM bc_publications p JOIN bc_clubs c ON c.id=p.club WHERE p.review=? ORDER BY c.name',r['id'])
        return rows
@router.get('/health')
def health():
    with db() as d:d.q('SELECT 1')
    return {'status':'ok','database':'postgresql' if DSN else 'sqlite'}

@asynccontextmanager
async def lifespan(app):
    init_db(); yield
app=FastAPI(title='Book Club Prototype',lifespan=lifespan)
app.include_router(router)
@app.get('/',include_in_schema=False)
def index(): return FileResponse(UI,headers={'Cache-Control':'no-store'})
@app.get('/health',include_in_schema=False)
def health_root(): return health()
