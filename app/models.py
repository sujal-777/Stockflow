from datetime import datetime
from decimal import Decimal
from app import db


class Company(db.Model):
    __tablename__ = "companies"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    warehouses = db.relationship("Warehouse", back_populates="company", lazy="dynamic")
    suppliers = db.relationship("Supplier", back_populates="company", lazy="dynamic")


class Warehouse(db.Model):
    __tablename__ = "warehouses"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    location = db.Column(db.String(500), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    company = db.relationship("Company", back_populates="warehouses")
    inventory = db.relationship("Inventory", back_populates="warehouse", lazy="dynamic")

    __table_args__ = (
        db.Index("idx_warehouse_company", "company_id"),
    )


class Supplier(db.Model):
    __tablename__ = "suppliers"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    contact_email = db.Column(db.String(255), nullable=True)
    contact_phone = db.Column(db.String(50), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    company = db.relationship("Company", back_populates="suppliers")
    products = db.relationship("ProductSupplier", back_populates="supplier", lazy="dynamic")


class Product(db.Model):
    __tablename__ = "products"

    id = db.Column(db.Integer, primary_key=True)
    company_id = db.Column(db.Integer, db.ForeignKey("companies.id", ondelete="CASCADE"), nullable=False)
    name = db.Column(db.String(255), nullable=False)
    sku = db.Column(db.String(100), nullable=False, unique=True)  # globally unique
    description = db.Column(db.Text, nullable=True)
    price = db.Column(db.Numeric(10, 2), nullable=False)           # Numeric avoids float rounding
    low_stock_threshold = db.Column(db.Integer, nullable=False, default=10)
    is_bundle = db.Column(db.Boolean, default=False, nullable=False)
    is_active = db.Column(db.Boolean, default=True, nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    inventory = db.relationship("Inventory", back_populates="product", lazy="dynamic")
    suppliers = db.relationship("ProductSupplier", back_populates="product", lazy="dynamic")
    bundle_items = db.relationship(
        "BundleItem", foreign_keys="BundleItem.bundle_product_id",
        back_populates="bundle", lazy="dynamic"
    )

    __table_args__ = (
        db.Index("idx_product_company", "company_id"),
        db.Index("idx_product_sku", "sku"),
    )


class ProductSupplier(db.Model):
    """Many-to-many between products and suppliers."""
    __tablename__ = "product_suppliers"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    supplier_id = db.Column(db.Integer, db.ForeignKey("suppliers.id", ondelete="CASCADE"), nullable=False)
    supplier_sku = db.Column(db.String(100), nullable=True)   # supplier's own SKU for this product
    lead_time_days = db.Column(db.Integer, nullable=True)
    is_preferred = db.Column(db.Boolean, default=False)

    product = db.relationship("Product", back_populates="suppliers")
    supplier = db.relationship("Supplier", back_populates="products")

    __table_args__ = (
        db.UniqueConstraint("product_id", "supplier_id", name="uq_product_supplier"),
    )


class BundleItem(db.Model):
    """Tracks which products make up a bundle product."""
    __tablename__ = "bundle_items"

    id = db.Column(db.Integer, primary_key=True)
    bundle_product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    component_product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=1)

    bundle = db.relationship("Product", foreign_keys=[bundle_product_id], back_populates="bundle_items")
    component = db.relationship("Product", foreign_keys=[component_product_id])

    __table_args__ = (
        db.UniqueConstraint("bundle_product_id", "component_product_id", name="uq_bundle_component"),
    )


class Inventory(db.Model):
    __tablename__ = "inventory"

    id = db.Column(db.Integer, primary_key=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="CASCADE"), nullable=False)
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouses.id", ondelete="CASCADE"), nullable=False)
    quantity = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    product = db.relationship("Product", back_populates="inventory")
    warehouse = db.relationship("Warehouse", back_populates="inventory")

    __table_args__ = (
        db.UniqueConstraint("product_id", "warehouse_id", name="uq_inventory_product_warehouse"),
        db.Index("idx_inventory_warehouse", "warehouse_id"),
        db.Index("idx_inventory_product", "product_id"),
    )


class InventoryLog(db.Model):
    """Audit trail for every inventory change."""
    __tablename__ = "inventory_logs"

    id = db.Column(db.Integer, primary_key=True)
    inventory_id = db.Column(db.Integer, db.ForeignKey("inventory.id", ondelete="SET NULL"), nullable=True)
    product_id = db.Column(db.Integer, db.ForeignKey("products.id", ondelete="SET NULL"), nullable=True)
    warehouse_id = db.Column(db.Integer, db.ForeignKey("warehouses.id", ondelete="SET NULL"), nullable=True)
    change_type = db.Column(db.String(50), nullable=False)   # 'sale', 'restock', 'adjustment', 'transfer'
    quantity_before = db.Column(db.Integer, nullable=False)
    quantity_change = db.Column(db.Integer, nullable=False)   # negative = reduction
    quantity_after = db.Column(db.Integer, nullable=False)
    reference_id = db.Column(db.String(100), nullable=True)  # e.g. order ID, PO number
    notes = db.Column(db.Text, nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    created_by = db.Column(db.Integer, nullable=True)        # user_id if auth is added later

    __table_args__ = (
        db.Index("idx_log_product_warehouse", "product_id", "warehouse_id"),
        db.Index("idx_log_created_at", "created_at"),
    )
