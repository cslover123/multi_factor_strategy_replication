#!/usr/bin/env python

"""

Generate report assets: robustness tables, figures reference, and strategy report.



Usage:

    python scripts/generate_report_assets.py --config config.yaml --skip-download

    python scripts/generate_report_assets.py --config config.yaml --report-only

"""



from __future__ import annotations



import argparse

import sys

from pathlib import Path



PROJECT_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(PROJECT_ROOT))



from src.config import load_config  # noqa: E402

from src.report_generator import generate_strategy_report  # noqa: E402



import importlib.util



_spec = importlib.util.spec_from_file_location(

    "run_robustness_mod",

    PROJECT_ROOT / "scripts" / "run_robustness.py",

)

_mod = importlib.util.module_from_spec(_spec)

_spec.loader.exec_module(_mod)  # type: ignore[union-attr]





def parse_args() -> argparse.Namespace:

    parser = argparse.ArgumentParser(description="Generate report tables and strategy report")

    parser.add_argument("--config", default="config.yaml")

    parser.add_argument("--skip-download", action="store_true")

    parser.add_argument("--refresh-data", action="store_true")

    parser.add_argument("--max-tickers", type=int, default=None)

    parser.add_argument(

        "--report-only",

        action="store_true",

        help="Skip robustness rerun; assemble report from existing results only",

    )

    parser.add_argument(

        "--no-pdf",

        action="store_true",

        help="Skip PDF export attempt",

    )

    return parser.parse_args()





def main() -> int:

    """Run robustness (optional) and generate strategy report."""

    args = parse_args()

    config = load_config(args.config)



    if not args.report_only:

        code = _mod.run_robustness(
            config_path=args.config,
            refresh_data=args.refresh_data,
            max_tickers=args.max_tickers,
        )

        if code != 0:

            return code



    if not config.get("output", {}).get("generate_report", True):

        print("Report generation disabled in config (output.generate_report=false).")

        return 0



    print("\n" + "=" * 60)

    print("Generating strategy report...")

    print("=" * 60)

    outputs = generate_strategy_report(

        args.config,

        project_root=PROJECT_ROOT,

        export_pdf_file=not args.no_pdf,

    )

    print(f"  Markdown: {outputs['markdown']}")

    if outputs.get("pdf"):

        print(f"  PDF:      {outputs['pdf']}")

    elif outputs.get("html"):

        print(f"  HTML:     {outputs['html']}  (PDF export unavailable)")



    tables = PROJECT_ROOT / config["output"]["tables_dir"]

    figures = PROJECT_ROOT / config["output"]["figures_dir"]

    print("\nReport assets:")

    print(f"  Tables:  {tables}")

    print(f"  Figures: {figures}")

    print(f"  Report:  {outputs['markdown']}")

    return 0





if __name__ == "__main__":

    sys.exit(main())

