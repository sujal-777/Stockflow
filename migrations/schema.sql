-- ============================================================
--  StockFlow – Database Schema (PostgreSQL)
-- ============================================================

-- Companies
CREATE TABLE companies (
    id          SERIAL PRIMARY KEY,
    name        VARCHAR(255) NOT NULL,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Warehouses owned by a company
CREATE TABLE warehouses (
    id          SERIAL PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name        VARCHAR(255) NOT NULL,
    location    VARCHAR(500),
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_warehouse_company ON warehouses(company_id);

-- Suppliers linked to a company
CREATE TABLE suppliers (
    id              SERIAL PRIMARY KEY,
    company_id      INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name            VARCHAR(255) NOT NULL,
    contact_email   VARCHAR(255),
    contact_phone   VARCHAR(50),
    created_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

-- Products (platform-wide SKU uniqueness enforced)
CREATE TABLE products (
    id                   SERIAL PRIMARY KEY,
    company_id           INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    name                 VARCHAR(255) NOT NULL,
    sku                  VARCHAR(100) NOT NULL UNIQUE,   -- global uniqueness
    description          TEXT,
    price                NUMERIC(10, 2) NOT NULL,        -- NUMERIC avoids float rounding
    low_stock_threshold  INTEGER NOT NULL DEFAULT 10,
    is_bundle            BOOLEAN NOT NULL DEFAULT FALSE,
    is_active            BOOLEAN NOT NULL DEFAULT TRUE,
    created_at           TIMESTAMP NOT NULL DEFAULT NOW(),
    updated_at           TIMESTAMP NOT NULL DEFAULT NOW()
);
CREATE INDEX idx_product_company ON products(company_id);
CREATE INDEX idx_product_sku     ON products(sku);

-- Many-to-many: which suppliers provide which products
CREATE TABLE product_suppliers (
    id            SERIAL PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    supplier_id   INTEGER NOT NULL REFERENCES suppliers(id) ON DELETE CASCADE,
    supplier_sku  VARCHAR(100),       -- supplier's own part number
    lead_time_days INTEGER,
    is_preferred  BOOLEAN NOT NULL DEFAULT FALSE,
    UNIQUE (product_id, supplier_id)
);

-- Bundle composition (self-referencing products)
CREATE TABLE bundle_items (
    id                   SERIAL PRIMARY KEY,
    bundle_product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    component_product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    quantity             INTEGER NOT NULL DEFAULT 1,
    UNIQUE (bundle_product_id, component_product_id),
    CHECK (bundle_product_id <> component_product_id)  -- a bundle can't contain itself
);

-- Current inventory level per product per warehouse
CREATE TABLE inventory (
    id            SERIAL PRIMARY KEY,
    product_id    INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    warehouse_id  INTEGER NOT NULL REFERENCES warehouses(id) ON DELETE CASCADE,
    quantity      INTEGER NOT NULL DEFAULT 0 CHECK (quantity >= 0),
    updated_at    TIMESTAMP NOT NULL DEFAULT NOW(),
    UNIQUE (product_id, warehouse_id)
);
CREATE INDEX idx_inventory_warehouse ON inventory(warehouse_id);
CREATE INDEX idx_inventory_product   ON inventory(product_id);

-- Full audit trail of every inventory movement
CREATE TABLE inventory_logs (
    id               SERIAL PRIMARY KEY,
    inventory_id     INTEGER REFERENCES inventory(id) ON DELETE SET NULL,
    product_id       INTEGER REFERENCES products(id)  ON DELETE SET NULL,
    warehouse_id     INTEGER REFERENCES warehouses(id) ON DELETE SET NULL,
    change_type      VARCHAR(50) NOT NULL,   -- 'sale','restock','adjustment','transfer','initial_stock'
    quantity_before  INTEGER NOT NULL,
    quantity_change  INTEGER NOT NULL,       -- negative = stock went down
    quantity_after   INTEGER NOT NULL,
    reference_id     VARCHAR(100),           -- order ID, PO number, etc.
    notes            TEXT,
    created_at       TIMESTAMP NOT NULL DEFAULT NOW(),
    created_by       INTEGER                 -- FK to users table (future)
);
CREATE INDEX idx_log_product_warehouse ON inventory_logs(product_id, warehouse_id);
CREATE INDEX idx_log_created_at        ON inventory_logs(created_at);
