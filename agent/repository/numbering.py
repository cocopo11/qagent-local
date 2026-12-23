"""원본에서 발췌한 행만 요청 단위의 근거 목록으로 만든다."""
import ast
import re
from collections import defaultdict


def facts(source,visible):
    try:
        tree=ast.parse(source)
    except (SyntaxError,ValueError,RecursionError):
        return {}
    result=defaultdict(list)
    for node in ast.walk(tree):
        line=getattr(node,'lineno',None)
        if line not in visible:
            continue
        if isinstance(node,(ast.FunctionDef,ast.AsyncFunctionDef,ast.ClassDef)):
            result[line].append(('선언',node.name))
        elif isinstance(node,ast.ExceptHandler):
            result[line].append(('예외 처리',ast.unparse(node.type) if node.type else '*'))
        elif isinstance(node,ast.Return):
            result[line].append(('반환','return'))
        elif isinstance(node,(ast.If,ast.Match)):
            result[line].append(('분기','if' if isinstance(node,ast.If) else 'match'))
        elif isinstance(node,ast.Call):
            result[line].append(('호출',ast.unparse(node.func)))
        elif isinstance(node,ast.Raise) and node.exc:
            result[line].append(('예외 발생',ast.unparse(node.exc).split('(')[0]))
        elif isinstance(node,(ast.Assign,ast.AnnAssign,ast.AugAssign)):
            for target in node.targets if isinstance(node,ast.Assign) else [node.target]:
                result[line].append(('할당',ast.unparse(target)))
    for n in ast.walk(tree):
        if isinstance(n,(ast.Module,ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)) and ast.get_docstring(n) is not None:
            for i in range(n.body[0].lineno,n.body[0].end_lineno+1):
                if i in visible:
                    result[i].append(('문서',getattr(n,'name','module')))
    return dict(result)


class Book:
    def __init__(self):
        self.keys={}
        self.lines={}
        self.facts={}
        self.paths=set()
        self.blocks=[]

    def include(self,path,version,body,rows=None):
        key=(path,version)
        code=body.splitlines(True)
        fid=self.keys.setdefault(key,f'F{len(self.keys)+1:02d}')
        self.paths.add(path)
        lines=self.lines.setdefault(fid,{})
        for row in rows if rows is not None else [dict(start=1,end=len(code))]:
            start,end=row['start'],row['end']
            side={'new':'+','old':'-'}.get(row.get('side'),'')
            block=[f'[{fid}] [{path}@{version}]']
            if not start:
                block.append('파일 정보 '+row.get('change','')+' '+(row.get('old_path') or path)+' → '+path)
            else:
                for i in range(start,end+1):
                    raw=code[i-1]
                    partial=row.get('partial')
                    if partial:
                        raw=raw[row['column']:row['end_column']]
                    else:
                        if i in lines and not side:
                            continue
                        lines[i]=raw.rstrip('\r\n')
                    if partial:
                        block.append(f"열[{row['column']},{row['end_column']})")
                    block.append(f"L{i}{' 부분' if partial else ''} | {side}"+raw.rstrip('\r\n'))
            if len(block)>1:
                self.blocks.append('\n'.join(block))
        if path.endswith('.py'):
            self.facts[fid]=facts(body,lines)

    def render(self):
        return '\n\n'.join(self.blocks)

    def resolve(self,ref,quote='',line=None,symbol='',kind=''):
        # 경로·버전·행과 코드를 각각 검사한다.
        pair=next((k for k,v in self.keys.items() if v==ref),None)
        if not pair and '@' in ref:
            pair=tuple(ref.rsplit('@',1))
        if not pair:
            matches=[k for k in self.keys if k[0]==ref]
            if len(matches)==1:
                pair=matches[0]
        fid=self.keys.get(pair)
        path,version=pair or (ref,None)
        lines=self.lines.get(fid,{})
        rows=[line] if line is not None and line in lines else [] if line is not None else list(lines)
        verdict=dict(path=path,version=version,path_known=path in self.paths,version_given=bool(fid),
                     line_given=line in lines if line is not None else None,semantic='미검증',
                     quote_match=None,symbol_match=None,location=None)
        if quote:
            if not quote.strip():
                verdict['quote_match']=False
                return verdict
            rows=[i for i in rows if lines[i].strip()==quote.strip()]
            verdict['quote_match']=bool(rows)
        if symbol:
            rows=[i for i in rows if any(name==symbol and (not kind or k==kind)
                  for k,name in self.facts.get(fid,{}).get(i,[]))]
            verdict['symbol_match']=bool(rows)
        if len(rows)==1 and (quote or symbol or line is not None):
            i=rows[0]
            verdict.update(line_given=True,location=f'[{path}@{version} L{i}]',line=i,
                           facts=self.facts.get(fid,{}).get(i,[]))
        return verdict

    def selections(self,answer):
        # 인용을 위한 짧은 별도 문법. 모호한 조각은 자동 보정하지 않는다.
        answer=re.sub(r'```.*?(?:```|\Z)','',answer,flags=re.S)
        for m in re.finditer(r'\[(F\d+)(?::L(\d{1,8}))?\|([^\n]+?)\](?=\s|$|[.,，。])',answer):
            yield self.resolve(m[1],m[3],int(m[2]) if m[2] else None)


def number(result,source,count):
    book=Book()
    by_version=defaultdict(list)
    for path,rows in result['files'].items():
        for row in rows:
            by_version[path,row.get('version','WORKTREE')].append(row)
    for (path,v),rows in by_version.items():
        body=source(path,v) if any(r['start'] for r in rows) else ''
        book.include(path,v,body,rows)
    raw=result['preview']
    preview=book.render()
    result.update(preview=preview,book=book,code_tokens=count(preview),
                  numbering_delta=count(preview)-count(raw))
    result['total']=result['code_tokens']+sum(result['reserved'].values())
    if result['total']>result['budget']:
        raise ValueError('행 번호 포함 예산 초과. 출력 예약을 줄이세요.')
    return result


def purposes(question):
    rules={'예외 발생':'raise|예외.*발생|발생.*예외|예외.*던|오류.*발생',
           '예외 처리':'except|예외.*처리','문서':'docstring|문서','반환':'return|반환',
           '할당':'상수|상한|할당|변수|용량','선언':'정의|선언','호출':'호출','분기':'분기|조건문|match'}
    return [k for k,pattern in rules.items() if re.search(pattern,question,re.I)]


def candidates(book,question):
    kinds=purposes(question)
    rows={}
    for fid,group in book.facts.items():
        for line,facts_here in group.items():
            for kind,symbol in facts_here:
                if kind in kinds:
                    rows[f'E{len(rows)+1}']=dict(file=fid,line=line,kind=kind,symbol=symbol,
                                                  code=book.lines[fid][line].strip())
    return rows


def selected(book,rows,keys):
    result=[]
    for key in keys:
        if not isinstance(key,str) or key not in rows:
            continue
        row=rows[key]
        result.append(book.resolve(row['file'],row['code'],row['line'],row['symbol'],row['kind']))
    return result
