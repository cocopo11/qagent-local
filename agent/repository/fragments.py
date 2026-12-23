"""원본 행과 열을 보존하면서 예산에 맞게 코드를 자른다."""
import ast
from .parser import module_name
from collections import defaultdict


def pieces(text, start, cap, count, prefix=''):
    """열은 개행 포함 유니코드 문자 기준 0부터, 끝 열은 미포함."""
    if cap<4:
        raise ValueError('코드 조각을 담을 예산이 부족합니다.')
    lines=text.splitlines(True)
    def item(lo,hi,a,b,body,partial=False):
        return dict(start=start+lo,end=start+hi,column=a,end_column=b,partial=partial,
                    text=body,rendered=''.join(prefix+x for x in body.splitlines(True)))
    i=0
    while i<len(lines):
        line=lines[i]
        if count(prefix+line)>cap:
            a=0
            while a<len(line):
                lo,hi=a,min(len(line),a+16*cap)+1
                while hi-lo>1:
                    mid=(lo+hi)//2
                    if count(prefix+line[a:mid])<=cap:
                        lo=mid
                    else:
                        hi=mid
                if lo==a:
                    raise ValueError('한 문자도 담을 수 없는 예산입니다.')
                yield item(i,i,a,lo,line[a:lo],True)
                a=lo
            i+=1
            continue
        lo,hi=i+1,min(len(lines),i+cap*8)+1
        while hi-lo>1:
            mid=(lo+hi)//2
            if count(''.join(prefix+x for x in lines[i:mid]))<=cap:
                lo=mid
            else:
                hi=mid
        yield item(i,lo-1,0,len(lines[lo-1]),''.join(lines[i:lo]))
        i=lo


def diff_parts(item,h,cap,count):
    parts=[]
    for side,key,sign in [('old','before','-'),('new','after','+')]:
        if not h[side+'_start']:
            continue
        for frag in pieces(h[side+'_code'],h[side+'_start'],cap,count,sign):
            frag.update(side=side,version=item[key],path=item.get('old_path',item['path'])
                        if side=='old' else item['path'])
            parts.append(frag)
    return parts or [dict(side='metadata',version=item['after'],path=item['path'],
                          start=None,end=None,partial=False,text='',rendered=h['patch'])]


def label(f):
    if not f['start']:
        return '파일 정보'
    pos=f"L{f['start']}-{f['end']}"
    if f.get('partial'):
        pos+=f" 부분 열[{f['column']},{f['end_column']})"
    return pos


def visible_symbols(files,source):
    """실제로 전달한 완전한 행에서만 해당 버전의 선언·호출·가져오기를 인정한다."""
    result=[]
    for path,rows in files.items():
        if not path.endswith(('.py','.pyi')):
            continue
        visible=defaultdict(set)
        for row in rows:
            if row['start'] and not row.get('partial'):
                visible[row.get('version','WORKTREE')].update(range(row['start'],row['end']+1))
        for version,lines in visible.items():
            try:
                tree=ast.parse(source(path,version))
            except (SyntaxError,ValueError,RecursionError):
                continue
            owners={child:parent for parent in ast.walk(tree) if isinstance(parent,ast.ClassDef)
                    and parent.lineno in lines for child in parent.body}
            for node in ast.walk(tree):
                line=getattr(node,'lineno',None)
                if line not in lines:
                    continue
                def append(name,kind,**kw):
                    result.append(dict(path=path,version=version,name=name,kind=kind,line=line,**kw))
                if isinstance(node,(ast.ClassDef,ast.FunctionDef,ast.AsyncFunctionDef)):
                    name=node.name
                    if node in owners:
                        name=owners[node].name+'.'+name
                    append(node.name,'class' if isinstance(node,ast.ClassDef) else
                           'method' if node in owners else 'function',
                           qualified=module_name(path)+'.'+name,local=name,start=line,end=node.end_lineno)
                elif isinstance(node,ast.Call) and isinstance(node.func,(ast.Name,ast.Attribute)):
                    if all(n in lines for n in range(line,node.func.end_lineno+1)):
                        append(ast.unparse(node.func),'call')
                elif isinstance(node,(ast.Import,ast.ImportFrom)) and all(
                        n in lines for n in range(line,node.end_lineno+1)):
                    for alias in node.names:
                        append(alias.asname or alias.name.split('.')[0],'import',
                               module=getattr(node,'module',None) or alias.name,
                               relative=bool(getattr(node,'level',0)))
    return result
