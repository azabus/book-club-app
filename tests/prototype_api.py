"""Repeatable end-to-end HTTP checks, run against a running prototype (SQLite or PostgreSQL)."""
import os, json, urllib.request, urllib.error, uuid, sys, base64
from datetime import datetime, timezone
BASE=os.getenv('BASE_URL','http://127.0.0.1:8080').rstrip('/')
TRACE=[]
CASE='setup'
def req(method,path,token=None,data=None,expect=200):
    h={'Content-Type':'application/json'}
    if token:h['Authorization']='Bearer '+token
    r=urllib.request.Request(BASE+path,data=json.dumps(data).encode() if data is not None else None,headers=h,method=method)
    try:
        with urllib.request.urlopen(r,timeout=30) as f: status=f.status; body=json.load(f)
    except urllib.error.HTTPError as e: status=e.code;body=json.load(e)
    TRACE.append({'case':CASE,'method':method,'path':path,'expected_status':expect,'actual_status':status,'result':str({k:v for k,v in body.items() if k!='token'})[:250] if isinstance(body,dict) else f'{len(body)} rows'})
    assert status==expect,(path,status,body)
    return body
def login(email):return req('POST','/api/login',data={'email':email,'password':'BookClub2026!'})['token']
def check(label,condition):
    TRACE.append({'case':CASE,'assertion':label,'pass':bool(condition)});assert condition,label

