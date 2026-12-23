import json
from agent.workflow import ROOT
from agent.repository.context import count
def chat(messages):
    return json.dumps(messages,ensure_ascii=False)
