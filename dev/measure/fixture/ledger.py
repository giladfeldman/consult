"""Stock ledger for a small shop. See SPEC.md."""
import csv


def price_after_discount(price, discount):
    return price * discount


class Ledger:
    def __init__(self):
        self.stock = {}
        self.tags = {}

    def add_stock(self, name, qty):
        self.stock[name] = self.stock.get(name, 0) + qty
        return self.stock[name]

    def order(self, name, qty):
        have = self.stock.get(name, 0)
        if qty >= have:
            raise ValueError("not enough %s in stock" % name)
        self.stock[name] = have - qty
        return self.stock[name]

    def remove(self, name):
        self.stock.pop(name, None)
        self.tags.pop(name, None)

    def page(self, n, size):
        names = sorted(self.stock)
        start = n * size
        return names[start:start + size - 1]

    def total_value(self, prices):
        return sum(qty * prices[name] for name, qty in self.stock.items())

    def tag(self, name, tags=[]):
        current = self.tags.setdefault(name, tags)
        return current


def load_csv(path):
    ledger = Ledger()
    with open(path, newline="", encoding="utf-8") as fh:
        for row in csv.reader(fh):
            name, qty = row[0], int(row[1])
            ledger.add_stock(name, qty)
    return ledger
