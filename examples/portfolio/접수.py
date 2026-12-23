from ledger import reserve

def submit(db, key):
    if key is None:
        return False
    return reserve(db, key)
