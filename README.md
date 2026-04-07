# StockFlow — Backend Engineering Intern Assessment

## Repo Structure

```
stockflow/
├── app/
│   ├── __init__.py          # Flask app factory
│   ├── models.py            # SQLAlchemy models
│   └── routes/
│       ├── products.py      # Part 1 — fixed create_product endpoint
│       └── alerts.py        # Part 3 — low-stock alerts endpoint
├── migrations/
│   └── schema.sql           # Part 2 — full database schema (DDL)
└── README.md                # this file
```

---

## Part 1 — Code Review & Debugging

### Issues Found

#### Bug 1: No input validation (crashes on missing fields)
```python
# Original — KeyError if any field is absent
product = Product(name=data['name'], sku=data['sku'], ...)
```
**Impact:** A request missing `sku` throws a raw `KeyError` and returns a 500 with a stack trace. Users get no useful error message and internal implementation details leak to the caller.

**Fix:** Validate all required fields up front and return a clear 400 with the list of missing fields.

---

#### Bug 2: No SKU uniqueness check before insert
```python
# Original — just inserts and hopes for the best
product = Product(name=data['name'], sku=data['sku'], ...)
db.session.add(product)
db.session.commit()
```
**Impact:** The DB has a unique constraint on `sku`, so the commit raises an `IntegrityError` — but the original code never catches it, so you get another unhandled 500. The error message leaks SQL internals. In a race condition between two concurrent requests, behavior is undefined.

**Fix:** Catch `IntegrityError` explicitly and return a 409 Conflict with a human-readable message.

---

#### Bug 3: Two separate commits — partial write risk
```python
# Original
db.session.add(product)
db.session.commit()       # ← product written

db.session.add(inventory)
db.session.commit()       # ← if THIS fails, product exists but inventory doesn't
```
**Impact:** If anything goes wrong between the two commits (network blip, DB restart, application crash), you end up with a product in the database that has no inventory record. Subsequent reads will silently show zero stock even though the intent was to seed it. This is a classic partial-write / data inconsistency problem.

**Fix:** Use `db.session.flush()` after adding the product (to get its auto-generated `id` without committing) and then commit everything in one atomic transaction.

---

#### Bug 4: `price` stored/passed as a Python `float`
```python
price=data['price']   # might be 19.99 — but floats can't represent this exactly
```
**Impact:** `0.1 + 0.2 == 0.30000000000000004` in IEEE 754 floating point. For financial data, accumulated rounding errors cause real money discrepancies. A product priced at `$19.99` might be stored as `$19.990000000000001`.

**Fix:** The DB column type is `NUMERIC(10, 2)` (exact). At the application layer, validate it's a valid number with `float()` then pass to the Numeric column — the ORM handles the precision-safe conversion.

---

#### Bug 5: `warehouse_id` not verified
```python
warehouse_id=data['warehouse_id']   # never checked if it exists
```
**Impact:** You can attach inventory to a warehouse belonging to a completely different company, or one that was deleted. Foreign key constraints will catch non-existent IDs, but a cross-company association passes all DB checks and is a data isolation bug.

**Fix:** Query the warehouse and verify it exists before using it. In production you'd also verify `warehouse.company_id` matches the authenticated company.

---

#### Bug 6: No HTTP 201 status on creation
```python
return {"message": "Product created", "product_id": product.id}
# Flask defaults this to 200 OK
```
**Impact:** Clients following REST conventions expect `201 Created` for resource creation. A 200 makes it ambiguous whether a new resource was created or an existing one was updated.

**Fix:** Return `201` explicitly.

---

#### Bug 7: No audit trail
**Impact:** There's no record of who added stock, when, or from where. Businesses need this for shrinkage tracking, supplier disputes, and audits.

**Fix:** Write an `InventoryLog` record as part of the same transaction, with `change_type='initial_stock'`.

---

### Corrected Code

See [`app/routes/products.py`](app/routes/products.py) for the full fixed implementation with inline comments.

---

## Part 2 — Database Design

See [`migrations/schema.sql`](migrations/schema.sql) for the full DDL. Below is an explanation of design decisions.

### Tables

| Table | Purpose |
|---|---|
| `companies` | Top-level tenant (multi-tenant SaaS) |
| `warehouses` | Physical locations owned by a company |
| `products` | SKU catalogue; unique per platform |
| `suppliers` | External vendors linked to a company |
| `product_suppliers` | Many-to-many: which suppliers carry which products |
| `bundle_items` | Self-referencing: bundle → component products |
| `inventory` | Current stock level per (product, warehouse) |
| `inventory_logs` | Append-only audit trail of every stock change |

### Key Design Decisions

