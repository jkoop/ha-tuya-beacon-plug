"""Constants for the Tuya Beacon Plug integration."""

DOMAIN = "tuya_beacon_plug"
PLATFORMS = ["switch"]

CONF_LOCAL_KEY = "local_key"
CONF_BEACON_KEY = "beacon_key"
CONF_NODE_ID = "node_id"
CONF_ADDRESS = "address"

ADVERTISE_SECONDS = 2.0
TRAIN_TIMEOUT_SECONDS = 90
STORE_KEY = f"{DOMAIN}.sequence"
STORE_VERSION = 1
