"""Explicit, attributed regional maxima of two providers' latest weekly releases."""
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path

import requests

KB_API = 'https://data-api.kbland.kr/bfmstat/weekMnthlyHuseTrnd/prcIndxInxrdcRt'
KB_PAGE = 'https://data.kbland.kr/kbstats/wmh?tIdx=HT02&tsIdx=weekAptSalePriceInxInc'
MODE = 'regional_max_latest'
# 1200000000 includes the former Gwangju districts AND Jeonnam cities/counties.
# Verified using the same KB endpoint's 지역코드=1200000000 response.
KB_CODES = dict(zip(('전국','서울특별시','경기도','인천광역시','부산광역시','대구광역시',
    '전남광주통합특별시','대전광역시','울산광역시','세종특별자치시','경상남도',
    '경상북도','전북도','충청남도','충청북도','강원도','제주특별자치도'),
    ('0000000000','1100000000','4100000000','2800000000','2600000000','2700000000',
     '1200000000','3000000000','3100000000','3600000000','4800000000','4700000000',
     '5200000000','4400000000','4300000000','5100000000','5000000000')))
KB_NAMES = dict(zip(KB_CODES,('전국','서울','경기','인천','부산','대구','광주','대전','울산',
    '세종','경남','경북','전북','충남','충북','강원','제주')))


def number(value):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value,(str,int,float,Decimal)):
        raise ValueError('invalid weekly number')
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError('invalid weekly number') from exc
    if not result.is_finite() or abs(result)>100:
        raise ValueError('invalid weekly number')
    return result


def parse_kb(payload):
    if str(payload.get('dataHeader',{}).get('resultCode'))!='10000':
        raise ValueError('KB request rejected')
    data=payload['dataBody']['data']
    dates=data['날짜리스트']
    if not isinstance(dates,list) or len(dates)<2 or dates!=sorted(set(dates)):
        raise ValueError('KB dates missing/duplicated')
    periods=[]
    for value in dates:
        if not isinstance(value,str) or len(value)!=8 or not value.isdigit():
            raise ValueError('KB date format')
        day=datetime.strptime(value,'%Y%m%d').date()
        if day.weekday()!=0:
            raise ValueError('KB source is not weekly Monday data')
        periods.append(day)
    if periods[-1]-periods[-2]!=timedelta(days=7) or data['업데이트일자']!=dates[-1]:
        raise ValueError('KB source period mismatch')
    rows={}
    wanted={code:region for region,code in KB_CODES.items()}
    for row in data['데이터리스트']:
        code=str(row['지역코드'])
        if code not in wanted:
            continue
        name=wanted[code]
        if name in rows or row['지역명']!=KB_NAMES[name] or len(row['dataList'])!=len(dates):
            raise ValueError('KB region/date identity mismatch')
        values=[number(v) for v in row['dataList'][-2:]]
        if any(v is None for v in values):
            raise ValueError('KB incomplete weekly series')
        rows[name]=str(values[-1])
    if set(rows)!=set(KB_CODES):
        raise ValueError('KB region coverage incomplete')
    return periods[-1].isoformat(),periods[-2].isoformat(),rows


def fetch_kb(now,session=requests):
    def query(code):
        params={'기간':'2','매매전세코드':code,'매물종별구분':'01',
            '월간주간구분코드':'02','type':'false','메뉴코드':'1'}
        response=session.get(KB_API,params=params,headers={'User-Agent':'Mozilla/5.0',
            'osType':'HUB','Referer':'https://data.kbland.kr/'},timeout=25)
        response.raise_for_status()
        return parse_kb(response.json())
    with ThreadPoolExecutor(max_workers=2) as pool:
        sale,rent=list(pool.map(query,('01','02')))
    if sale[:2]!=rent[:2]:
        raise ValueError('KB sale/rent release dates differ')
    from neonet_trend import REGIONS
    return dict(id='kb',sourceUrl=KB_API,sourcePage=KB_PAGE,checkedAtKst=now.isoformat(),
        sourceDate=sale[0],previousDate=sale[1],
        data={'national':{'sale':sale[2]['전국'],'jeonse':rent[2]['전국']},
            'regions':[dict(region=r,sale=sale[2][r],jeonse=rent[2][r])
                       for r in REGIONS if r!='신도시']})


