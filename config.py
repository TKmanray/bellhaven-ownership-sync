import os

SITE_BASE = os.environ.get("BH_SITE_BASE", "https://analyst-assessment-production.up.railway.app")
API_BASE = os.environ.get("BH_API_BASE", f"{SITE_BASE}/api/v1")
API_TOKEN = os.environ.get("BH_API_TOKEN", "")
CRM_BROWSER = f"{SITE_BASE}/crm/{API_TOKEN}/accounts"
DB_PATH = os.environ.get("BH_DB_PATH", os.path.join(os.path.dirname(__file__), "state.db"))
