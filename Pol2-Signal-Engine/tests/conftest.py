import os


# Existing unit fixtures use the pre-v1 flat wire format. Production adapters
# created through from_env explicitly disable that compatibility parser.
os.environ.setdefault("POL2_ALLOW_LEGACY_WIRE", "1")