def run():
    global CASE
    health=req('GET','/health');a=login('anna@demo.test');m=login('maria@demo.test');o=login('olga@demo.test');suffix=uuid.uuid4().hex[:8]
    CASE='TC-01'
    c=req('POST','/api/clubs',a,{'name':'Тест '+suffix},201)['id'];invite=req('GET','/api/clubs/'+c,a)['invite'];req('POST','/api/join',m,{'invite':invite})
    title='Кармилла '+suffix; other='Дракула '+suffix
    p=req('POST','/api/clubs/'+c+'/polls',a,{'title':'Готика '+suffix,'books':[{'title':title,'author':'Ле Фаню'},{'title':other,'author':'Стокер'}]},201)['id']; opts=req('GET','/api/clubs/'+c,m)['polls'][0]['options']; b=next(x['id'] for x in opts if x['title']==title);b2=next(x['id'] for x in opts if x['title']==other)
    req('POST',f'/api/polls/{p}/vote',m,{'book':b});req('POST',f'/api/polls/{p}/vote',a,{'book':b});req('POST',f'/api/polls/{p}/close',a,{'book':b});req('PUT',f'/api/polls/{p}/meeting',a,{'date':'2026-12-05T15:00:00+03:00','place':'Библиотека А'})
    image='data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jR2sAAAAASUVORK5CYII='
    review=req('PUT',f'/api/polls/{p}/review',m,{'body':'Готическая атмосфера '+suffix,'photo':image,'publish':True})['id'];
    check('Рецензия и фото сохранены в трекере Марии',any(r['id']==review and r['photo']==image for r in req('GET','/api/tracker',m)));check('Та же запись видна Анне в клубе',any(r['id']==review for r in req('GET','/api/clubs/'+c,a)['reviews']));check('В трекере Анны чужой записи нет',all(r['id']!=review for r in req('GET','/api/tracker',a)));check('Встреча сохранена',req('GET','/api/clubs/'+c,m)['polls'][0]['place']=='Библиотека А')
    CASE='TC-02'
    c2=req('POST','/api/clubs',m,{'name':'Зима '+suffix},201)['id'];inv=req('GET','/api/clubs/'+c2,m)['invite'];req('POST','/api/join',a,{'invite':inv});req('POST','/api/join',o,{'invite':inv});p2=req('POST','/api/clubs/'+c2+'/polls',m,{'title':'Зима '+suffix,'books':[{'title':'Крампус '+suffix,'author':'Бром'},{'title':'Снеговик '+suffix,'author':'Несбё'}]},201)['id'];opts=req('GET','/api/clubs/'+c2,a)['polls'][0]['options'];w=next(x['id'] for x in opts if x['title'].startswith('Крампус'));lose=next(x['id'] for x in opts if x['id']!=w)
    CASE='TC-03'
    req('POST',f'/api/polls/{p2}/vote',a,{'book':w});dup=req('POST',f'/api/polls/{p2}/vote',a,{'book':lose});check('Повтор не изменил выбор',dup=={'status':'already','book':w});check('Ровно один голос',sum(x['votes'] for x in req('GET','/api/clubs/'+c2,a)['polls'][0]['options'])==1);req('POST',f'/api/polls/{p2}/close',a,{'book':w},403);req('POST',f'/api/polls/{p2}/close',m,{'book':lose},422)
    CASE='TC-02'
    req('POST',f'/api/polls/{p2}/vote',m,{'book':lose});req('POST',f'/api/polls/{p2}/vote',o,{'book':w});req('POST',f'/api/polls/{p2}/close',m,{'book':w});req('PUT',f'/api/polls/{p2}/meeting',m,{'date':'2026-12-12T13:00:00+03:00','place':'Кафе Б'});r2=req('PUT',f'/api/polls/{p2}/review',a,{'body':'Зимняя мифология '+suffix,'publish':True})['id'];check('Второй результат в другом аккаунте',any(r['id']==r2 for r in req('GET','/api/tracker',a)));check('Дата/место второго набора',req('GET','/api/clubs/'+c2,a)['polls'][0]['place']=='Кафе Б')
    CASE='TC-04'
    req('POST',f'/api/polls/{p2}/vote',o,{'book':lose},409);req('GET','/api/clubs/'+c,o,expect=403);req('GET','/api/tracker',expect=401)
    rprivate=req('PUT',f'/api/polls/{p2}/review',o,{'body':'Только для себя '+suffix,'publish':False})['id'];check('Личная рецензия в своём трекере',any(r['id']==rprivate for r in req('GET','/api/tracker',o)));check('Личная рецензия не видна клубу',all(r['id']!=rprivate for r in req('GET','/api/clubs/'+c2,m)['reviews']))
    CASE='TC-05'
    p3=req('POST','/api/clubs/'+c2+'/polls',m,{'title':'Общая книга '+suffix,'books':[{'title':title,'author':'Ле Фаню'},{'title':other,'author':'Стокер'}]},201)['id'];req('POST',f'/api/polls/{p3}/vote',m,{'book':b});req('POST',f'/api/polls/{p3}/close',m,{'book':b});req('PUT',f'/api/polls/{p3}/meeting',m,{'date':'2026-12-15T13:00:00+03:00','place':'Кафе В'});r3=req('PUT',f'/api/polls/{p3}/review',m,{'body':'Обновлено '+suffix,'publish':True})['id'];check('Одна рецензия на книгу, две связи',r3==review and any(r['id']==review and len(r['clubs'])==2 for r in req('GET','/api/tracker',m)));check('Оба клуба видят тот же ID',all(any(r['id']==review for r in req('GET','/api/clubs/'+cl,m)['reviews']) for cl in (c,c2)))
    CASE='TC-06'
    email='test-'+suffix+'@demo.test';new=req('POST','/api/register',data={'name':'Новый','email':email,'password':'StrongDemo42!'},expect=201)['token'];check('Новый аккаунт без клубов',req('GET','/api/clubs',new)==[]);req('POST','/api/join',new,{'invite':invite});check('История клуба после вступления',req('GET','/api/clubs/'+c,new)['polls'][0]['winner']==b)
    return health
if __name__=='__main__':
    status='pass';error=None;health={}
    try:health=run()
    except Exception as e:status='fail';error=repr(e)
    result={'status':status,'date':datetime.now(timezone.utc).isoformat(),'environment':health,'base':BASE,'error':error,'trace':TRACE};print(json.dumps(result,ensure_ascii=False,indent=2));sys.exit(status!='pass')
