"""대상의 Git 설정, 필터, 훅, diff 드라이버와 작업 트리 명령을 사용하지 않는다."""
from difflib import SequenceMatcher
from collections import Counter
from .index import git_oid
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory

from .explorer import DIR_FLAGS, SECRET, git_root, read_at, safe_relative, text_reason, source_candidate

OID = re.compile(rb'[0-9a-f]{40}')


def _read(folder, rel, limit):
    fd = os.open(folder, DIR_FLAGS)
    try:
        parts = safe_relative(rel).split('/')
        for part in parts[:-1]:
            child = os.open(part, DIR_FLAGS, dir_fd=fd)
            os.close(fd)
            fd = child
        return read_at(fd, parts[-1], limit)
    except FileNotFoundError:
        return None
    finally:
        os.close(fd)


def _check_objects(objects):
    def fail(err):
        raise err
    for folder, dirs, files in os.walk(objects, onerror=fail):
        for name in dirs+files:
            if (Path(folder)/name).is_symlink() or name in ('alternates', 'http-alternates'):
                raise ValueError('외부 객체나 링크를 사용하는 Git 저장소는 지원하지 않습니다.')


class GitSnapshot:
    """임시 메타데이터 디렉터리에서 표준 SHA-1 Git 객체만 읽는다."""
    def __init__(self, repo, scratch):
        self.repo = repo
        self.folder = scratch
        meta = repo.root/'.git'
        _check_objects(meta/'objects')
        self.env = dict(PATH='/usr/bin:/bin', HOME=str(scratch), LC_ALL='C.UTF-8',
                        GIT_OBJECT_DIRECTORY=str(meta/'objects'), GIT_CONFIG_NOSYSTEM='1',
                        GIT_CONFIG_GLOBAL='/dev/null', GIT_OPTIONAL_LOCKS='0', GIT_TERMINAL_PROMPT='0',
                        GIT_NO_LAZY_FETCH='1', GIT_ALLOW_PROTOCOL='', GIT_ATTR_NOSYSTEM='1')
        (scratch/'refs').mkdir()
        (scratch/'objects').mkdir()
        head = _read(meta, 'HEAD', 4096).strip()
        self.branch = None
        if head.startswith(b'ref: refs/heads/'):
            ref = head[5:].decode()
            safe_relative(ref)
            self.branch = ref[len('refs/heads/'):]
            commit = _read(meta, ref, 512)
            if not commit:
                packed = _read(meta, 'packed-refs', 16*1024*1024) or b''
                commit = next((line.split(b' ')[0] for line in packed.splitlines()
                               if line.endswith(b' '+ref.encode())), None)
        else:
            commit = head
        self.commit = commit.strip() if commit is not None else None
        if self.commit is not None and not OID.fullmatch(self.commit):
            raise ValueError('단일 SHA-1 HEAD만 지원합니다.')
        (scratch/'HEAD').write_bytes((self.commit or b'ref: refs/heads/unborn')+b'\n')
        for name in ('index','shallow'):
            data = _read(meta, name, 128*1024*1024)
            if data is not None:
                (scratch/name).write_bytes(data)

    def run(self, *args):
        cmd = ['git', '--no-pager', '--no-replace-objects', '--literal-pathspecs',
               '--git-dir='+str(self.folder), '-c', 'core.hooksPath=/dev/null',
               '-c', 'core.fsmonitor=false', '-c', 'gc.auto=0', *args]
        result = subprocess.run(cmd, cwd=self.folder, capture_output=True, env=self.env,
                                stdin=subprocess.DEVNULL, timeout=20)
        if result.returncode:
            raise ValueError('Git 객체나 인덱스를 읽을 수 없습니다.')
        return result.stdout

    def entries(self, staged):
        if staged:
            raw = self.run('ls-files','--stage','-z')
        elif self.commit:
            raw = self.run('ls-tree','-r','-z','HEAD')
        else:
            return {}
        entries = {}
        for item in raw.split(b'\0'):
            if not item:
                continue
            header, path = item.split(b'\t', 1)
            rel = os.fsdecode(path)
            mode, second, third = header.decode().split()
            if mode=='120000':
                self.unsupported=True
                continue
            if (staged and third != "0") or mode not in ("100644","100755"):
                raise ValueError("충돌·서브모듈·링크 비교 미지원")
            if mode in ('100644','100755'):
                entries[rel] = (mode, second if staged else third)
        return entries

    def history(self, path, count):
        if not self.commit:
            return []
        data = self.run('log', '--no-ext-diff', '--no-textconv', '--no-show-signature',
                        '--format=%H%x00%cs%x00%s', '-n', str(count), 'HEAD', '--', *([path] if path else []))
        commits = []
        for line in data.decode(errors='replace').splitlines():
            fields = line.split('\0', 2)
            if len(fields) == 3:
                commit, date, subject = fields
                commits.append(dict(commit=commit, date=date,
                                    subject='[민감 정보 생략]' if SECRET.search(subject) else subject[:200]))
        return commits

    def blob(self, entry):
        if not entry:
            return ''
        oid = entry[1]
        if not OID.fullmatch(oid.encode()):
            raise ValueError('유효하지 않은 Git 객체입니다.')
        size = int(self.run('cat-file', '-s', oid))
        if size > self.repo.limits.max_bytes:
            return None
        body, _ = text_reason(self.run('cat-file','blob',oid))
        return body

    def changes(self, diff, path, selection, limit, snapshots):
        self.unsupported=False
        base, index = self.entries(False), self.entries(True)
        work = {r[0]: (r[1],r[2]) for r in self.repo.db.execute('SELECT path,mode,oid FROM files')}
        scan = self.repo.scan
        reasons = Counter()
        unknown = self.unsupported
        if unknown:
            reasons['링크 비교 미지원'] = None
        protected=(snapshots or {}).get('protected')
        if snapshots is not None:
            snapshots['blocked']=set()
            snapshots['different']={p for p in index.keys() | work.keys() if index.get(p)!=work.get(p)}
            if selection=='staged':
                snapshots['overlay']={p:self.blob(index[p]) if p in index and scan.permitted(p) and not (protected and protected(p)) else None
                                      for p in snapshots['different']}
        result = dict(git=True, branch=self.branch, staged=[], unstaged=[], untracked=[],
                      commits=self.history(path, min(limit, 10)), diff=[])
        # 제외 경로의 이름과 본문은 결과에 넣지 않는다. 추적 파일은 메모리에서만 해시 비교한다.
        for rel, (reason, directory) in scan.reasons.items():
            if (directory and rel!='.git' and selection!='staged' and not path
                    and not any_rule(scan,rel,True)):
                unknown=True
                reasons['제외 디렉터리 내부 미확인']=None
            if (not directory and rel not in index and rel not in base and rel != '.qagentignore'
                    and not any_rule(scan,rel)):
                work[rel] = None
        visible = []
        tracked_skips = 0
        for rel in sorted(base.keys() | index.keys() | work.keys()):
            if path and rel != path:
                continue
            a,b,c = base.get(rel),index.get(rel),work.get(rel)
            allowed = scan.permitted(rel) and not (protected and protected(rel))
            if not allowed and b and selection != 'staged':
                try:
                    data = _read(self.repo.root, rel, self.repo.limits.max_bytes)
                    if data is not None:
                        c = (b[0],git_oid(data))
                except (ValueError,OSError):
                    unknown = True
                    reasons['제외 경로 비교 불가'] += 1
                    c = b
            for area,old,new in [('staged',a,b),('unstaged',b,c)]:
                if selection not in ('all',area):
                    continue
                untracked = area=='unstaged' and not b and rel in work
                if old == new and not untracked:
                    continue
                if not allowed:
                    tracked_skips += int(not untracked)
                    reasons[scan.reasons.get(rel,('경로 정책',))[0]] += 1
                    continue
                left = self.blob(old)
                right = self.blob(new) if area=='staged' else self.repo.body(rel) if new else ''
                if (left is None or right is None or old and not source_candidate(rel,left)
                        or new and not source_candidate(rel,right)):
                    if snapshots is not None:
                        snapshots['blocked'].add(rel)
                    reasons['과거 또는 스테이징 내용 보호·크기 제한'] += 1
                    continue
                label = 'untracked' if untracked else area
                visible.append((label,rel,old,new,left,right))
        removed = {}
        for area,rel,old,new,*_ in visible:
            if not new:
                removed.setdefault((area,old[1]),[]).append(rel)
        moves = {}
        for area,rel,old,new,*_ in visible:
            key = ('unstaged' if area=='untracked' else area, new[1] if new else '')
            if not old and removed.get(key):
                moves[rel,area] = removed[key].pop()
        omitted = sum(v or 0 for v in reasons.values())
        for area,rel,old,new,left,right in visible:
            if not new and any(v==rel and (k[1]=='staged')==(area=='staged') for k,v in moves.items()):
                continue
            prior = moves.get((rel,area))
            if prior:
                area = 'unstaged' if area=='untracked' else area
                old = (base if area=='staged' else index)[prior]
                left = right
            change = 'R' if prior else 'A' if not old else 'D' if not new else 'M'
            row = dict(path=rel,change=change)
            if prior:
                row['old_path']=prior
            result[area].append(rel if area=='untracked' else row)
            if not diff:
                continue
            if len(result['diff']) >= limit:
                reasons['출력 한도'] += 1
                omitted += 1
                continue
            before = 'HEAD' if area=='staged' else 'INDEX' if area=='unstaged' else '없음'
            after = 'INDEX' if area=='staged' else 'WORKTREE'
            hunks = changesets(left,right)
            header = f"--- {prior or rel if old else '/dev/null'}\n+++ {rel if new else '/dev/null'}"
            meta = f"{change} {old and old[0]} → {new and new[0]}"
            if not hunks:
                hunks.append(dict(old_start=None,old_end=None,new_start=None,new_end=None,
                                  old_code='',new_code='',patch=meta))
            result['diff'].append(dict(**row,area=area,before=before,after=after,hunks=hunks,
                old_mode=old and old[0],new_mode=new and new[0],
                patch='\n'.join([header,meta]+[h['patch'] for h in hunks])))
            if snapshots is not None:
                snapshots[area,rel]=(left,right)
        n = sum(len(result[k]) for k in ('staged','unstaged','untracked'))
        status = ('정보 확인 불가' if unknown else '일부 변경 제외' if omitted and n else
                  '전체 변경 제외' if omitted else '전체 확인 가능' if n else '변경 없음')
        result.update(complete=not (unknown or omitted),review_coverage=status,
                      excluded_changes=None if unknown else omitted,omitted=None if unknown else omitted,
                      omitted_hunks=None if unknown or omitted else 0,exclusion_reasons=dict(reasons),
                      warnings=[status] if unknown or omitted else [])
        if snapshots is not None and snapshots['blocked']:
            result['diff']=[d for d in result['diff'] if d['path'] not in snapshots['blocked']]
        if not result['complete']:
            for commit in result['commits']:
                commit['subject']='[제외 변경이 있어 제목 생략]'
        if diff and snapshots is None:
            result['untracked_diff']=[d for d in result['diff'] if d['area']=='untracked']
            result['diff']=[d for d in result['diff'] if d['area']!='untracked']
            # 기존 omitted는 본문 비교를 생략한 추적 패치 수다.
            tracked=tracked_skips+reasons['과거 또는 스테이징 내용 보호·크기 제한']+reasons['출력 한도']
            if tracked:
                result['omitted']=tracked
        if not diff:
            del result['diff']
        return result


