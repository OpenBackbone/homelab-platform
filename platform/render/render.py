"""Validate and render instance config into generated artifacts."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

if __package__:
    from . import render_constants as constants
    from . import render_emitters
    from . import render_schema
else:
    import render_constants as constants
    import render_emitters
    import render_schema


def parse_arguments(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line arguments for the config renderer."""
    parser = argparse.ArgumentParser(
        description="Validate and render the homelab instance config."
    )
    parser.add_argument(
        "--config",
        required=True,
        type=Path,
        help="Instance config directory (instance.yaml, hosts.yaml, ...).",
    )
    parser.add_argument(
        "--out",
        type=Path,
        help="Directory to write rendered artifacts into.",
    )
    parser.add_argument(
        "--validate",
        action="store_true",
        help="Validate the config and exit without writing files.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run validation and optional rendering."""
    arguments = parse_arguments(argv)
    try:
        config = render_schema.load_config(arguments.config)
        if arguments.validate and arguments.out is None:
            print(f"ok: validated {arguments.config}")
            return 0
        outputs = render_emitters.render_all(config)
        if arguments.out is not None:
            written = render_emitters.write_outputs(outputs, arguments.out)
            for relative_path in written:
                print(f"wrote: {arguments.out / relative_path}")
        return 0
    except (render_schema.ConfigError, render_emitters.OutputError) as error:
        print(f"{constants.ERROR_PREFIX} {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
