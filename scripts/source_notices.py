# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial
# Copyright (c) 2026 ThinkReel

"""添加或检查覆盖整个文件的署名，不修改可执行源码。

Add or check file-wide attribution without changing executable source.
"""
import argparse
import ast
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]
LICENSE = "AGPL-3.0-only OR LicenseRef-ThinkReel-Commercial"
FOLDERS = ("app", "frontend", "bin", "scripts", "config", "sql", "examples", "docs/demo", ".github", ".githooks")
ROOT_FILES = ("run.py", "Dockerfile", "compose.yaml", "nginx.conf", "pyproject.toml", "poetry.toml",
              ".env.example", ".gitleaks.toml", ".gitignore", ".dockerignore")
EXCLUDED = {"node_modules", "__pycache__", ".git", ".venv", "data", "dist", "build", "static"}
HASH = {".py", ".sh", ".yaml", ".yml", ".toml", ".conf"}
BLOCK = {".js", ".jsx", ".mjs", ".ts", ".tsx", ".css"}
SUFFIXES = HASH | BLOCK | {".sql", ".html", ".json"}
LEGACY_NOTICE = re.compile(
    r"\A(?:/\*!\n|<!--\n)?(?:# |-- | \* )?Author: (?P<author>[^\n]+)\n"
    r"(?:# |-- | \* )?SPDX-FileCopyrightText: (?P<copyright>[^\n]+)\n"
    r"(?:# |-- | \* )?SPDX-License-Identifier: AGPL-3\.0-only OR LicenseRef-ThinkReel-Commercial\n"
    r"(?: \*/\n|-->\n)?\n?"
)
OWN_NOTICE = re.compile(
    r"\A(?:/\*!\n|<!--\n)?(?:# |-- | \* )?SPDX-License-Identifier: "
    r"AGPL-3\.0-only OR LicenseRef-ThinkReel-Commercial\n"
    r"(?:# |-- | \* )?Copyright \(c\) (?P<copyright>[^\n]+)\n"
    r"(?: \*/\n|-->\n)?\n?"
)
COPYRIGHT = re.compile(r"(?m)^# Copyright \(c\) (\d{4}) ([^\n]+)")


def source_paths(root):
    paths = {root / name for name in ROOT_FILES if (root / name).is_file()}
    for folder in FOLDERS:
        for path in (root / folder).rglob("*"):
            if EXCLUDED.intersection(path.relative_to(root).parts):
                continue
            if path.is_symlink():
                continue
            if path.is_file() and (path.suffix in SUFFIXES or folder == "app" and path.suffix == ".md") \
                    and path.name != "package-lock.json":
                paths.add(path)
    hook = root / ".githooks/pre-commit"
    if hook.is_file():
        paths.add(hook)
    return sorted(paths)


def preamble(text, suffix, name=""):
    lines = text.splitlines(keepends=True)
    count = 1 if lines and lines[0].startswith("#!") else 0
    if suffix == ".py":
        # Python 编码声明必须保留在第 1 或第 2 行。
        # Python encoding declarations must remain on line 1 or 2.
        for index, line in enumerate(lines[:2]):
            if re.match(r"^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+", line):
                count = max(count, index + 1)
    elif suffix == ".html" and lines and lines[0].lower().startswith("<!doctype"):
        count = 1
    elif name == "Dockerfile":
        for line in lines:
            if not re.match(r"^#\s*(?:syntax|escape|check)=", line, flags=re.IGNORECASE):
                break
            count += 1
    return "".join(lines[:count]), "".join(lines[count:])


def notice(path, holder, year):
    content = f"SPDX-License-Identifier: {LICENSE}\nCopyright (c) {year} {holder}\n"
    if path.suffix in {".json", ".md", ".sql"}:
        return content
    if path.suffix in BLOCK:
        return "/*!\n" + "".join(" * " + line + "\n" for line in content.splitlines()) + " */\n\n"
    if path.suffix == ".html":
        return "<!--\n" + content + "-->\n\n"
    prefix = "-- " if path.suffix == ".sql" else "# "
    return "".join(prefix + line + "\n" for line in content.splitlines()) + "\n"


