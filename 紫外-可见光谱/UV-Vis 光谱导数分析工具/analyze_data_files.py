"""用完整版的实际读入逻辑检查脱敏现场文件。"""
import argparse
from pathlib import Path

from utils.data_loader import LABELS, load_spectrum_from_uploaded_file


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", nargs="+", type=Path)
    parser.add_argument("--unit", choices=("percent", "fraction"), help="仅在文件没写单位时使用")
    args = parser.parse_args()
    failed = False
    for path in args.files:
        try:
            with path.open("rb") as file:
                spectrum = load_spectrum_from_uploaded_file(file, args.unit)
        except (OSError, ValueError) as error:
            print(f"{path.name}：{error}")
            failed = True
            continue
        print(f"{path.name}，{len(spectrum.data)} 点，默认分析谱为 {LABELS[spectrum.primary_type]}")
        for field, value in spectrum.metadata.items():
            print(f"{field}：{value}")
        print(spectrum.export_original().head().to_string(index=False))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
