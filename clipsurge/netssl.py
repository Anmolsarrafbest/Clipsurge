# Copyright (c) 2026 unlimitedera. All Rights Reserved.
"""One place that decides which certificates Clipsurge trusts for web requests made with Python's built-in downloader.
Uses the Windows certificate store (what browsers and curl use), so it also works behind antivirus web scanning or a
company proxy. Falls back to certifi, then to Python's default."""
import ssl
_ctx = None

def context():
    global _ctx
    if _ctx is None:
        try:
            import truststore
            _ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        except Exception:
            try:
                import certifi
                _ctx = ssl.create_default_context(cafile=certifi.where())
            except Exception:
                _ctx = ssl.create_default_context()
    return _ctx