def any_rule(scan,path,directory=False):
    from .explorer import ignored
    return any(ignored(path,directory,p) for p in scan.policies[:1])


def changesets(left,right):
    """연속된 편집 단위를 별도 구간으로 관리한다. 빈 쪽은 행 번호가 없다."""
    a,b = left.splitlines(True),right.splitlines(True)
    def mark(sign,lines):
        return ''.join(sign+x+('' if x.endswith('\n') else '\n\\ No newline at end of file\n') for x in lines)
    result=[]
    for tag,i,j,k,l in SequenceMatcher(None,a,b,autojunk=max(len(a),len(b))>3000).get_opcodes():
        if tag=='equal':
            continue
        patch=f'@@ -{i+1 if j>i else i},{j-i} +{k+1 if l>k else k},{l-k} @@\n'
        result.append(dict(old_start=i+1 if j>i else None,old_end=j if j>i else None,
                           new_start=k+1 if l>k else None,new_end=l if l>k else None,
                           old_code=''.join(a[i:j]),new_code=''.join(b[k:l]),
                           patch=patch+mark('-',a[i:j])+mark('+',b[k:l])))
    return result


def unavailable(reason):
    return dict(git=False,complete=False,review_coverage=reason,excluded_changes=None,
                omitted=None,omitted_hunks=None,exclusion_reasons={reason:None},warnings=[reason],diff=[])


def git_info(repo, diff=False, path=None, staged=False, limit=30, selection='all', snapshots=None, soft=False):
    if path and not repo.scan.permitted(safe_relative(path)):
        raise ValueError('허용되지 않은 파일입니다.')
    if repo.scan.truncated:
        return unavailable('탐색 한도 초과')
    if not git_root(repo.root):
        return unavailable('지원하지 않는 Git 구조' if (repo.root/'.git').is_file() else 'Git 정보 확인 불가')
    try:
        with TemporaryDirectory(dir=repo.path.parent) as tmp:
            return GitSnapshot(repo, Path(tmp)).changes(diff,path,'staged' if staged else selection,limit,snapshots)
    except ValueError:
        if not soft:
            raise
        return unavailable('지원하지 않는 Git 구조')
    except (OSError,subprocess.SubprocessError):
        return unavailable('Git 정보 확인 불가')
