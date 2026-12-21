"""US$ per million tokens, for cost per task.

Sources:
- Claude Haiku 5.5 (prompts up to 100K tokens) and Sonnet 5.5: Anthropic API prices,
  checked 2026-12-08 (not available to this account on Bedrock yet).
- The Bedrock models: AWS's public price list for us-east-2, standard on-demand tier
  (offers AmazonBedrock and AmazonBedrockFoundationModels), checked 2026-12-21.

The scripted fake model has no price: its runs are priced as Haiku 5.5 on estimated token
counts, only to exercise the report.
"""

PRICES: dict[str, tuple[float, float]] = {  # model -> (input, output) per MTok
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-sonnet-5-5": (2.00, 10.00),
    "gpt-oss-120b": (0.15, 0.60),
    "qwen3-235b": (0.22, 0.88),
    "mistral-large-3": (0.50, 1.50),
    "deepseek-v3.2": (0.62, 1.85),
}
PRICE_AS = {"fake-scripted": "claude-haiku-5-5"}


def cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    price_in, price_out = PRICES[PRICE_AS.get(model, model)]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000