**`NUMERIC(10,2)` for price, not `FLOAT`** — floating point can't represent all decimal values exactly. For money, exactness matters.

**`sku` is globally unique, not company-scoped** — the requirement says "SKUs must be unique across the platform." A compound unique on `(company_id, sku)` would allow two companies to use the same SKU, which could cause integration issues with suppliers or third-party systems.

**Separate `inventory` and `inventory_logs` tables** — `inventory` is the single source of truth for current stock. `inventory_logs` is an append-only audit trail. This separation keeps the hot-path read fast while still giving full history.

**`inventory.quantity CHECK (quantity >= 0)`** — prevents negative stock at the DB level. Application logic should catch this first, but a DB constraint is a safety net.

**`bundle_items CHECK (bundle_product_id <> component_product_id)`** — a bundle can't contain itself (prevents trivial infinite recursion).

**Indexes** — added on all FK columns used in WHERE or JOIN clauses (warehouse lookups by company, inventory lookups by product/warehouse, log lookups by product/warehouse and time range).

### Questions I'd Ask the Product Team

1. **User management** — do individual users within a company have different roles/permissions (e.g. warehouse staff vs. company admin)? This affects whether we need a `users` table and row-level access control.
2. **Low-stock threshold** — is it per-product, per-product-type, per-warehouse, or configurable per company? Right now I've put it on `products`. If it varies per warehouse, we'd move it to `inventory`.
3. **What counts as "recent sales activity"?** — 7 days? 30 days? Is this configurable per company or global?
4. **Bundle stock calculation** — when a bundle is sold, should stock be deducted from component products, the bundle "product" itself, or both? How do we handle partial bundle fulfillment?
5. **Transfer between warehouses** — is moving stock between two of the same company's warehouses a first-class operation we need to track explicitly?
6. **Soft delete vs. hard delete** — if a product is discontinued, should it be hard-deleted or just marked `is_active = false`? (I've gone with soft delete via `is_active`.)
7. **Currency** — is price always in one currency, or do companies operate in multiple currencies? If multi-currency, we'd need a `currency` column and an exchange rate table.
8. **Supplier lead times** — are lead times per supplier, per product, or per (supplier, warehouse) combination?

---

## Part 3 — Low-Stock Alerts API

### Endpoint

```
GET /api/companies/{company_id}/alerts/low-stock
```

**Query params (all optional):**

| Param | Type | Default | Description |
|---|---|---|---|
| `warehouse_id` | int | — | Filter to a single warehouse |
| `page` | int | 1 | Page number |
| `per_page` | int | 50 | Max 200 |

### Response

```json
{
  "alerts": [
    {
      "product_id": 123,
      "product_name": "Widget A",
      "sku": "WID-001",
      "warehouse_id": 456,
      "warehouse_name": "Main Warehouse",
      "current_stock": 5,
      "threshold": 20,
      "days_until_stockout": 12,
      "supplier": {
        "id": 789,
        "name": "Supplier Corp",
        "contact_email": "orders@supplier.com"
      }
    }
  ],
  "total_alerts": 1,
  "page": 1,
  "per_page": 50
}
```

### Implementation Notes

See [`app/routes/alerts.py`](app/routes/alerts.py) for the full code with inline comments.

**Assumptions made (documented in code):**

1. "Recent sales activity" = at least one `sale` log in the past **30 days**. I picked 30 days as a sensible default — would confirm this with the product team.
2. "Days until stockout" = `current_stock / avg_daily_sales` over that same 30-day window. Returns `null` when sales velocity is zero (can't predict an infinite timeline).
3. One alert fires **per (product, warehouse) pair** — a product low in Warehouse A and Warehouse B generates two alerts.
4. "Preferred supplier" is the one flagged `is_preferred = true` on `product_suppliers`; falls back to any linked supplier. If no supplier is linked, `supplier` is `null` in the response rather than hiding the alert.
5. Only `is_active = true` products trigger alerts.
6. Pagination is included because in a real B2B system a company could have hundreds of SKUs and this should never return an unbounded list.

**Edge cases handled:**

- Company not found → 404
- `warehouse_id` filter points to a warehouse not belonging to this company → 404
- Product has no linked supplier → alert still returned, `supplier: null`
- Stock velocity is zero (e.g. stock was manually adjusted down) → `days_until_stockout: null`
- `per_page` > 200 → clamped to 200 server-side

---

## Running Locally

```bash
# Install dependencies
pip install flask flask-sqlalchemy psycopg2-binary

# Set up the database
psql -U postgres -c "CREATE DATABASE stockflow;"
psql -U postgres -d stockflow -f migrations/schema.sql

# Run
export FLASK_APP=app
flask run
```
