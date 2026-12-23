import re
from agent.repository.context import count
def limits(query,review,length):
    amount=4096 if re.search('생성|작성|코드 예시|복잡|전체 흐름|구현해',query) else 2048 if review else 1024 if re.search('설명|분석|영향|어떻게',query) else 512
    return min(amount,max(96,length-count(query)-min(1500,length*2//3)))

def clean(text):
    return re.sub(r'[\x00-\x08\x0b-\x1f\x7f-\x9f\u202a-\u202e\u2066-\u2069]','�',str(text))
