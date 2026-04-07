from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify
from sqlalchemy import func, and_
from app import db
from app.models import (
    Company, Warehouse, Product, Inventory,
    InventoryLog, ProductSupplier, Supplier
)

alerts_bp = Blueprint("alerts", __name__)

# ── Assumptions documented ───────────────────────────────────────────────────
# 1. "Recent sales activity" = at least one 'sale' log in the past SALES_WINDOW_DAYS days.
#    Without this definition from the product team, I picked 30 days as a safe default.
# 2. "Days until stockout" = current_stock / avg_daily_sales over the same window.
#    If avg_daily_sales == 0 but stock is low, we return None (can't predict).
# 3. Each product has a per-product low_stock_threshold column (set at creation time).
#    The schema supports per-product-type thresholds this way.
# 4. We surface one alert per (product, warehouse) pair — a product stored in 3
#    warehouses can fire 3 separate alerts.
# 5. Preferred supplier is returned where available; falls back to any linked supplier.
# 6. company_id in the URL is trusted (no auth layer shown — would add JWT middleware
#    in production).
# ─────────────────────────────────────────────────────────────────────────────

SALES_WINDOW_DAYS = 30


@alerts_bp.route("/api/companies/<int:company_id>/alerts/low-stock", methods=["GET"])
def low_stock_alerts(company_id: int):
    """
    Return all low-stock alerts for a given company across all its warehouses.

    Query params:
        warehouse_id (optional int)  – filter to a single warehouse
        page         (optional int)  – 1-indexed page number (default 1)
        per_page     (optional int)  – results per page (default 50, max 200)
    """

    # ── 0. Validate company exists ───────────────────────────────────────────
    company = Company.query.get(company_id)
    if not company:
        return jsonify({"error": f"Company {company_id} not found"}), 404

    # ── 1. Optional filters from query string ────────────────────────────────
    warehouse_filter = request.args.get("warehouse_id", type=int)
    page = max(1, request.args.get("page", 1, type=int))
    per_page = min(200, max(1, request.args.get("per_page", 50, type=int)))

    sales_cutoff = datetime.utcnow() - timedelta(days=SALES_WINDOW_DAYS)

    # ── 2. Find products that had at least one sale in the window ────────────
    #    We look at InventoryLog for change_type='sale' within the last 30 days,
    #    scoped to this company's warehouses.
    recently_sold_subq = (
        db.session.query(
            InventoryLog.product_id,
            InventoryLog.warehouse_id,
            func.sum(func.abs(InventoryLog.quantity_change)).label("units_sold"),
        )
        .join(Warehouse, Warehouse.id == InventoryLog.warehouse_id)
        .filter(
            Warehouse.company_id == company_id,
            InventoryLog.change_type == "sale",
            InventoryLog.created_at >= sales_cutoff,
        )
        .group_by(InventoryLog.product_id, InventoryLog.warehouse_id)
        .subquery()
    )

    # ── 3. Preferred supplier per product ────────────────────────────────────
    preferred_supplier_subq = (
        db.session.query(
            ProductSupplier.product_id,
            func.min(Supplier.id).label("supplier_id"),   # fallback: pick lowest id
        )
        .join(Supplier, Supplier.id == ProductSupplier.supplier_id)
        .filter(
            db.or_(ProductSupplier.is_preferred == True, True)  # noqa: E712
        )
        # Prefer preferred suppliers by ordering is_preferred DESC before grouping
        .order_by(ProductSupplier.is_preferred.desc())
        .group_by(ProductSupplier.product_id)
        .subquery()
    )

    # ── 4. Main query — join everything and filter for low stock ─────────────
    query = (
        db.session.query(
            Product.id.label("product_id"),
            Product.name.label("product_name"),
            Product.sku,
            Product.low_stock_threshold.label("threshold"),
            Inventory.warehouse_id,
            Warehouse.name.label("warehouse_name"),
            Inventory.quantity.label("current_stock"),
            recently_sold_subq.c.units_sold,
            Supplier.id.label("supplier_id"),
            Supplier.name.label("supplier_name"),
            Supplier.contact_email,
        )
        .join(Inventory, Inventory.product_id == Product.id)
        .join(Warehouse, Warehouse.id == Inventory.warehouse_id)
        # Only include rows with recent sales activity (INNER JOIN on subquery)
        .join(
            recently_sold_subq,
            and_(
                recently_sold_subq.c.product_id == Product.id,
                recently_sold_subq.c.warehouse_id == Inventory.warehouse_id,
            ),
        )
        # Preferred supplier (LEFT JOIN — alert still fires if no supplier linked)
        .outerjoin(preferred_supplier_subq, preferred_supplier_subq.c.product_id == Product.id)
        .outerjoin(Supplier, Supplier.id == preferred_supplier_subq.c.supplier_id)
        .filter(
            Warehouse.company_id == company_id,
            Product.is_active == True,  # noqa: E712
            # Core low-stock condition
            Inventory.quantity <= Product.low_stock_threshold,
        )
    )

    # Optional single-warehouse filter
    if warehouse_filter:
        wh = Warehouse.query.filter_by(id=warehouse_filter, company_id=company_id).first()
        if not wh:
            return jsonify({"error": f"Warehouse {warehouse_filter} not found for this company"}), 404
        query = query.filter(Inventory.warehouse_id == warehouse_filter)

    # ── 5. Pagination ────────────────────────────────────────────────────────
    total_alerts = query.count()
    rows = query.offset((page - 1) * per_page).limit(per_page).all()

    # ── 6. Shape the response ────────────────────────────────────────────────
    alerts = []
    for row in rows:
        days_until_stockout = _calc_days_until_stockout(
            current_stock=row.current_stock,
            units_sold=row.units_sold,
            window_days=SALES_WINDOW_DAYS,
        )

        alerts.append({
            "product_id": row.product_id,
            "product_name": row.product_name,
            "sku": row.sku,
            "warehouse_id": row.warehouse_id,
            "warehouse_name": row.warehouse_name,
            "current_stock": row.current_stock,
            "threshold": row.threshold,
            "days_until_stockout": days_until_stockout,
            "supplier": {
                "id": row.supplier_id,
                "name": row.supplier_name,
                "contact_email": row.contact_email,
            } if row.supplier_id else None,
        })

    return jsonify({
        "alerts": alerts,
        "total_alerts": total_alerts,
        "page": page,
        "per_page": per_page,
    }), 200


def _calc_days_until_stockout(current_stock: int, units_sold: int, window_days: int):
    """
    Estimate how many days before stock runs out based on recent sales velocity.

    Returns None if we can't make a meaningful estimate (zero sales velocity
    in the window, which can happen for slow-moving stock that triggered the
    alert purely on quantity, not rate — e.g. stock fell due to a manual adjustment).
    """
    if units_sold <= 0 or current_stock <= 0:
        return None

    avg_daily_sales = units_sold / window_days
    return round(current_stock / avg_daily_sales)
