"""Local snapshots only. The Git tests use a new temporary repository and no user configuration."""
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

from agent.windows import Request
from agent.win_git import executable
from agent.win_review import reviewable


BASE='def refund(amount, fee):\n    return amount + fee\n'
INDEX='def refund(amount, fee):\n    return amount - fee\n'
FINAL='def refund(amount, fee):\n    return max(0, amount - fee)\n'


class Review(unittest.TestCase):
    def setUp(self):
        project=TemporaryDirectory()
        self.addCleanup(project.cleanup)
        self.root=Path(project.name).resolve()
        self.write('a.py',BASE)
        self.write('계산.py',FINAL)
        self.write('test_math.py','raise RuntimeError("hidden")\n')
        self.write('skip.py','print("excluded")\n')
        self.write('.qagentignore','skip.py\n')

    def write(self,name,text):
        target=self.root/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(text.encode())

    def ask(self,op,**args):
        return Request().run(dict(folder=str(self.root),op=op,**args))

    def git(self,*args):
        exe=executable()
        if not exe.is_file():self.skipTest('Git unavailable')
        env=dict(PATH=str(exe.parent),HOME=str(self.root),GIT_CONFIG_GLOBAL=str(self.root/'absent'),
                 GIT_CONFIG_NOSYSTEM='1',GIT_ATTR_NOSYSTEM='1',GIT_TERMINAL_PROMPT='0',GIT_ALLOW_PROTOCOL='')
        if os.name=='nt':
            env.update(SystemRoot=os.environ['SystemRoot'],WINDIR=os.environ['SystemRoot'],TEMP=str(self.root))
        subprocess.run([str(exe),'-c','core.autocrlf=false','-c','user.name=Fixture','-c','user.email=test@example.invalid',
            '-c','commit.gpgSign=false','-c','core.hooksPath=.nohooks',*args],cwd=self.root,env=env,
            stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=15,check=True)

    def repo(self):
        self.git('init','--quiet')
        self.git('add','--','a.py','계산.py','skip.py','test_math.py')
        self.git('commit','-qm','initial')
        self.write('a.py',INDEX)
        self.write('skip.py',INDEX)
        self.write('test_math.py','raise RuntimeError("unknown")\n')
        self.git('add','--','a.py','skip.py','test_math.py')
        self.write('a.py',FINAL.replace('\n','\r\n'))

    def test_file_range_and_compare(self):
        self.write('a.py',BASE+'\n\ndef extra():\n    return 3\n')
        file=self.ask('whyFile',path='a.py')
        self.assertEqual((file['target']['start'],file['target']['end']),(1,6))
        pair=dict(area='pair',paths=['a.py','계산.py'],stamp=file['stamp'])
        plan=self.ask('diffPlan',**pair)
        answer=self.ask('explainDiff',**pair,identity=plan['identity'],hunk=0)
        self.assertEqual((answer['links'][0]['path'],answer['links'][1]['path']),('a.py','계산.py'))
        self.assertEqual(answer['target']['base'],'LEFT')
        self.assertIn('변경 영향',[item['topic'] for item in answer['items']])
        with self.assertRaises(ValueError):self.ask('explainDiff',**pair,identity=plan['identity'],hunk=500)

    def test_proposal_select_second_deletion_and_stale(self):
        self.write('a.py','x = 10\nkeep = 2\nold = 4\n')
        args=dict(area='proposal',paths=['a.py'],after='x = 20\nkeep = 2\n',stamp=self.ask('index')['stamp'])
        plan=self.ask('diffPlan',**args)
        self.assertEqual(len(plan['hunks']),2)
        result=self.ask('explainDiff',**args,identity=plan['identity'],hunk=1)
        self.assertEqual((result['target']['version'],result['target']['start']),('WORKTREE',3))
        args['after']='x = 30\nkeep = 2\n'
        with self.assertRaises(ValueError):self.ask('explainDiff',**args,identity=plan['identity'],hunk=1)
        self.write('a.py',FINAL)
        with self.assertRaises(ValueError):self.ask('diffPlan',**args)

    def test_multi_review_does_not_add_tests_or_other_files(self):
        scope=self.ask('scope',area='files')
        self.assertEqual(scope['reviewable'],['a.py','계산.py'])
        self.assertNotIn('skip.py',scope['paths'])
        args=dict(area='files',paths=scope['reviewable'],token=scope['token'],text='반환값 확인')
        ctx=self.ask('reviewContext',**args)
        user=ctx['messages'][1]['content']
        self.assertNotIn('hidden',user)
        self.assertEqual([row['path'] for row in json.loads(user)['검토 대상']],args['paths'])
        answer='{"explanation":"검토 결과"}'
        self.assertEqual(self.ask('reviewResult',**args,answer=answer,proof=ctx['proof'])['explanation'],'검토 결과')
        for wrong in ['{}','{"explanation":"a","code":"x"}','{"explanation":"a","explanation":"b"}']:
            with self.assertRaises(ValueError):self.ask('reviewResult',**args,answer=wrong,proof=ctx['proof'])
        self.write('계산.py',INDEX)
        with self.assertRaises(ValueError):self.ask('reviewResult',**args,answer=answer,proof=ctx['proof'])

    def test_exclusions_limits_and_malformed_paths(self):
        for k in ['hidden_tests/a.py','answer.py','fixtures/a.py','conftest.py','others/TesT_CASE.py','solutions.py','tests/a.py']:
            self.assertFalse(reviewable(k))
        self.write('huge.py','x = 0\n'*2800)
        scope=self.ask('scope',area='files')
        for paths in [[],['test_math.py'],['skip.py'],['../a.py'],['a.py','a.py'],['a.py']*7,['huge.py']]:
            with self.assertRaises(ValueError):self.ask('reviewContext',area='files',token=scope['token'],paths=paths)
        with self.assertRaises(ValueError):self.ask('scope',area='other')
        with self.assertRaises(ValueError):self.ask('scope',area='unstaged')

    def test_head_index_worktree_and_safe_git_review(self):
        self.repo()
        # A broken project config must not affect read-only plumbing.
        self.write('.git/config','[not valid config\n')
        before={p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()}
        for area,a,b,left,right in [('staged','HEAD','INDEX',BASE,INDEX),('unstaged','INDEX','WORKTREE',INDEX,FINAL)]:
            scope=self.ask('scope',area=area)
            self.assertEqual(scope['reviewable'],['a.py'])
            self.assertNotIn('skip.py',scope['paths'])
            args=dict(area=area,token=scope['token'],paths=['a.py'])
            plan=self.ask('diffPlan',**args)
            self.assertEqual((plan['before'],plan['after'],plan['left'],plan['right']),(a,b,left,right))
            self.assertEqual(len(plan['hunks']),1)
            answer=self.ask('explainDiff',**args,identity=plan['identity'],hunk=0)
            self.assertEqual([x['version'] for x in answer['links'][:2]],[a,b])
            user=self.ask('reviewContext',**args)['messages'][1]['content']
            self.assertIn('@@ -2,1 +2,1 @@',user)
            self.assertNotIn('test_math',user)
            if area=='staged':
                self.assertNotIn('max(0',user)
                with self.assertRaises(ValueError):
                    self.ask('reviewContext',area=area,token=scope['token'],paths=['test_math.py'])
        self.assertEqual(before,{p:p.read_bytes() for p in self.root.rglob('*') if p.is_file()})

    def test_unborn_and_index_only_change(self):
        self.git('init','--quiet')
        self.git('add','--','a.py')
        arg=dict(area='staged',paths=['a.py'],token=self.ask('scope',area='staged')['token'])
        plan=self.ask('diffPlan',**arg)
        self.assertEqual(plan['left'],'')
        self.assertEqual(self.ask('explainDiff',**arg,identity=plan['identity'],hunk=0)['target']['version'],'INDEX')
        self.write('a.py',INDEX)
        self.git('add','--','a.py')
        self.write('a.py',BASE)
        with self.assertRaises(ValueError):self.ask('diffPlan',**arg)

    def test_git_no_external_objects_or_content_disclosure(self):
        self.repo()
        self.write('a.py','\0secret')
        self.git('add','--','a.py')
        self.write('a.py',FINAL)
        scope=self.ask('scope',area='staged')
        with self.assertRaises(ValueError):
            self.ask('reviewContext',area='staged',paths=['a.py'],token=scope['token'])
        self.write('.git/objects/info/alternates','../../outside\n')
        with self.assertRaises(ValueError):self.ask('scope',area='staged')

    def reviewed(self,answer,paths,area='files'):
        scope=self.ask('scope',area=area)
        args=dict(area=area,paths=paths,token=scope['token'])
        ctx=self.ask('reviewContext',**args)
        result=self.ask('reviewResult',**args,answer=json.dumps({'explanation':answer}),proof=ctx['proof'])
        self.assertEqual(result['explanation'],answer)
        return result['locations']

    def test_check_blank_lines_multifile_and_korean_crlf(self):
        self.write('계산.py','\ufefffrom a import refund\r\n\r\ndef checkout(n):\r\n    return refund(n, cost=5)\r\n')
        refs=self.reviewed('| 위치 | `a.py` 1행 `def refund(amount, fee)` / `계산.py` 3행 `refund(n, cost=5)` |',
                           ['a.py','계산.py'])
        self.assertEqual([(x['path'],x['line'],x['status']) for x in refs],
                         [('a.py',1,'match'),('계산.py',3,'mismatch')])
        self.assertEqual(refs[1]['actual'],4)
        self.assertEqual(refs[1]['source'],'return refund(n, cost=5)')

    def test_unselected_paths_no_io_or_fallback(self):
        self.write('dir/계산.py',FINAL)
        for name in ('../a.py','test_math.py','skip.py','계산.py','dir/계산.py','C:\\root\\a.py'):
            ref,=self.reviewed(f'`{name}` 1행 `def refund(amount, fee)`',['a.py'])
            self.assertEqual(ref['status'],'unknown')
            self.assertNotIn('source',ref)
        ref,=self.reviewed('2행 `return amount + fee`',['a.py','계산.py'])
        self.assertEqual(ref['status'],'unknown')

    def test_repeat_missing_quoted_or_outside_location(self):
        self.write('a.py','def f():\n    return 2\n\ndef g():\n    return 2')
        refs=self.reviewed('a.py:1 `return 2`\n`a.py:2` `return 9`\na.py#L99\n3행\n2행\nline 5 `return 2`',['a.py'])
        self.assertEqual([r['status'] for r in refs],['ambiguous','mismatch','outside','outside','lineOnly','match'])
        for row in refs[:5]:
            self.assertNotIn('actual',row)
            self.assertNotIn('source',row)

    def test_git_locations_respect_versions_and_hide_unmodified_context(self):
        self.repo()
        for area,old,new,expr in [('staged','HEAD','INDEX','return amount - fee'),
                                  ('unstaged','INDEX','WORKTREE','return max(0, amount - fee)')]:
            prior='return amount + fee' if area=='staged' else 'return amount - fee'
            rows=self.reviewed(f'**파일:** `a.py`, **위치:** 2행 (`return` 문)\n'
                               f'1행 `def refund(amount, fee)`\n2행 `{prior}`\n2행 `{expr}`',['a.py'],area)
            self.assertEqual([r['status'] for r in rows],['lineOnly','outside','match','match'])
            self.assertEqual([r['version'] for r in rows[2:]],[old,new])
            self.assertNotIn('def refund',str(rows))
        stale=dict(area='staged',paths=['a.py'],token=self.ask('scope',area='staged')['token'])
        ctx=self.ask('reviewContext',**stale)
        self.git('add','--','a.py')
        with self.assertRaises(ValueError):
            self.ask('reviewResult',**stale,answer='{"explanation":"2행"}',proof=ctx['proof'])

    def test_no_fallback_for_foreign_file_and_bounded_citations(self):
        refs=self.reviewed('other.py에서 2행 `return amount + fee`',['a.py'])
        self.assertEqual(refs,[dict(status='unknown',line=2)])
        refs=self.reviewed('a.py:2\n'*15,['a.py'])
        self.assertEqual([r['status'] for r in refs],['lineOnly']*12+['limit'])

    def test_added_lines_do_not_borrow_the_old_position(self):
        self.repo()
        self.write('a.py',INDEX+'\n# note\n')
        rows=self.reviewed('2행 `return amount - fee`\n3행\n4행 `# note`',['a.py'],'unstaged')
        self.assertEqual([r['status'] for r in rows],['outside','outside','match'])
        self.assertEqual(rows[-1]['version'],'WORKTREE')

    def test_only_selected_function_with_absolute_line_numbers(self):
        self.write('a.py','x = 33\n\n'+BASE)
        args=dict(path='a.py',cursor=4,mode='review')
        ctx=self.ask('context',**args)
        self.assertNotIn('x = 33',str(ctx['messages']))
        row=self.ask('proposal',**args,stamp=ctx['stamp'],
                     answer=json.dumps({'explanation':'1행 `x = 33`\n2행 `return amount + fee`'}))
        a,b=row['locations']
        self.assertEqual((a['status'],b['status'],b['actual']),('outside','mismatch',4))
        self.assertNotIn('x = 33',str(a))
