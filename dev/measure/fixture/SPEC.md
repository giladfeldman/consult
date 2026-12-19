# Stock ledger: specification

The module `ledger.py` keeps the stock of a small shop.

1. `Ledger.add_stock(name, qty)` adds `qty` units of product `name`. A negative or zero `qty` is
   rejected with `ValueError`.
2. `Ledger.order(name, qty)` removes `qty` units. An order may take the last unit in stock; an order
   for more units than are in stock raises `ValueError`.
3. `Ledger.remove(name)` deletes a product. Removing a product that does not exist raises
   `KeyError` naming the product.
4. `Ledger.page(n, size)` returns page `n` (counting from 0) of the product names in alphabetical
   order, `size` names per page. Every name appears on exactly one page.
5. `price_after_discount(price, discount)` returns the price after a fractional discount
   (`discount=0.2` means 20% off).
6. `Ledger.total_value(prices)` returns the value of all stock at the given unit prices, rounded to
   2 decimals.
7. `Ledger.tag(name, tags=None)` returns the product's tag list with the new tags added; each
   product has its own list.
8. `load_csv(path)` reads `name,qty` lines into a new Ledger. Blank lines are skipped.
