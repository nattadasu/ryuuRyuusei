import logging
import os
import sys
import unittest

import interactions as ipy

try:
    from modules.interactions_patches import (
        InteractionsLogFilter,
        apply_interactions_suppressions,
        install_interactions_log_filter,
        sentry_before_send,
    )
except ImportError:
    sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
    from modules.interactions_patches import (
        InteractionsLogFilter,
        apply_interactions_suppressions,
        install_interactions_log_filter,
        sentry_before_send,
    )

from interactions.models.discord.enums import EmbedType


class InteractionsPatchesTest(unittest.TestCase):
    """Tests for interactions.py log suppression and enum compatibility patches."""

    def setUp(self) -> None:
        self.log_filter = InteractionsLogFilter()

    @staticmethod
    def _make_record(level: int, msg: str) -> logging.LogRecord:
        return logging.LogRecord(
            name="interactions",
            level=level,
            pathname="enums.py",
            lineno=130,
            msg=msg,
            args=(),
            exc_info=None,
        )

    def test_suppresses_enum_mismatch_warning(self) -> None:
        record = self._make_record(
            logging.WARNING,
            "Class `AuditLogEventType` received an invalid and unexpected value `211`, "
            "a new enum item will be created to represent this value. "
            "Please update interactions.py or report this issue on GitHub - "
            "https://github.com/interactions-py/interactions.py/issues",
        )
        self.assertFalse(self.log_filter.filter(record))

    def test_suppresses_unsupported_channel_type_error(self) -> None:
        record = self._make_record(
            logging.ERROR,
            "Unsupported channel type for {'type': 20, 'name': 'server-hub'} (20).",
        )
        self.assertFalse(self.log_filter.filter(record))

    def test_allows_other_logs(self) -> None:
        heartbeat_record = self._make_record(
            logging.WARNING,
            "Heartbeat has not been acknowledged for 41.25 seconds, likely zombied connection. Reconnect!",
        )
        error_record = self._make_record(
            logging.ERROR,
            "Error in command `anime`: something went wrong",
        )
        self.assertTrue(self.log_filter.filter(heartbeat_record))
        self.assertTrue(self.log_filter.filter(error_record))

    def test_install_filter_is_idempotent(self) -> None:
        test_logger = logging.getLogger("test.interactions.idempotent")
        test_logger.filters.clear()
        install_interactions_log_filter(test_logger)
        install_interactions_log_filter(test_logger)
        self.assertEqual(len(test_logger.filters), 1)

    def test_embed_type_components_supported(self) -> None:
        apply_interactions_suppressions(logging.getLogger("test.interactions.embed"))
        embed = ipy.Embed.from_dict({"type": "components", "title": "Components V2"})
        self.assertIsInstance(embed.type, EmbedType)
        self.assertEqual(embed.type.value, "components")

    def test_embed_type_non_string_still_raises(self) -> None:
        apply_interactions_suppressions(logging.getLogger("test.interactions.embed"))
        with self.assertRaises(ValueError):
            EmbedType(12345)

    def test_sentry_drops_suppressed_log_record(self) -> None:
        record = self._make_record(
            logging.ERROR,
            "Unsupported channel type for {'type': 20} (20).",
        )
        event = {"logentry": {"message": record.getMessage()}}
        self.assertIsNone(sentry_before_send(event, {"log_record": record}))

    def test_sentry_drops_suppressed_embed_type_exception(self) -> None:
        err = ValueError("'components' is not a valid EmbedType")
        event = {"exception": {"values": [{"type": "ValueError", "value": str(err)}]}}
        hint = {"exc_info": (ValueError, err, None)}
        self.assertIsNone(sentry_before_send(event, hint))

    def test_sentry_allows_normal_event(self) -> None:
        err = RuntimeError("unexpected failure")
        event = {"exception": {"values": [{"type": "RuntimeError", "value": str(err)}]}}
        hint = {"exc_info": (RuntimeError, err, None)}
        self.assertEqual(sentry_before_send(event, hint), event)


if __name__ == "__main__":
    unittest.main(verbosity=2)
