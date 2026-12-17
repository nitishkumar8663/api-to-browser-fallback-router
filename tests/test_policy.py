"""Routing policy: fallback triggers only on the defined set."""

from __future__ import annotations

import unittest

from fbrouter.fetch_leg import FetchOutcome
from fbrouter.policy import DEFAULT_FALLBACK_TRIGGERS, RoutingPolicy


def _outcome(kind: str) -> FetchOutcome:
    return FetchOutcome(url="http://x/", kind=kind, status=200, body="",
                        elapsed_ms=1.0)


class TestDefaultPolicy(unittest.TestCase):
    def test_never_falls_back_on_success(self):
        policy = RoutingPolicy()
        self.assertIsNone(policy.fallback_reason(_outcome("ok")))

    def test_falls_back_on_each_default_trigger(self):
        policy = RoutingPolicy()
        for kind in ("not_found", "blocked", "timeout",
                     "marker_missing", "empty_body"):
            self.assertEqual(policy.fallback_reason(_outcome(kind)), kind,
                             f"{kind} should trigger fallback")

    def test_default_trigger_set_is_exactly_the_defined_five(self):
        self.assertEqual(set(DEFAULT_FALLBACK_TRIGGERS),
                         {"not_found", "blocked", "timeout",
                          "marker_missing", "empty_body"})

    def test_no_fallback_on_connection_error_by_default(self):
        # The host is unreachable; a browser on the same machine would
        # fail the same way. The failure stands.
        self.assertIsNone(
            RoutingPolicy().fallback_reason(_outcome("connection_error")))

    def test_no_fallback_on_other_http_errors_by_default(self):
        self.assertIsNone(
            RoutingPolicy().fallback_reason(_outcome("http_error")))

    def test_trigger_set_is_extendable(self):
        policy = RoutingPolicy(
            fallback_triggers=frozenset(
                set(DEFAULT_FALLBACK_TRIGGERS) | {"connection_error"}))
        self.assertEqual(
            policy.fallback_reason(_outcome("connection_error")),
            "connection_error")

    def test_trigger_set_is_restrictable(self):
        policy = RoutingPolicy(fallback_triggers=frozenset({"not_found"}))
        self.assertIsNone(policy.fallback_reason(_outcome("blocked")))
        self.assertEqual(policy.fallback_reason(_outcome("not_found")),
                         "not_found")


class TestPolicyValidation(unittest.TestCase):
    def test_zero_browser_attempts_rejected(self):
        with self.assertRaises(ValueError):
            RoutingPolicy(max_browser_attempts=0)

    def test_negative_timeout_rejected(self):
        with self.assertRaises(ValueError):
            RoutingPolicy(fetch_timeout_s=0)
        with self.assertRaises(ValueError):
            RoutingPolicy(browser_timeout_s=-1)

    def test_unknown_trigger_rejected(self):
        with self.assertRaises(ValueError):
            RoutingPolicy(fallback_triggers=frozenset({"nope"}))

    def test_defaults(self):
        policy = RoutingPolicy()
        self.assertEqual(policy.max_browser_attempts, 2)
        self.assertEqual(policy.fetch_timeout_s, 10.0)
        self.assertEqual(policy.browser_timeout_s, 30.0)
        self.assertIsNone(policy.expected_marker)

    def test_to_dict_is_inspectable(self):
        data = RoutingPolicy(expected_marker="PRICE").to_dict()
        self.assertEqual(data["expected_marker"], "PRICE")
        self.assertEqual(data["max_browser_attempts"], 2)
        self.assertIn("not_found", data["fallback_triggers"])


if __name__ == "__main__":
    unittest.main()
