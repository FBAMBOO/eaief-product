"""Persist each bounded discovery reservation before an independently fallible read."""
import json


class DurableWallet:
    def __init__(self, engine, connection, budget_key, allocation, encode):
        self.wallet=engine.Wallet(allocation)
        self.db=connection
        self.budget_key=budget_key
        self.encode=encode
        self.refresh()

    def refresh(self):
        if not self.db.in_transaction:
            self.db.execute("BEGIN IMMEDIATE")
        wallet=self.wallet
        wallet.used=dict.fromkeys(wallet.limit,0)
        wallet.entries.clear()
        rows=self.db.execute("SELECT reservation,detail FROM reserves WHERE budget_key=?",(self.budget_key,))
        for raw_key,raw_detail in rows:
            key=json.loads(raw_key)
            key[-2]=tuple(key[-2])
            detail=json.loads(raw_detail)
            wallet.entries[tuple(key)]=detail
            for unit,amount in detail.get("observed",detail["reserved"]).items():
                wallet.used[unit]+=amount
        return dict(wallet.used)

    def reserve(self,key,bounds):
        self.refresh()
        decision=self.wallet.reserve(key,bounds)
        if decision=="reserved":
            self.db.execute("INSERT INTO reserves VALUES(?,?,?)",
                            (self.budget_key,self.encode(key),self.encode(self.wallet.entries[key])))
        self.db.commit()
        return decision

    def settle(self,key,observed):
        self.refresh()
        self.wallet.settle(key,observed)
        self.db.execute("UPDATE reserves SET detail=? WHERE budget_key=? AND reservation=?",
                        (self.encode(self.wallet.entries[key]),self.budget_key,self.encode(key)))
        self.db.commit()
