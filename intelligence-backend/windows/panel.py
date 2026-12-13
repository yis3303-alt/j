"""Serve the built dashboard and its API strictly on loopback."""

import argparse
import sys
from pathlib import Path

import uvicorn
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--build", type=Path, required=True)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.config import settings
    from app.main import app

    if settings.demo_mode or not (args.build / "index.html").is_file():
        raise SystemExit("Live mode and a built dashboard are required.")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    app.mount("/", StaticFiles(directory=args.build, html=True))
    uvicorn.run(app, host="127.0.0.1", port=3000, access_log=False)


if __name__ == "__main__":
    main()
