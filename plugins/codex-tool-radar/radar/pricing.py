"""Offline estimates of Standard text API costs, in USD.

Rates checked 2026-12-17 against https://developers.openai.com/api/docs/pricing
and https://developers.openai.com/api/docs/models/ (individual model pages).
Token counts follow https://developers.openai.com/api/docs/guides/prompt-caching.
"""

# USD per million ordinary input, cached input and output tokens respectively.
# Models with a separate write price use 30-minute retention in Radar.
_WRITE_RATES = {
    'gpt-6.3-astra': (8, 0.40, 40),
    'gpt-6.2-astra': (8, 0.40, 40),
    'gpt-6.2-sol': (2, 0.10, 10),
    'gpt-6.1-sol': (2, 0.10, 10),
    'gpt-6.1-terra': (1, 0.05, 5),
    'gpt-6-astra': (10, 1, 50),
    'gpt-6-sol': (2, 0.20, 10),
    'gpt-6-luna': (0.10, 0.01, 0.50),
    'gpt-5.6-sol': (5, 0.50, 30),
    'gpt-5.6-terra': (2, 0.20, 12),
    'gpt-5.6-luna': (0.20, 0.02, 1.20),
}
_LONG_CONTEXT = {
    **_WRITE_RATES,
    'gpt-5.5': (5, 0.50, 30),
    'gpt-5.5-pro': (30, 30, 180),
    'gpt-5.4': (2.50, 0.25, 15),
    'gpt-5.4-pro': (30, 30, 180),
}
_RATES = {
    **_LONG_CONTEXT,
    'gpt-5.4-mini': (0.75, 0.075, 4.50),
    'gpt-5.4-nano': (0.20, 0.02, 1.25),
    'gpt-5.3-codex': (1.75, 0.175, 14),
    'gpt-5.2-codex': (1.75, 0.175, 14),
    'gpt-5.2': (1.75, 0.175, 14),
    'gpt-5.2-pro': (21, 21, 168),
    'gpt-5.1': (1.25, 0.125, 10),
    'gpt-5.1-codex': (1.25, 0.125, 10),
    'gpt-5.1-codex-max': (1.25, 0.125, 10),
    'gpt-5.1-codex-mini': (0.25, 0.025, 2),
    'gpt-5': (1.25, 0.125, 10),
    'gpt-5-codex': (1.25, 0.125, 10),
    'gpt-5-mini': (0.25, 0.025, 2),
    'gpt-5-nano': (0.05, 0.005, 0.40),
    'gpt-4.1': (2, 0.50, 8),
    'gpt-4.1-mini': (0.40, 0.10, 1.60),
    'gpt-4.1-nano': (0.10, 0.025, 0.40),
    'gpt-4o': (2.50, 1.25, 10),
    'gpt-4o-mini': (0.15, 0.075, 0.60),
}

# Only verified aliases. An arbitrary date suffix can denote a different rate.
_ALIASES = {
    'gpt-5.6': 'gpt-5.6-sol',
    'gpt-5.5-2026-04-23': 'gpt-5.5',
    'gpt-5.5-pro-2026-04-23': 'gpt-5.5-pro',
    'gpt-5.4-2026-03-05': 'gpt-5.4',
    'gpt-5.4-pro-2026-03-05': 'gpt-5.4-pro',
    'gpt-5.4-mini-2026-03-17': 'gpt-5.4-mini',
    'gpt-5.4-nano-2026-03-17': 'gpt-5.4-nano',
    'gpt-5.2-2025-12-11': 'gpt-5.2',
    'gpt-5.2-pro-2025-12-11': 'gpt-5.2-pro',
    'gpt-5.1-2025-11-13': 'gpt-5.1',
    'gpt-5-2025-08-07': 'gpt-5',
    'gpt-5-mini-2025-08-07': 'gpt-5-mini',
    'gpt-5-nano-2025-08-07': 'gpt-5-nano',
    'gpt-4.1-2025-04-14': 'gpt-4.1',
    'gpt-4.1-mini-2025-04-14': 'gpt-4.1-mini',
    'gpt-4.1-nano-2025-04-14': 'gpt-4.1-nano',
    'gpt-4o-2024-08-06': 'gpt-4o',
    'gpt-4o-2024-11-20': 'gpt-4o',
    'gpt-4o-mini-2024-07-18': 'gpt-4o-mini',
}


def estimate_usd(model, input_tokens, cached_input_tokens, output_tokens, *,
                 service_tier=None, cache_write_tokens=0) -> float | None:
    """Price one call. Input includes cache reads/writes, output includes reasoning.

    With no tier or write count, estimate Standard rates and treat unreported
    writes as ordinary input. Subscription usage gets an API equivalent only.
    """
    if not isinstance(model, str) or service_tier not in (None, 'default', 'standard'):
        return None
    model = _ALIASES.get(model, model)
    if model not in _RATES:
        return None
    counts = (input_tokens, cached_input_tokens, output_tokens, cache_write_tokens)
    if any(type(n) is not int or not 0 <= n <= 9_007_199_254_740_991 for n in counts):
        return None
    ordinary = input_tokens - cached_input_tokens - cache_write_tokens
    if ordinary < 0:
        return None

    base, cached, output = _RATES[model]
    if model in _LONG_CONTEXT and input_tokens > 272_000:
        # The higher rates apply to the entire request, including cache tokens.
        base, cached, output = 2 * base, 2 * cached, 1.5 * output
    write = 1.25 * base if model in _WRITE_RATES else base
    cost = (ordinary * base + cached_input_tokens * cached +
            cache_write_tokens * write + output_tokens * output)
    return round(cost / 1_000_000, 9)
