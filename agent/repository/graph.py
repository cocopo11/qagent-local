"""정적 이름 연결과 변경 영향 후보. 호출 대상은 일치할 때도 추정이다."""
from collections import defaultdict, deque
import json


def absolute_module(path, module, edge):
    if not edge['level']:
        return edge['module']
    package = module.split('.')
    if not path.endswith(('__init__.py', '__init__.pyi')):
        package = package[:-1]
    if edge['level'] > len(package):
        return ''
    return '.'.join(filter(None, package[:len(package)-edge['level']+1]+[edge['module']]))


def relink(db, changed):
    """변경 파일과 이전 대상, 새로 해석될 수 있는 import의 파일만 다시 연결한다."""
    if not changed:
        return 0
    affected = set(changed)
    for path, module in changed.items():
        affected.update(r[0] for r in db.execute('SELECT DISTINCT path FROM edges WHERE target_path=?', (path,)))
        if module:
            affected.update(r[0] for r in db.execute(
                """SELECT DISTINCT path FROM edges WHERE (kind='import' AND base=?) OR target=?
                   OR (target>=? AND target<?)""", (module, module, module+'.', module+'/')))

    definitions = defaultdict(list)
    modules = defaultdict(list)
    for row in db.execute('SELECT qualified,id,path FROM symbols'):
        definitions[row['qualified']].append((row['id'], row['path']))
    for path, module in db.execute('SELECT path,module FROM files WHERE module IS NOT NULL'):
        modules[module].append(path)

    bases = defaultdict(list)
    for name, detail in db.execute("SELECT qualified,detail FROM symbols WHERE kind='class'"):
        bases[name] = json.loads(detail)['bases']

    def resolve(path, module):
        scopes = {s['id']: s for s in db.execute('SELECT * FROM symbols WHERE path=?', (path,))}
        aliases = defaultdict(dict)
        details = {k:json.loads(v["detail"]) for k,v in scopes.items()}
        params = {k: {p['name'] for p in json.loads(v['detail']).get('parameters', [])}
                  for k, v in scopes.items()}
        rows = db.execute('SELECT * FROM edges WHERE path=? ORDER BY line,col', (path,)).fetchall()
        imports = {}
        for e in rows:
            if e['kind'] != 'import':
                continue
            base = absolute_module(path, module, e)
            target = '.'.join(filter(None, (base, e['member']))) if base else ''
            imports[e['id']] = (base, target)
            # import a.b는 a를 바인딩하고 import a.b as b는 a.b를 바인딩한다.
            binding = target
            if not e['member'] and e['alias'] == base.partition('.')[0]:
                binding = e['alias']
            aliases[e['owner']][e['alias']] = (binding, base)

        def lookup(e):
            if e['kind'] == 'import':
                return imports[e['id']]
            head, dot, tail = e['name'].partition('.')
            owner = e['owner']
            while owner:
                s = scopes[owner]
                detail = details[owner]
                parent = s['parent']
                if s['kind']=='class' and (owner != e['owner'] or e['kind']=='inherit'):
                    owner = parent
                    continue
                if head in detail.get('assigned',[]) and (e['kind']=='call' or dot):
                    return '', ''
                if head in detail.get('globals',[]) and parent:
                    owner = next(k for k,v in scopes.items() if not v['parent'])
                    continue
                if head in detail.get('nonlocals',[]):
                    owner = parent
                    continue
                if head in params[owner]:
                    if (dot and s['kind']=='method' and detail['method_type']!='staticmethod'
                            and detail['parameters'][0]['name']==head):
                        cls = scopes[parent]['qualified']
                        visited = set()
                        while cls not in visited:
                            visited.add(cls)
                            if cls+'.'+tail in definitions:
                                return module, cls+'.'+tail
                            if len(bases[cls])!=1:
                                break
                            base = bases[cls][0]
                            cls = aliases[scopes[parent]['parent']].get(base,(module+'.'+base,))[0]
                    return '', ''
                if head in aliases[owner]:
                    binding, base = aliases[owner][head]
                    return base, binding + dot + tail if binding else ''
                candidate = s['qualified']+'.'+e['name']
                if candidate in definitions:
                    return module, candidate
                owner = parent
            return '', ''

        for e in rows:
            base, target = lookup(e)
            candidates = definitions.get(target, ())
            symbol, dest = candidates[0] if len(candidates) == 1 else (None, None)
            if not dest and e['kind'] == 'import':
                paths = modules.get(target) or modules.get(base, ())
                dest = paths[0] if len(paths) == 1 else None
            if dest:
                origin = '내부'
            elif base and base not in modules and not e['level']:
                origin = '외부 후보'
            else:
                origin = '미해결'
            confidence = '미확인' if not dest else '추정'
            if e['kind'] == 'import' and dest and len(candidates) <= 1:
                confidence = '정적 일치'
            reason = ('복수 정의' if len(candidates)>1 else '인자·재할당 또는 정적 대상 미확인' if not dest
                      else '상대 import' if e['level'] else 'import 경로 일치' if e['kind']=='import'
                      else '수신 객체·상속 탐색' if e['name'].startswith(('self.','cls.'))
                      else '가져온 이름 연결' if base!=module else '렉시컬 범위 탐색')
            yield base, target, symbol, dest, origin, confidence, reason, e['id']

    count = 0
    for path in sorted(affected):
        row = db.execute('SELECT module FROM files WHERE path=?', (path,)).fetchone()
        if row and row[0]:
            db.executemany('''UPDATE edges SET base=?,target=?,target_id=?,target_path=?,
                              origin=?,confidence=?,reason=? WHERE id=?''', resolve(path, row[0]))
            count += 1
    return count