def proposed(path, root, author, holder, year, replace_identity=False):
    original = path.read_bytes()
    text = original.decode("utf-8-sig")
    if re.search(r"(?m)^# Licensed under the Apache License, Version 2\.0", text):
        return path, original, original, True
    before, body = preamble(text, path.suffix, path.name)
    existing = OWN_NOTICE.match(body) or LEGACY_NOTICE.match(body)
    if existing and not replace_identity and (
            existing.groupdict().get("author", author) != author or existing["copyright"] != f"{year} {holder}"):
        raise ValueError(f"Existing attribution differs; preserve it or explicitly use --replace-identity: {path}")
    if existing:
        body = body[existing.end():]
    if not before:
        before, body = preamble(body, path.suffix, path.name)
    upstream = COPYRIGHT.search(body)
    skill = "app/engine/skill/library/seedance-generation/" in path.relative_to(root).as_posix()
    if upstream or skill:
        # 逐字节保留上游文件；以附加方式提供署名。
        # Preserve upstream files byte-for-byte; attribution is additive.
        copyright_text = f"{upstream[1]} {upstream[2]}" if upstream else "NOASSERTION"
        license_id = "Apache-2.0" if skill or "Apache License, Version 2.0" in text else None
        if not license_id:
            raise ValueError(f"Review the existing rights notice manually: {path}")
        sidecar = path.with_name(path.name + ".license")
        content = ("Author: Upstream contributors; see original notices and THIRD_PARTY_NOTICES.md\n"
                   f"SPDX-FileCopyrightText: {copyright_text}\nSPDX-License-Identifier: {license_id}\n")
        return sidecar, content.encode(), original, False
    if path.suffix in {".json", ".md", ".sql"}:
        if path.suffix == ".json":
            json.loads(text)
        return path.with_name(path.name + ".license"), notice(path, holder, year).encode(), original, False
    if re.search(r"(?m)^(?:# |// | \* )?SPDX-License-Identifier:", body[:1000]):
        raise ValueError(f"Review the existing license manually: {path}")
    result = before + notice(path, holder, year) + body
    if path.suffix == ".py":
        assert ast.dump(ast.parse(text)) == ast.dump(ast.parse(result)), path
    bom = b"\xef\xbb\xbf" if original.startswith(b"\xef\xbb\xbf") else b""
    return path, bom + result.encode(), original, True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--author", required=True, help="Author identity for validating legacy notices; see AUTHORS.md")
    parser.add_argument("--holder", required=True, help="Copyright holder for project-authored source")
    parser.add_argument("--year", default="2026")
    parser.add_argument("--write", action="store_true", help="Write notices; otherwise check only")
    parser.add_argument("--replace-identity", action="store_true", help="Explicitly replace managed attribution")
    args = parser.parse_args()
    for value in (args.author, args.holder, args.year):
        if not value.strip() or any(ord(char) < 32 for char in value) or any(
            token in value for token in ("*/", "<!--", "-->", "--")):
            parser.error("Attribution fields must be nonempty single lines without comment terminators")
    if not re.fullmatch(r"\d{4}(?:-\d{4})?", args.year):
        parser.error("Year must be YYYY or YYYY-YYYY")
    # 修改任何文件之前，先验证全部提案。
    # Validate every proposal before changing any file.
    plans = [proposed(path, ROOT, args.author, args.holder, args.year, args.replace_identity)
             for path in source_paths(ROOT)]
    for path, body, _, source in plans:
        if not source and path.exists() and path.read_bytes() != body and not args.replace_identity:
            legacy = (f"Author: {args.author}\nSPDX-FileCopyrightText: {args.year} {args.holder}\n"
                      f"SPDX-License-Identifier: {LICENSE}\n").encode()
            if path.read_bytes() != legacy:
                raise ValueError(f"Existing sidecar differs; review it or explicitly use --replace-identity: {path}")
    missing = [(path, body) for path, body, _, _ in plans if not path.exists() or path.read_bytes() != body]
    if args.write:
        for path, body in missing:
            path.write_bytes(body)
    print(json.dumps({"checked": len(plans), "updated" if args.write else "missing": len(missing),
                      "files": [str(path.relative_to(ROOT)) for path, _ in missing]}, ensure_ascii=False))
    if missing and not args.write:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
