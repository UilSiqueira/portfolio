"""US$ per million tokens, for cost per task.

Source: Anthropic API prices for Claude Haiku 5.5 (prompts up to 100K tokens) and Claude
Sonnet 5.5, checked 2026-12-08. Bedrock prices may differ: check before the bake-off
(slice 4). The scripted fake model has no price: its runs are priced as Haiku 5.5 on
estimated token counts, only to exercise the report.
"""

PRICES: dict[str, tuple[float, float]] = {  # model -> (input, output) per MTok
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
}
PRICE_AS = {"fake-scripted": "claude-haiku-5-5"}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES[PRICE_AS.get(model, model)]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