EDGE_FIELDS = '''SELECT e.path,e.line,e.col,e.end,s.qualified AS caller,e.owner,e.kind,e.name,
                 e.alias,e.base,e.target,e.target_id,e.target_path,e.origin,e.confidence,e.reason
                 FROM edges e JOIN symbols s ON s.id=e.owner'''


def references(db, query, kind=None, limit=50):
    """정규화 이름이나 ID를 지정하면 동명 정의의 참조를 섞지 않는다."""
    sql = EDGE_FIELDS + ''' WHERE (e.target_id IN (SELECT id FROM symbols WHERE name=? OR qualified=? OR id=?)
             OR e.target=? OR e.base=? OR e.target_path=? OR e.name=?
             OR (e.target_id IS NULL AND substr(e.name,-length(?)-1)='.'||?))'''
    params = [query]*9
    if kind:
        sql += ' AND e.kind=?'
        params.append(kind)
    sql += ' ORDER BY (e.target_id IS NULL),e.path,e.line,e.col LIMIT ?'
    return [dict(row) for row in db.execute(sql, (*params, limit))]


def dependencies(db, query, limit=100):
    outgoing = [dict(r) for r in db.execute(EDGE_FIELDS+'''
        WHERE (e.path=? OR e.path IN (SELECT path FROM files WHERE module=?)
               OR s.name=? OR s.qualified=? OR s.id=?)
          AND e.kind!='reference' ORDER BY e.path,e.line,e.col LIMIT ?''', (*[query]*5, limit))]
    return dict(outgoing=outgoing, incoming=references(db, query, limit=limit), cycles=cycles(db))


def cycles(db):
    """반복 DFS로 긴 import 사슬의 재귀 한도를 피한다. 모든 단순 순환을 열거하지 않는다."""
    links = defaultdict(set)
    for a, b in db.execute("""SELECT path,target_path FROM edges WHERE kind='import'
                            AND target_path IS NOT NULL AND path!=target_path"""):
        links[a].add(b)
    found, done = [], set()
    for root in sorted(links):
        if root in done:
            continue
        active = {}
        stack = [(root, False)]
        while stack:
            node, leave = stack.pop()
            if leave:
                done.add(node)
                del active[node]
            elif node in active:
                found.append(list(active)[active[node]:]+[node])
                if len(found) == 100:
                    return found
            elif node not in done:
                active[node] = len(active)
                stack.append((node, True))
                stack.extend((dest, False) for dest in sorted(links.get(node, ()), reverse=True))
    return found


def impact(db, query, limit=100):
    starts = {r[0] for r in db.execute('''SELECT path FROM symbols WHERE id=? OR name=? OR qualified=?
                                      UNION SELECT path FROM files WHERE path=? OR module=?''', [query]*5)}
    queue = deque((p, 0) for p in sorted(starts))
    visited = set(starts)
    candidates = []
    while queue and len(candidates) < limit:
        path, depth = queue.popleft()
        sql = '''SELECT DISTINCT e.path,f.test,e.kind FROM edges e JOIN files f ON e.path=f.path
                 WHERE target_path=? ORDER BY f.test DESC,e.path,e.kind'''
        for source, test, kind in db.execute(sql, (path,)):
            if source in visited:
                continue
            visited.add(source)
            queue.append((source, depth+1))
            candidates.append(dict(path=source, via=path, depth=depth+1, test=bool(test), kind=kind))
            if len(candidates) == limit:
                break
    return dict(definitions=sorted(starts), callers=references(db, query, 'call', limit),
                candidates=candidates, confidence='파일 단위 역참조에 따른 추정')
