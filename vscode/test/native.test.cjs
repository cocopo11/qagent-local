const test=require('node:test'),assert=require('node:assert/strict');
const {relative,candidates,setupHint}=require('../dist/winHost');

test('Windows absolute local project boundaries and case',()=>{
    const root='D:\\예제 A';
    assert.equal(relative(root,'d:\\예제 a\\입력\\함수.py'),'입력/함수.py');
    for(const name of ['C:\\예제 A\\탈출.py','D:\\예제 AB\\파일.py','D:\\예제 A\\..\\bad.py',
        'D:\\예제 A\\item.py:secret','\\\\host\\share\\file.py','D:\\예제 A\\folder.\\x.py'])
        assert.equal(relative(root,name),undefined);
});

test('Windows Python discovery uses fixed install roots only',()=>{
    const rows=candidates('C:\\local','C:\\apps');
    for(const n of [12,13,14]){
        assert(rows.includes('C:\\local\\Programs\\Python\\Python3'+n+'\\python.exe'));
        assert(rows.includes('C:\\apps\\Python3'+n+'\\python.exe'));
        assert(rows.includes('C:\\local\\Python\\pythoncore-3.'+n+'-64\\python.exe'));
    }
    assert(!rows.some(p=>p.includes('WindowsApps')||p.includes('venv')));
    assert.deepEqual(candidates('',''),[]);
    assert.match(setupHint,/공식.*3\.12.*3\.13/);
});
