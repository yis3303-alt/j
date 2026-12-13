import logging

import httpx


def _redact_urls(record):
    # HTTPX logs complete request URLs at INFO, including Feed tokens and bot keys.
    if isinstance(record.args, tuple):
        record.args = tuple("[redacted URL]" if isinstance(arg, httpx.URL) else arg for arg in record.args)
    return True


logging.getLogger("httpx").addFilter(_redact_urls)


def outbound_client(timeout):
    # Only the configured endpoint is authorized. Do not follow a redirect to another URL.
    return httpx.AsyncClient(timeout=timeout, follow_redirects=False)