def validate_provider(provider,now):
    from neonet_trend import URL,REGIONS
    ident=provider['id']
    if ident not in ('kb','neonet') or provider['sourceUrl']!=(KB_API if ident=='kb' else URL):
        raise ValueError('weekly provider identity')
    checked=datetime.fromisoformat(provider['checkedAtKst'])
    if checked.tzinfo is None or not timedelta(0)<=now-checked<=timedelta(days=8):
        raise ValueError('weekly check stale/future')
    if ident=='kb':
        day=date.fromisoformat(provider['sourceDate'])
        previous=date.fromisoformat(provider['previousDate'])
        if day.weekday()!=0 or day-previous!=timedelta(days=7) or not 0<=(now.date()-day).days<=14:
            raise ValueError('KB release stale/future')
    elif provider.get('sourceDate') is not None:
        raise ValueError('Neonet exact reference date is not provided by this source')
    data=provider['data']
    expected=[r for r in REGIONS if ident!='kb' or r!='신도시']
    if [r['region'] for r in data['regions']]!=expected:
        raise ValueError('weekly provider region coverage')
    for row in [data['national'],*data['regions']]:
        for key in ('sale','jeonse'):
            value=number(row[key])
            if ident=='kb' and value is None:
                raise ValueError('KB value missing')
    if ident=='neonet':
        for key in ('salePrice','jeonsePrice'):
            value=data['national'][key]
            if type(value) is not int or value<=0:
                raise ValueError('Neonet unit price invalid')


def choose(candidates):
    candidates=[(ident,number(value)) for ident,value in candidates if value is not None]
    if not candidates:
        return dict(value=None,providers=[],comparison='unavailable')
    best=max(value for _,value in candidates)
    return dict(value=str(best),providers=[ident for ident,value in candidates if value==best],
        comparison='compared' if len(candidates)==2 else 'single_source')


def compose(providers,now,failed=()):
    from neonet_trend import REGIONS,URL
    if not providers or len({p['id'] for p in providers})!=len(providers):
        raise ValueError('no valid or duplicate weekly providers')
    for p in providers:
        validate_provider(p,now)
    def row(region):
        result={'region':region} if region else {}
        for key in ('sale','jeonse'):
            candidates=[]
            for p in providers:
                data=p['data']
                item=next((r for r in data['regions'] if r['region']==region),None) if region else data['national']
                if item is not None:
                    candidates.append((p['id'],item[key]))
            choice=choose(candidates)
            result[key]=choice['value']
            result[key+'Selection']=choice
        return result
    data={'national':row(None),'regions':[row(r) for r in REGIONS]}
    bank=next((p for p in providers if p['id']=='neonet'),None)
    if bank:
        data['national'].update({key:bank['data']['national'][key] for key in ('salePrice','jeonsePrice')})
    return dict(schemaVersion=1,sourceUrl=URL,mode=MODE,
        checkedAtKst=max((p['checkedAtKst'] for p in providers),key=datetime.fromisoformat),providers=providers,
        failedProviders=list(failed),data=data)


def display(value):
    amount=number(value)
    if amount is None:
        return '미확인'
    if amount==0:
        return '변동 없음'
    if abs(amount)<Decimal('0.005'):
        return ('상승' if amount>0 else '하락')+' 0.01% 미만'
    return f'{amount.quantize(Decimal("0.01"),rounding=ROUND_HALF_UP):+.2f}%'


def format_digest(snapshot,now=None):
    from neonet_trend import KST,LABELS,REGIONS,URL
    now=now or datetime.now(KST)
    canonical=compose(snapshot['providers'],now,snapshot.get('failedProviders',()))
    if (type(snapshot.get('schemaVersion')) is not int or snapshot['schemaVersion']!=1
            or snapshot.get('sourceUrl')!=URL or snapshot.get('mode')!=MODE
            or snapshot.get('data')!=canonical['data']
            or snapshot.get('checkedAtKst')!=canonical['checkedAtKst']):
        raise ValueError('selected weekly data differs from provider evidence')
    providers={p['id']:p for p in snapshot['providers']}
    names={'kb':'KB','neonet':'뱅크'}
    def tagged(row,key):
        choice=row[key+'Selection']
        tag='/'.join(names[p] for p in choice['providers'])
        if choice['comparison']=='single_source':
            tag+='·단독'
        return display(choice['value'])+(f' [{tag}]' if tag else '')
    lines=['📈 부동산 주간 시세동향','지역별 매매·전세 각각 KB·부동산뱅크 중 높은 값 선택',
        '각 기관 최신 조회값 비교 · 동일 기준주차 비교가 아닙니다.']
    for ident in ('kb','neonet'):
        p=providers.get(ident)
        if p:
            checked=datetime.fromisoformat(p['checkedAtKst']).strftime('%m/%d %H:%M')
            basis=p['sourceDate'] if ident=='kb' else '기준일 미공개'
            lines.append(f"{names[ident]}: {basis} · 조회 {checked} KST")
        else:
            lines.append(f'{names[ident]}: 자료 미확보 · 비교 제외')
    if snapshot.get('failedProviders'):
        lines.append('갱신 실패: '+', '.join(names[p] for p in snapshot['failedProviders'])+' · 유효한 최근 자료만 사용')
    lines+=['단독: 한 기관에서만 확인된 값 · 미확인 값을 0으로 계산하지 않습니다.',
        '', '🏠 전국 변동률 (전국 값끼리 별도 비교)', '',
        '매매가 '+tagged(snapshot['data']['national'],'sale'),
        '전세가 '+tagged(snapshot['data']['national'],'jeonse')]
    nation=snapshot['data']['national']
    if 'salePrice' in nation:
        lines+=['','전국 3.3㎡당 시세 [뱅크 단독 참고]',
            f"매매 {nation['salePrice']:,}만원 · 전세 {nation['jeonsePrice']:,}만원"]
    lines+=['',f'📌 선택값 기준 지역별 흐름 ({len(REGIONS)}개 구분)','']
    for key,label in (('sale','매매'),('jeonse','전세')):
        values=[number(r[key]) for r in snapshot['data']['regions']]
        lines.append(f'{label} 상승 {sum(v is not None and v>0 for v in values)} · 하락 {sum(v is not None and v<0 for v in values)} · 변동 없음 {sum(v==0 for v in values)} · 미확인 {sum(v is None for v in values)}')
    for key,title in (('sale','🏘️ 지역별 매매가 변동률'),('jeonse','🔑 지역별 전세가 변동률')):
        lines+=['',title,''];pair=[]
        for row in snapshot['data']['regions']:
            label=LABELS[row['region']];entry=label+'  '+tagged(row,key)
            if len(label)>6:
                if pair:lines.append('   '.join(pair));pair=[]
                lines.append(entry)
            else:
                pair.append(entry)
                if len(pair)==2:lines.append('   '.join(pair));pair=[]
        if pair:lines.append('   '.join(pair))
    lines+=['','KB는 주간 아파트 가격지수 변동률, 뱅크는 주간 아파트 시세 변동률입니다.',
        '한 기관의 통계나 전국 단일 지수로 해석하지 마세요. 신도시는 뱅크 단독 구분입니다.']
    return '\n'.join(lines)


