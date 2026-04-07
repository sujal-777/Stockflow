from flask import Flask
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def create_app(config=None):
    app = Flask(__name__)

    app.config["SQLALCHEMY_DATABASE_URI"] = "postgresql://user:pass@localhost/stockflow"
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False

    if config:
        app.config.update(config)

    db.init_app(app)

    from app.routes.products import products_bp
    from app.routes.alerts import alerts_bp

    app.register_blueprint(products_bp)
    app.register_blueprint(alerts_bp)

    return app
