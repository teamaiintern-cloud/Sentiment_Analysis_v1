"""Keep raw customer payloads and secrets out of application logs."""

import logging
import re

_SECRETISH = re.compile(
    r"(password|secret|token|authorization|api[_-]?key|connection string|database_url)",
    re.IGNORECASE,
)
_RAW_FIELDS = ("raw_text", "original_text", "payload", "comment_raw", "csv_body", "json_body")


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        message = str(record.getMessage())
        if _SECRETISH.search(message):
            record.msg = "[redacted log line: secret-like content omitted]"
            record.args = ()
        for field in _RAW_FIELDS:
            if field in message.lower():
                record.msg = "[redacted log line: raw payload field omitted]"
                record.args = ()
                break
        return True


def configure_logging() -> None:
    root = logging.getLogger()
    if not any(isinstance(f, RedactingFilter) for f in root.filters):
        root.addFilter(RedactingFilter())
    logging.getLogger("uvicorn.access").addFilter(RedactingFilter())
