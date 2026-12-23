def reserve(db, key):
    if key in db:
        return False
    db.add(key)
    return True
