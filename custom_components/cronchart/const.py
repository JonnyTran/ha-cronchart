from typing import TYPE_CHECKING

from homeassistant.util.hass_dict import HassKey

if TYPE_CHECKING:
    from .db import Database
    from .document import ChartCollection

DOMAIN = "cronchart"
SHOWN_CHARS = 2000
DATA_DB: HassKey["Database"] = HassKey(f"{DOMAIN}_db")
DATA_CHARTS: HassKey["ChartCollection"] = HassKey(f"{DOMAIN}_charts")
