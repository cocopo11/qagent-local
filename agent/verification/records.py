"""운영 기록은 현재 세션에만 남긴다. 합성 후보 변환도 명시적으로 호출해야 한다."""
from copy import deepcopy
import json
import re
from math import isfinite
from agent.repository.explorer import SECRET,safe_relative
from .sandbox import digest

FIELDS={'schema':str,'synthetic':bool,'task':str,'request':str,'context':dict,
        'initial_response':str,'proposal':dict,'baseline':dict,'initial':dict,'attempts':list,
        'selected':str,'final':dict,'verified':bool,'reason':str,'model':dict,
        'environment':dict,'metrics':dict,'feedback':str,'events':list}



V2='qagent.synthetic.v2'


def require(condition):
    if not condition:
        raise ValueError('검증 자료 연결 또는 집계 불일치')


def sensitive(value):
    if isinstance(value,dict):return any(sensitive(k) or sensitive(v) for k,v in value.items())
    if isinstance(value,(list,tuple)):return any(map(sensitive,value))
    if not isinstance(value,str):return False
    return bool(SECRET.search(value) or re.search(
        r'/(?:home|mnt|Users)/|[A-Za-z]:\\|[\w.+-]+@[\w.-]+\.\w+|(?:^|\D)01[016789][- ]?\d{3,4}[- ]?\d{4}\b',value))


def evidence(record):
    keys=('baseline','initial','attempts','selected','final','verified','model','environment','reason','metrics')
    return digest([record.get(k,{} if k=='model' else None) for k in keys]+[record[k] for k in
                   ('proposal','snapshot','request_hash','original_hash','proposal_hash','ops_hash')])


def check_result(r):
    tests=r['tests']
    counts=r['counts']
    require(type(tests)==list and type(r['total'])==int and len(tests)==r['total'])
    require(set(counts)=={'pass','fail','error','skip'})
    by_name={}
    for item in tests:
        key,status=item['name'],item['status']
        require(type(key)==str and key and key not in by_name and status in counts)
        require(bool(item['issue'])==(status in ('fail','error')))
        by_name[key]=status
    for k,n in counts.items():
        require(type(n)==int and n==list(by_name.values()).count(k))
    require(re.fullmatch('[a-f0-9]{64}',r['snapshot']))
    if r['state']=='done':
        require(tests and not r.get('problems'))
    return by_name


def rebuild(context,ops):
    files={}
    for p in context:
        safe_relative(p)
        src=context[p]
        edge=len(src)+1
        group=[op for op in ops if op['path']==p]
        require(group)
        for op in sorted(group,key=lambda x:-x['start']):
            i,j=op['start'],op['end']
            require(0<=i<=j<=len(context[p]) and j<edge and src[i:j]==op['old'])
            src=src[:i]+op['new']+src[j:]
            edge=i+1
        files[p]=src
    require(set(context)=={op['path'] for op in ops})
    return files


def _validate(d):
    modern=d['schema']==V2
    require(modern or d['schema']=='qagent.synthetic.v1')
    require(set(d)==set(FIELDS)|({'binding'} if modern else set()))
    require(all(type(d[k])==typ for k,typ in FIELDS.items()) and d['synthetic'])
    raw=json.dumps(d,ensure_ascii=False,allow_nan=False)
    require(not sensitive(d) and not SECRET.search(raw) and not re.search(r'/(?:home|mnt|Users)/|[A-Za-z]:\\\\|[\w.+-]+@[\w.-]+\.\w+',raw))
    env=d['environment']
    require(env['engine'] and re.fullmatch('[a-f0-9]{64}',env['id']))
    if d['attempts'] or d['model']:
        require(d['model']['engine'] and d['model']['length']>0)
    for k in ('input','output','inference'):
        n=d['metrics'][k]
        require(type(n) in (float,int) and isfinite(n) and n>=0)
    ops=json.loads(d['initial_response'])
    require(rebuild(d['context'],ops)==d['proposal'])
    if modern:
        binding=d['binding']
        first=binding['label']
        require(set(binding)=={'label','proof'} and binding['proof']==evidence(dict(d,proposal=first,snapshot=d['baseline']['snapshot'],
            request_hash=digest(d['request']),original_hash=digest(d['context']),
            proposal_hash=digest(d['proposal']),ops_hash=digest(ops))))
    else:
        first=d['attempts'][0]['parent'] if d['attempts'] else d['selected']
    require(re.fullmatch(r'P\d+ v[1-9]\d*',first))
    base=check_result(d['baseline'])
    prev=d['initial']
    before=check_result(prev)
    if prev['state']=='done':
        require(set(base)<=set(before))
    chosen=first
    for i,row in enumerate(d['attempts'],1):
        require(row['number']==i<=3 and row['parent']==chosen and type(row['adopted'])==bool and 'analysis' in row)
        if 'result' not in row:
            require(not row['adopted'])
            continue
        result=row['result']
        names=check_result(result)
        if 'edits' in row:
            require(digest(row['edits'])==row['diff'] and digest(rebuild(d['context'],row['edits']))==row['hash'])
        k,n=chosen.split(' v')
        require(row['candidate']==f'{k} v{int(n)+1}')
        if result['state']=='done':
            require(set(before)<=set(names))
        if row['adopted']:
            bad=lambda x:{k for k,v in x.items() if v!='pass'}
            require(result['state']=='done' and set(names)==set(before) and not row['flags']
                    and 'skip' not in names.values() and bad(names)<bad(before))
            chosen,prev,before=row['candidate'],result,names
    require(chosen==d['selected'] and prev==d['final'])
    final=check_result(d['final'])
    if base:
        require(set(base)<=set(final))
    if d['verified']:
        require(all(d[k]['state']=='done' for k in ('baseline','initial','final')) and
                set(final)==set(base) and set(final.values())=={'pass'})
    return d


def validate(data):
    try:
        return _validate(data)
    except (KeyError,TypeError,ValueError,IndexError,OverflowError,RecursionError) as e:
        raise ValueError('후보 무결성 검증 실패') from e


def eligible(data):
    return validate(data)['schema']==V2 and data['verified'] and bool(data['model'].get('engine'))


def candidate(record,*,request,context,initial_response,proposal,feedback='',consent=False,synthetic=False):
    if consent is not True or synthetic is not True:
        raise PermissionError('명시적으로 선택한 합성 자료만 허용')
    require(record.get('proof')==evidence(record))
    data={k:deepcopy(record[k]) for k in FIELDS if k in record}
    data.update(schema=V2,synthetic=True,task=record['operation'],binding=dict(
                label=record['proposal'],proof=record['proof']),
                request=request,context=context,initial_response=initial_response,proposal=proposal,
                feedback=feedback,events=deepcopy(record.get('events',[])),model=record.get('model',{}))
    return validate(data)
