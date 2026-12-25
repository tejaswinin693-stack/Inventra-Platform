import os
from pathlib import Path
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent


class Config:
    """Base configuration for StockSphere."""

    SECRET_KEY = os.environ.get("SECRET_KEY", "stocksphere-dev-secret-key-change-in-prod")
    DATABASE_URL = os.environ.get("DATABASE_URL", "")
    SQLITE_FALLBACK_PATH = str(BASE_DIR / "stocksphere_local.db")
    MAX_CONTENT_LENGTH = 5 * 1024 * 1024  # 5 MB upload safety cap
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.environ.get("SESSION_COOKIE_SECURE", "").lower() in ("1", "true", "yes")
    PREFERRED_URL_SCHEME = os.environ.get("PREFERRED_URL_SCHEME", "http")

    # Supported retail categories across grocery, stationery, and general retail
    RETAIL_CATEGORIES = [
        "Grocery - Rice & Grains",
        "Grocery - Pulses & Spices",
        "Grocery - Milk & Dairy",
        "Grocery - Vegetables & Fruits",
        "Grocery - Snacks & Beverages",
        "Grocery - Household Essentials",
        "Stationery - Notebooks & Paper",
        "Stationery - Pens & Pencils",
        "Stationery - Office Supplies",
        "Stationery - Files & Folders",
        "Stationery - Art & Instruments",
        "General Retail",
    ]

    DEFAULT_CATEGORIES = {
        "Grocery": [
            "Rice",
            "Pulses",
            "Milk & Dairy",
            "Vegetables",
            "Fruits",
            "Snacks",
            "Beverages",
            "Household Essentials",
        ],
        "Stationery": [
            "Books",
            "Notebooks",
            "Pens",
            "Pencils",
            "Paper",
            "Office Supplies",
            "Art Supplies",
            "Other Stationery",
        ],
    }

    MEASUREMENT_UNITS = [
        "Piece",
        "Packet",
        "Bottle",
        "Box",
        "Kilogram",
        "Gram",
        "Litre",
        "Millilitre",
        "Dozen",
    ]
    USER_ROLES = ["admin", "manager", "cashier"]
