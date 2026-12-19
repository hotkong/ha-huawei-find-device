"""Constants for the Huawei Cloud Find Device integration."""

DOMAIN = "huawei_find"
ENTRY_TITLE = "华为云"

BASE_URL = "https://cloud.huawei.com"
EP_DEVICE_LIST = "/findDevice/getMobileDeviceList"
EP_SHARE_GRANTS = "/findDevice/getShareGrantInfo"
EP_LOCATE = "/findDevice/locate"
EP_QUERY = "/findDevice/queryLocateResult"
EP_HEARTBEAT = "/heartbeatCheck"
EP_BELL = "/findDevice/portalBellReq"
EP_STOP_BELL = "/findDevice/portalStopBellReq"

CONF_COOKIE = "cookie"
CONF_DEVICES = "devices"
CONF_AUTH_TIME = "auth_time"
CONF_GEOCODE_PROVIDER = "geocode_provider"
CONF_SCAN_INTERVAL = "scan_interval"
CONF_AMAP_KEY = "amap_key"

# Huawei account sign-in (config_flow step "account" + auth.py). The native
# login needs no browser or browserless service. The password is stored only
# when the user enables CONF_STORE_CREDENTIALS; otherwise it is used once for
# the sign-in. The device fingerprint is the identity the account gateway
# issued to this install; it is kept and re-sealed on re-auth because the
# gateway only accepts a device id it has seen before.
CONF_ACCOUNT = "account"
CONF_LOGIN_ID = "login_id"
CONF_DEVICE_ID = "device_id"
CONF_DEVICE_ID_BRIDGE = "device_id_bridge"
CONF_STORE_CREDENTIALS = "store_credentials"

# Automatic location refresh: new entries start at 15 minutes (0 = disabled).
DEFAULT_SCAN_INTERVAL = 15
MAX_SCAN_INTERVAL = 720

GEOCODE_NONE = "none"
GEOCODE_AMAP = "amap"
GEOCODE_OSM = "osm"
GEOCODE_HUAWEI = "huawei"
GEOCODE_AUTO = "auto"

# Huawei\u0027s own map service (embedded key from the web portal, no login needed)
HUAWEI_GEOCODE_URL = (
    "https://siteapi.cloud.huawei.com.cn/mapApi/v3/siteService/reverseGeocode"
)
HUAWEI_GEOCODE_KEY = (
    "CV8QPlgNpxJ1tuEj/bQ3GC+pfiOJF2tqOznakta22VByGNFk"
    "IGrLRWOkAMgf3WlKuEVEGm9FPD1LjFCMB5ce6gz4/aIm"
)

SERVICE_REFRESH = "refresh"
SERVICE_SET_COOKIE = "set_cookie"

# Ring (find my phone) parameters
RING_COOLDOWN = 30  # seconds between rings for the same device
RING_RETRIES = 1  # Huawei push delivery can fail once while the phone wakes up
RING_RETRY_DELAY = 3  # seconds before retrying a failed ring push
HW_MODEL = "noh-an00"  # x-hw-model header the portal sends

# Warn the user before the observed ~7 day session lifetime runs out
EXPIRY_WARNING_DAYS = 6

ATTR_DEVICE_ID = "device_id"
ATTR_LATITUDE = "latitude"
ATTR_LONGITUDE = "longitude"
ATTR_ACCURACY = "accuracy"
ATTR_BATTERY = "battery"
ATTR_STATUS = "status"
ATTR_ERROR = "last_error"
ATTR_COORD_SYS = "coordinate_system"
ATTR_DEVICE_TIME = "device_time"
ATTR_ADDRESS = "address"
ATTR_CHARGING = "battery_charging"
ATTR_SCREEN_LOCKED = "screen_locked"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)

# Concurrency / retry for locate requests (Huawei throttles bursts)
MAX_CONCURRENT_LOCATES = 3
LOCATE_RETRIES = 1
LOCATE_RETRY_DELAY = 2.0

# Reverse geocoding: OSM Nominatim asks for max 1 request/second
OSM_MIN_INTERVAL = 1.1
GEOCODE_CACHE_TTL = 600
# Keep the previous address when the device has not really moved
ADDRESS_KEEP_RADIUS = 300  # meters

# Bounded polling for a locate result: up to N queries, POLL_INTERVAL apart
# (6 x 2s ≈ 10s; the last query is not followed by a sleep). A fixed count
# keeps the request budget deterministic; the first response usually still
# carries the previous fix (exeResult == "-1" or a transient "900").
LOCATE_POLL_ATTEMPTS = 6
POLL_INTERVAL = 2.0

# A position whose own timestamp is older than this is flagged stale even when
# the cloud says exeResult "0" (earbuds/Tag report the last sync, not a fix).
# Battery keeps its own 6-hour threshold and is not affected by this value.
LOCATE_STALE_SECONDS = 3600

# A battery reading older than this is flagged as stale (earbuds/watches return
# the cloud's last known value when they are offline).
BATTERY_STALE_SECONDS = 6 * 3600

# Optional login engines (BROWSER_URL = browserless endpoint)
CONF_BROWSER_URL = "browser_url"
CONF_BROWSER_TOKEN = "browser_token"
# Legacy key from the standalone browserless flow. It is migrated to
# CONF_ACCOUNT on entry upgrade and is no longer written by new code.
CONF_HW_USERNAME = "username"
CONF_HW_PASSWORD = "password"
SERVICE_REFRESH_COOKIE = "refresh_cookie"
BROWSER_LOGIN_TIMEOUT = 150  # seconds for one browserless /function call
