"""
Suppression and compatibility patches for ``interactions.py``.

Filters out harmless upstream warnings/errors caused by newer Discord API
payloads (e.g., unknown ``AuditLogEventType`` values, unsupported channel
types such as type 20 ``server-hub``) and patches ``EmbedType`` so unknown
embed types like ``"components"`` do not crash message/reaction event tasks.
"""

import logging
from typing import Any

from interactions.client import const as ipy_const
from interactions.models.discord.enums import EmbedType

_FILTER_ATTR = "_ryuu_interactions_log_filter"
_EMBED_PATCH_ATTR = "_ryuu_embed_type_patched"


def is_suppressed_log_message(message: str) -> bool:
    """
    Return ``True`` if a log message matches a suppressed ``interactions.py`` pattern.

    Args:
        message: Formatted log message text.

    Returns:
        ``True`` if the message should be suppressed, ``False`` otherwise.
    """
    if (
        "received an invalid and unexpected value" in message
        and "Please update interactions.py or report this issue on GitHub" in message
    ):
        return True

    return message.startswith("Unsupported channel type for ")


class InteractionsLogFilter(logging.Filter):
    """Filter out known harmless ``interactions.py`` log noise."""

    def filter(self, record: logging.LogRecord) -> bool:
        """
        Return ``False`` for suppressed ``interactions.py`` log messages.

        Args:
            record: Log record emitted by the ``interactions`` logger.

        Returns:
            ``True`` if the record should be logged, ``False`` to suppress it.
        """
        return not is_suppressed_log_message(record.getMessage())


def patch_embed_type() -> None:
    """
    Add a ``_missing_`` fallback to ``EmbedType`` for unknown Discord embed types.

    Discord sends ``type: "components"`` for newer component-based embeds, which
    raises ``ValueError: 'components' is not a valid EmbedType`` in
    ``interactions.py`` 5.15.0 during message/reaction caching.
    """
    if getattr(EmbedType, _EMBED_PATCH_ATTR, False):
        return

    @classmethod  # type: ignore[misc]
    def _missing(cls: type[EmbedType], value: Any) -> EmbedType | None:
        if not isinstance(value, str):
            return None
        pseudo = object.__new__(cls)
        pseudo._name_ = f"UNKNOWN_{value.upper()}"
        pseudo._value_ = value
        return cls._value2member_map_.setdefault(value, pseudo)

    EmbedType._missing_ = _missing  # type: ignore[method-assign]
    setattr(EmbedType, _EMBED_PATCH_ATTR, True)


def install_interactions_log_filter(logger: logging.Logger | None = None) -> None:
    """
    Attach :class:`InteractionsLogFilter` to the ``interactions`` logger once.

    Args:
        logger: Optional logger instance. Defaults to ``interactions.client.const.get_logger()``.
    """
    target_logger = logger or ipy_const.get_logger()
    if any(getattr(f, _FILTER_ATTR, False) for f in target_logger.filters):
        return

    log_filter = InteractionsLogFilter()
    setattr(log_filter, _FILTER_ATTR, True)
    target_logger.addFilter(log_filter)


def sentry_before_send(
    event: dict[str, Any], hint: dict[str, Any]
) -> dict[str, Any] | None:
    """
    Sentry ``before_send`` hook that drops suppressed ``interactions.py`` events.

    Wraps ``interactions.ext.sentry.default_sentry_filter`` so suppressed log
    records or ``EmbedType`` exceptions are never forwarded to Sentry.

    Args:
        event: Sentry event payload.
        hint: Sentry event hint dictionary.

    Returns:
        The event dictionary if it should be sent, or ``None`` to drop it.
    """
    if "log_record" in hint:
        record: logging.LogRecord = hint["log_record"]
        if is_suppressed_log_message(record.getMessage()):
            return None

    if "exc_info" in hint:
        _, exc_value, _ = hint["exc_info"]
        if isinstance(exc_value, ValueError) and "is not a valid EmbedType" in str(
            exc_value
        ):
            return None

    event_message = (
        event.get("logentry", {}).get("message") or event.get("message") or ""
    )
    if isinstance(event_message, str) and is_suppressed_log_message(event_message):
        return None

    from interactions.ext.sentry import default_sentry_filter

    return default_sentry_filter(event, hint)


def apply_interactions_suppressions(logger: logging.Logger | None = None) -> None:
    """
    Apply all ``interactions.py`` log suppressions and enum compatibility patches.

    Args:
        logger: Optional logger instance to attach the log filter to.
    """
    patch_embed_type()
    install_interactions_log_filter(logger)
