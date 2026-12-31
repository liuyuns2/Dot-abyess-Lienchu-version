import argparse
import json
import os
from pathlib import Path

from ExportCatalogNovelTexts import TEXT_COMMANDS, long_path, split_command, write_json


def read_lines(path: Path) -> list[tuple[str, str]]:
    with open(long_path(path), encoding="utf-8") as f:
        script = f.read()
    lines = []
    for raw_line in script.splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("//") or stripped.startswith(":"):
            continue
        parts = split_command(raw_line)
        if not parts or parts[0].strip().lower() not in TEXT_COMMANDS:
            continue
        name, text = (parts[1].strip(), parts[2]) if len(parts) > 2 else ("", parts[1] if len(parts) > 1 else "")
        if text:
            lines.append((name, text))
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description="Export pending novels with speaker names, in script order.")
    parser.add_argument("--raw", required=True)
    parser.add_argument("--pending", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    for old in output.glob("*.json"):
        old.unlink()

    count = 0
    problems = []
    for folder in sorted(p for p in Path(args.pending).iterdir() if p.is_dir()):
        translations = json.loads((folder / "zh_Hant.json").read_text(encoding="utf-8-sig"))
        raw_dir = Path(args.raw) / folder.name
        rows = []
        seen = set()
        for name in sorted(os.listdir(long_path(raw_dir))) if raw_dir.is_dir() else []:
            lines = read_lines(raw_dir / name)
            rows += [line for line in lines if line not in seen]
            seen.update(lines)
        missing = set(translations) - {text for _, text in rows}
        if missing:
            problems.append(f"{folder.name}: {len(missing)}")
        write_json(
            output / f"{folder.name}.json",
            [{"name": name, "jp": text, "zh": translations.get(text, "")} for name, text in rows],
        )
        count += 1

    print(f"Scripts with names: {count}")
    print(f"Output: {output}")
    if problems:
        print("Keys not found in raw text: " + ", ".join(problems))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
