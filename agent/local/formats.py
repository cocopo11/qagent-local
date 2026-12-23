"""서버에서 정의한 형식만 허용하며 요청자의 임의 문법을 전달하지 않는다."""
import json

TOOLS=('done','read','files','overview','search','symbol','callers','callees','imports','dependencies','tests','impact','status','diff')
FIELDS=('severity','file','code','summary','expected','actual','condition','impact','fix','test','confidence')


def record(**props):
    return dict(type='object',properties=props,required=list(props),additionalProperties=False)


def choice(*values):
    return dict(type='string',enum=list(values))


TEXT=dict(type='string')
ITEM=record(**{k:choice('Critical','Major','Minor','Suggestion') if k=='severity' else TEXT for k in FIELDS})
SCHEMAS={
    'plan':record(tool=choice(*TOOLS),arg=TEXT),
    'review':record(status=choice('clean','issues','unknown'),issues=dict(type='array',items=ITEM,maxItems=6)),
    'cite':dict(type='array',items=TEXT,maxItems=8),
}
GRAMMAR=r'''root ::= "{" ws "\"tool\"" ws ":" ws tool ws "," ws "\"arg\"" ws ":" ws string ws "}"
ws ::= [ \t\n]*
string ::= "\"" ([^"\\\x00-\x1F] | "\\" ["\\/bfnrt])* "\""
tool ::= '''+' | '.join(json.dumps(json.dumps(k)) for k in TOOLS)+'\n'
SCHEMAS['edits']=record(edits=dict(type='array',minItems=1,maxItems=8,items=record(
    op=choice('create','insert','replace','delete_range'),old=TEXT,new=TEXT,reason=TEXT)))
