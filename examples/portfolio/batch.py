from 접수 import submit

def count(keys):
    db = set()
    return sum(submit(db, k) for k in keys)
