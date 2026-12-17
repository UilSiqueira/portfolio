"""One question through the real answer path and Claude Platform on AWS (ADR-0017), from
this machine, before the model is switched on in the stack (`make smoke-claude`).

Uses the local snapshot (`make ingest`), BM25 retrieval and the author's AWS credentials
(`aws login --profile portfolio`); needs the workspace id and the model:

    make smoke-claude WORKSPACE=wrkspc_... MODEL=claude-haiku-5-5

One model call: a fraction of a US cent. Prints the kind of answer, the text, the sources
and the notice, plus the masked trace line the Lambda would log; never the credentials.
"""

import os
import sys

from legal_chat import app
from legal_chat.generation.claude import Claude

QUESTION = "Comprei um celular pela internet e me arrependi. O que a lei diz sobre devolver?"


def main() -> None:
    model = os.environ.get("LEGAL_CHAT_MODEL", "").strip()
    if not model or not os.environ.get("ANTHROPIC_AWS_WORKSPACE_ID"):
        sys.exit("set MODEL and WORKSPACE: make smoke-claude WORKSPACE=wrkspc_... MODEL=...")
    service = app.Service(app.DATA_DIR, generate=Claude(model))
    service.allow_model = lambda: None  # no daily ceiling here: one call
    data = service.ask(sys.argv[1] if len(sys.argv) > 1 else QUESTION, "pt")
    print(f"\nkind: {data['kind']} ({data['reason'] or 'ok'})\n\n{data['text']}\n")
    for source in data["sources"]:
        print(f"- {source['label']}")
    print(f"\n{data['notice']}")


if __name__ == "__main__":
    main()
