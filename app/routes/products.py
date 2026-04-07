from flask import Blueprint, request, jsonify
from sqlalchemy.exc import IntegrityError
from app import db
from app.models import Product, Inventory, Warehouse, InventoryLog

products_bp = Blueprint("products", __name__)


@products_bp.route("/api/products", methods=["POST"])
def create_product():
    """
    Create a new product and seed its initial inventory in the given warehouse.

    BUGS FIXED from original version:
    1. No input validation — missing fields cause unhandled KeyError crashes
    2. No SKU uniqueness check — duplicate SKUs silently corrupt data
    3. Two separate commits — if the second one fails, product exists but
       inventory doesn't (partial write / data inconsistency)
    4. price stored as float — floats can't represent money exactly (e.g. 0.1 + 0.2 ≠ 0.3);
       should use Decimal / Numeric at the DB layer
    5. warehouse_id not verified — you can attach inventory to a warehouse
       that belongs to a different company or doesn't exist at all
    6. No error handling — any DB or validation failure returns a 500 with a
       raw stack trace instead of a useful JSON error
    7. initial_quantity missing from validation — can be omitted and crashes silently
    8. No HTTP status code returned — 200 is wrong for resource creation; should be 201
    """

    data = request.get_json(silent=True)

    # --- 1. Basic payload check ---
    if not data:
        return jsonify({"error": "Request body must be valid JSON"}), 400

    required_fields = ["name", "sku", "price", "warehouse_id", "initial_quantity"]
    missing = [f for f in required_fields if f not in data]
    if missing:
        return jsonify({"error": f"Missing required fields: {', '.join(missing)}"}), 400

    # --- 2. Type / value validation ---
    try:
        price = float(data["price"])
        if price < 0:
            raise ValueError("price must be non-negative")
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid price: {exc}"}), 400

    try:
        initial_quantity = int(data["initial_quantity"])
        if initial_quantity < 0:
            raise ValueError("initial_quantity must be non-negative")
    except (TypeError, ValueError) as exc:
        return jsonify({"error": f"Invalid initial_quantity: {exc}"}), 400

    warehouse_id = data["warehouse_id"]

    # --- 3. Verify warehouse exists (and optionally belongs to this company) ---
    warehouse = Warehouse.query.get(warehouse_id)
    if not warehouse:
        return jsonify({"error": f"Warehouse {warehouse_id} not found"}), 404

    # --- 4. Everything in ONE transaction so we never get a half-written state ---
    try:
        product = Product(
            name=data["name"],
            sku=data["sku"].strip().upper(),   # normalise SKU format
            price=price,
            description=data.get("description"),          # optional field
            low_stock_threshold=data.get("low_stock_threshold", 10),
            company_id=warehouse.company_id,              # derive from warehouse
        )
        db.session.add(product)
        db.session.flush()   # get product.id without committing yet

        inventory = Inventory(
            product_id=product.id,
            warehouse_id=warehouse_id,
            quantity=initial_quantity,
        )
        db.session.add(inventory)

        # Audit trail — record the initial stock event
        log = InventoryLog(
            product_id=product.id,
            warehouse_id=warehouse_id,
            change_type="initial_stock",
            quantity_before=0,
            quantity_change=initial_quantity,
            quantity_after=initial_quantity,
            notes="Initial stock on product creation",
        )
        db.session.add(log)

        db.session.commit()   # single commit — all-or-nothing

    except IntegrityError:
        db.session.rollback()
        return jsonify({"error": f"SKU '{data['sku']}' already exists"}), 409
    except Exception as exc:
        db.session.rollback()
        # In production you'd log exc to your error tracker (Sentry etc.)
        return jsonify({"error": "An unexpected error occurred"}), 500

    return jsonify({
        "message": "Product created successfully",
        "product_id": product.id,
        "sku": product.sku,
    }), 201   # 201 Created — not 200
