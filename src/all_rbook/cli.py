import argparse
import subprocess
import sys


def main() -> None:
    parser = argparse.ArgumentParser(prog="all-rbook")
    parser.add_argument(
        "command", choices=["serve", "mcp-stdio", "install-browser"], nargs="?", default="serve"
    )
    args = parser.parse_args()

    if args.command == "install-browser":
        raise SystemExit(subprocess.call([sys.executable, "-m", "camoufox", "fetch"]))
    if args.command == "mcp-stdio":
        from all_rbook.core.config import get_settings
        from all_rbook.mcp.server import build_mcp
        from all_rbook.services.runtime import Runtime

        build_mcp(Runtime(get_settings())).run(transport="stdio")
        return

    import uvicorn

    from all_rbook.core.config import get_settings

    settings = get_settings()
    uvicorn.run("all_rbook.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()


__all__ = ["main"]