def collect(*,now=None,path=None,session=requests):
    import neonet_trend as bank
    now=now or datetime.now(bank.KST);path=Path(path or bank.CACHE)
    old={}
    try:
        saved=json.loads(path.read_text(encoding='utf-8'))
        old={p['id']:p for p in saved['providers']} if saved.get('mode')==MODE else {
            'neonet':dict(id='neonet',sourceUrl=saved['sourceUrl'],sourceDate=None,
                          checkedAtKst=saved['checkedAtKst'],data=saved['data'])}
    except (OSError,ValueError,KeyError,TypeError):
        pass
    def fetch(ident):
        try:
            p=fetch_kb(now,session) if ident=='kb' else dict(id='neonet',sourceUrl=bank.URL,
                sourceDate=None,checkedAtKst=now.isoformat(),data=bank.fetch_snapshot(session))
            validate_provider(p,now)
            previous=old.get(ident)
            if ident=='kb' and previous and p['sourceDate']<previous.get('sourceDate',''):
                raise ValueError('KB source release downgrade')
            return p,False
        except (requests.RequestException,ValueError,KeyError,TypeError,AttributeError,InvalidOperation):
            previous=old.get(ident)
            try:
                validate_provider(previous,now)
                return previous,True
            except (ValueError,KeyError,TypeError,AttributeError,InvalidOperation):
                return None,True
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(fetch,('kb','neonet')))
    providers=[p for p,_ in results if p]
    failed=[ident for ident,(_,failure) in zip(('kb','neonet'),results) if failure]
    if providers:
        snapshot=compose(providers,now,failed)
        content=format_digest(snapshot,now)
        temp=path.with_name(path.name+'.tmp');temp.write_text(json.dumps(snapshot,ensure_ascii=False,indent=2)+'\n',encoding='utf-8');temp.replace(path)
    else:
        content='📈 부동산 주간 시세동향\n\n집계 대기 · KB·부동산뱅크 유효 원자료를 확인하지 못했습니다.'
    bank.publish(content,now)
    print('주간 시세: 지역별 높은 값 선택 · '+('비교 자료 확인' if len(providers)==2 else '일부 또는 전체 비교 자료 미확보'))
    return content


if __name__=='__main__':
    import argparse
    from neonet_trend import KST,URL,fetch_snapshot
    parser=argparse.ArgumentParser(description='Read-only verification of both weekly sources; no cache writes or sends')
    parser.add_argument('--check',action='store_true',required=True)
    parser.parse_args()
    now=datetime.now(KST)
    with ThreadPoolExecutor(max_workers=2) as pool:
        kb_future=pool.submit(fetch_kb,now)
        bank_future=pool.submit(fetch_snapshot)
        kb=kb_future.result()
        neo=dict(id='neonet',sourceUrl=URL,sourceDate=None,checkedAtKst=now.isoformat(),data=bank_future.result())
    snapshot=compose([kb,neo],now)
    format_digest(snapshot,now)
    print('PASS: both public weekly sources, scope, dates, regional selection and provenance')
    print('KB reference date: '+kb['sourceDate']+'; Neonet exact reference date: not provided')
