import os

import uvicorn

from sims.app import from_env

if __name__ == "__main__":
    uvicorn.run(from_env(), host=os.environ.get("SIM_HOST", "127.0.0.1"),
                port=int(os.environ.get("SIM_PORT", "12111")), log_level="warning")  # fmt: skip
