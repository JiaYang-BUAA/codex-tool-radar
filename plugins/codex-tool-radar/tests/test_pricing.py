"""Offline pricing checks with synthetic per-request token counts."""
import unittest

from radar.pricing import estimate_usd


class PricingTests(unittest.TestCase):
    def test_standard_text_and_cache_pricing(self):
        # Each input token is ordinary, a read or a write. Output includes reasoning.
        for model, expected in [('gpt-6.3-astra', 0.096), ('gpt-6.2-sol', 0.024)]:
            with self.subTest(model=model):
                self.assertEqual(estimate_usd(model, 10_000, 2_500, 800, service_tier='default',
                                              cache_write_tokens=1_500), expected)
        self.assertEqual(estimate_usd('gpt-6.2-sol', 1_000, 0, 100), 0.003)
        self.assertEqual(estimate_usd('gpt-5-nano', 1, 1, 0), 0.000000005)
        self.assertEqual(estimate_usd('gpt-6.3-astra', 0, 0, 0), 0)

    def test_context_threshold_uses_all_input_and_reprices_entire_request(self):
        for tokens, price in [(272_000, 0.18), (272_001, 0.355004)]:
            self.assertEqual(estimate_usd('gpt-6.2-sol', tokens, 200_000, 1_000,
                                          cache_write_tokens=12_000), price)
        # The smaller model has no long-context surcharge.
        self.assertEqual(estimate_usd('gpt-5.4-mini-2026-03-17', 300_000, 10_000, 1_000), 0.22275)

    def test_documented_aliases_and_models_without_cache_discount(self):
        self.assertEqual(estimate_usd('gpt-5.6', 1_000, 0, 100), 0.008)
        self.assertEqual(estimate_usd('gpt-5.5-pro-2026-04-23', 1_000, 500, 100), 0.048)

    def test_unverified_rates_return_unknown(self):
        for model in (None, [], 'unlisted', 'gpt-5.4-2030-01-01', 'gpt-6.2-sol-custom'):
            self.assertIsNone(estimate_usd(model, 1, 0, 1))
        for tier in ('auto', 'priority', 'fast', 'ultrafast', 'flex', 'batch', 'other'):
            self.assertIsNone(estimate_usd('gpt-6.3-astra', 1, 0, 1, service_tier=tier))

    def test_missing_or_conflicting_counts_return_unknown(self):
        for inputs, reads, outputs, writes in [
                (None, 0, 1, 0), (1, None, 1, 0), (1, 0, None, 0), (1, 0, 1, None),
                (1, 2, 1, 0), (3, 2, 1, 2), (1, -1, 1, 0), (1, 0, 1, -1),
                ('1', 0, 1, 0), (1, False, 1, 0), (1, 0, 1.0, 0), (10**400, 0, 1, 0)]:
            self.assertIsNone(estimate_usd('gpt-6.3-astra', inputs, reads, outputs,
                                           cache_write_tokens=writes))
