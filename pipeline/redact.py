"""Keep API keys out of published error text."""
import os
import re

KEY_NAMES = ["EIA_API_KEY", "ENTSOE_API_KEY", "EMBER_API_KEY", "ELECTRICITYMAPS_API_KEY"]


def redact(text):
    for name in KEY_NAMES:
        key = os.environ.get(name)
        if key:
            text = text.replace(key, "***")
    return re.sub(r"(api_key|securityToken|token)=[^&\s]+", r"\1=***", text)
