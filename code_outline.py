"""코드 파일의 목차를 보거나 지정한 심볼의 원문 줄만 읽는다."""

from __future__ import annotations

import argparse
import ast
import builtins
import difflib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path


try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


class OutlineError(Exception):
    """사용자에게 그대로 보여줄 수 있는 입력 오류."""


def _doc_first(node: ast.AST) -> str | None:
    doc = ast.get_docstring(node, clean=False)
    if doc is None:
        return None
    return next((line.strip() for line in doc.splitlines() if line.strip()), "")


def _py_signature(node: ast.AST) -> str:
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(base) for base in node.bases]
        bases += [ast.unparse(keyword) for keyword in node.keywords]
        return f"class {node.name}({', '.join(bases)}):" if bases else f"class {node.name}:"
    prefix = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    args = ast.unparse(node.args)
    result = f"{prefix} {node.name}({args})"
    if node.returns is not None:
        result += f" -> {ast.unparse(node.returns)}"
    return result + ":"


def _python_entries(source: str) -> list[dict]:
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        raise OutlineError(f"구문 오류: {exc.lineno}줄 — {exc.msg}") from None
    entries = []
    for node in tree.body:
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        entries.append(_py_entry(node, node.name))
        if isinstance(node, ast.ClassDef):
            for method in node.body:
                if isinstance(method, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    entries.append(_py_entry(method, f"{node.name}.{method.name}"))
    return entries


def _py_entry(node: ast.AST, name: str) -> dict:
    return {
        "name": name,
        "line": node.lineno,
        "signature": _py_signature(node),
        "docstring_first_line": _doc_first(node),
        "end_line": node.end_lineno,
        "kind": "class" if isinstance(node, ast.ClassDef) else "function",
    }


_JS_DECL = re.compile(
    r"\b(?:(?:async\s+)?function\s+(?P<function>[\w$]+)\s*\(|"
    r"(?:const|let|var)\s+(?P<arrow>[\w$]+)\s*=\s*(?:async\s*)?\(|"
    r"class\s+(?P<class>[\w$]+)\b)"
)


def _brace_end(lines: list[str], start: int, column: int) -> int | None:
    """선언 위치 뒤 첫 여는 중괄호부터 짝을 센다. 문자열과 주석은 근사 처리한다."""
    opened = False
    depth = 0
    for index in range(start, len(lines)):
        segment = lines[index][column:] if index == start else lines[index]
        if index > start and not opened and _JS_DECL.search(segment):
            return None
        for char in segment:
            if char == "{":
                opened = True
                depth += 1
            elif char == "}" and opened:
                depth -= 1
                if depth == 0:
                    return index + 1
    return None


def _js_entries(lines: list[str]) -> list[dict]:
    entries = []
    for number, line in enumerate(lines, 1):
        for match in _JS_DECL.finditer(line):
            name = match.group("function") or match.group("arrow") or match.group("class")
            entries.append({
                "name": name,
                "line": number,
                "signature": line.strip(),
                "docstring_first_line": None,
                "end_line": _brace_end(lines, number - 1, match.start()),
                "kind": "class" if match.group("class") else "function",
            })
    return entries


_MD_HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
_MD_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")


def _markdown_entries(lines: list[str]) -> list[dict]:
    entries = []
    open_sections = []
    fence = ""
    for number, line in enumerate(lines, 1):
        marker = _MD_FENCE.match(line)
        if fence:
            if (marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence)
                    and not line[marker.end():].strip()):
                fence = ""
            continue
        if marker:
            fence = marker[1]
            continue
        heading = _MD_HEADING.match(line)
        if not heading:
            continue
        level = len(heading[1])
        title = re.sub(r"[ \t]+#+$", "", heading[2]).strip()
        if not title:
            continue
        while open_sections and open_sections[-1][0] >= level:
            _, entry = open_sections.pop()
            entry["end_line"] = number - 1
        entry = {
            "name": title,
            "line": number,
            "signature": line.strip(),
            "docstring_first_line": None,
            "end_line": len(lines),
            "kind": "heading",
        }
        entries.append(entry)
        open_sections.append((level, entry))
    return entries


def _load(path: Path) -> tuple[list[str], list[dict]]:
    if not path.is_file():
        raise OutlineError(f"파일이 없습니다: {path}")
    suffix = path.suffix.lower()
    if suffix not in {".py", ".js", ".ts", ".html", ".md"}:
        raise OutlineError(f"지원하지 않음: {suffix or '(확장자 없음)'}")
    try:
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise OutlineError(f"파일을 읽을 수 없습니다: {path} — {exc}") from None
    lines = source.splitlines(keepends=True)
    if suffix == ".py":
        entries = _python_entries(source)
    elif suffix == ".md":
        entries = _markdown_entries(lines)
    else:
        entries = _js_entries(lines)
    return lines, entries


def _public_entry(entry: dict) -> dict:
    return {key: entry[key] for key in ("name", "line", "signature", "docstring_first_line")}


def _find_symbol(entries: list[dict], symbol: str) -> dict:
    matches = [entry for entry in entries if entry["name"] == symbol
               or (entry["kind"] == "function" and entry["name"].rsplit(".", 1)[-1] == symbol)]
    if not matches:
        names = [entry["name"] for entry in entries]
        near = difflib.get_close_matches(symbol, names, n=5, cutoff=0.4)
        hint = f" 비슷한 이름: {', '.join(near)}" if near else ""
        raise OutlineError(f"그런 심볼이 없다: {symbol}.{hint}")
    if len(matches) > 1:
        locations = ", ".join(f"{entry['name']} ({entry['line']}줄)" for entry in matches)
        raise OutlineError(f"이름이 여러 개 매칭됨: {locations}. 줄번호로 구분해 주세요.")
    return matches[0]


def _symbol_lines(lines: list[str], entries: list[dict], symbol: str) -> str:
    entry = _find_symbol(entries, symbol)
    if entry["end_line"] is None:
        raise OutlineError(f"본문 끝을 못 찾음: {entry['name']} ({entry['line']}줄)")
    return "\n".join(
        f"{number:>5}  {lines[number - 1].rstrip(chr(10) + chr(13))}"
        for number in range(entry["line"], entry["end_line"] + 1)
    )


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SKIP_DIRS = {".venv", "venv", "node_modules", "__pycache__", ".git"}


def _python_tree(path: Path) -> ast.Module:
    try:
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError as exc:
        raise OutlineError(f"구문 오류: {exc.lineno}줄 — {exc.msg}") from None
    except OSError as exc:
        raise OutlineError(f"파일을 읽을 수 없습니다: {path} — {exc}") from None


def _python_files(path: Path) -> list[Path]:
    if path.is_file():
        return [path]
    if not path.is_dir():
        raise OutlineError(f"파일이 없습니다: {path}")
    return sorted(p for p in path.rglob("*.py") if not any(part in _SKIP_DIRS for part in p.relative_to(path).parts[:-1]) and ".bak" not in p.name)


class _Callers(ast.NodeVisitor):
    def __init__(self, name: str):
        self.name = name
        self.scope: list[str] = []
        self.suppressed: set[int] = set()
        self.found: dict[str, dict[str, set[int]]] = {"calls": {}, "references": {}}

    def _add(self, kind: str, node: ast.AST) -> None:
        scope = ".".join(self.scope) if self.scope else "<module>"
        self.found[kind].setdefault(scope, set()).add(node.lineno)

    def _function(self, node: ast.AST) -> None:
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in (*node.args.defaults, *node.args.kw_defaults):
            if default is not None:
                self.visit(default)
        self.scope.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        for expression in (*node.decorator_list, *node.bases):
            self.visit(expression)
        self.scope.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.scope.pop()

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        if isinstance(func, ast.Name) and func.id == self.name or isinstance(func, ast.Attribute) and func.attr == self.name:
            self._add("calls", node)
            self.suppressed.add(id(func))
        self.generic_visit(node)

    def visit_Name(self, node: ast.Name) -> None:
        if id(node) not in self.suppressed and isinstance(node.ctx, ast.Load) and node.id == self.name:
            self._add("references", node)

    def visit_Attribute(self, node: ast.Attribute) -> None:
        if id(node) not in self.suppressed and isinstance(node.ctx, ast.Load) and node.attr == self.name:
            self._add("references", node)
        self.generic_visit(node)


def _callers(path: Path, name: str, as_json: bool) -> str:
    results = {"calls": [], "references": []}
    skipped = 0
    files = _python_files(path)
    root = path if path.is_dir() else path.parent
    for file in files:
        try:
            tree = _python_tree(file)
        except OutlineError as exc:
            if path.is_dir() and str(exc).startswith("구문 오류:"):
                skipped += 1
                continue
            raise
        visitor = _Callers(name)
        visitor.visit(tree)
        relative = file.relative_to(root).as_posix()
        for kind, scopes in visitor.found.items():
            for scope, lines in scopes.items():
                ordered = sorted(lines)
                results[kind].append({"path": relative, "line": ordered[0], "lines": ordered, "scope": scope})
    for rows in results.values():
        rows.sort(key=lambda row: (row["path"], row["line"], row["scope"]))
    if as_json:
        return json.dumps({**results, "skipped_syntax": skipped}, ensure_ascii=False, indent=2)
    output = []
    for title, kind in (("호출", "calls"), ("참조", "references")):
        if results[kind]:
            output.append(f"{title}:")
            output.extend(f"{row['path']}:{','.join(map(str, row['lines']))}  {row['scope']}" for row in results[kind])
    if not output:
        output.append("없음")
    if skipped:
        output.append(f"건너뜀: {skipped}개(문법 오류)")
    return "\n".join(output)


class _Callees(ast.NodeVisitor):
    def __init__(self):
        self.nested: list[str] = []
        self.found: list[dict] = []
        self.seen: set[tuple[str, str]] = set()

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        name = func.id if isinstance(func, ast.Name) else ast.unparse(func) if isinstance(func, ast.Attribute) else None
        if name is not None:
            nested = ".".join(self.nested)
            key = (nested, name)
            if key not in self.seen:
                self.seen.add(key)
                self.found.append({"name": name, "line": node.lineno, "nested": nested or None})
        self.generic_visit(node)

    def _function(self, node: ast.AST) -> None:
        self.nested.append(node.name)
        for statement in node.body:
            self.visit(statement)
        self.nested.pop()

    visit_FunctionDef = _function
    visit_AsyncFunctionDef = _function


def _callees(path: Path, name: str, as_json: bool) -> str:
    if not path.is_file():
        raise OutlineError(f"파일이 없습니다: {path}")
    tree = _python_tree(path)
    entry = _find_symbol(_python_entries(path.read_text(encoding="utf-8", errors="replace")), name)
    if entry["kind"] != "function":
        raise OutlineError(f"함수가 아닙니다: {entry['name']}")
    target = next(node for node in ast.walk(tree) if isinstance(node, _FUNCTIONS) and node.lineno == entry["line"])
    visitor = _Callees()
    for statement in target.body:
        visitor.visit(statement)
    # 내장 함수(print·len·sorted …)는 잡음이라 뺀다 — 같은 이름을 파일에서 정의했으면 남긴다
    defined = {node.name for node in ast.walk(tree) if isinstance(node, (*_FUNCTIONS, ast.ClassDef))}
    visitor.found = [row for row in visitor.found if not (hasattr(builtins, row["name"]) and row["name"] not in defined)]
    if as_json:
        return json.dumps(visitor.found, ensure_ascii=False, indent=2)
    return "\n".join(f"{row['line']}  {'[' + row['nested'] + '] ' if row['nested'] else ''}{row['name']}" for row in visitor.found) or "없음"


def _outline(path: Path, lines: list[str], entries: list[dict], as_json: bool) -> str:
    if as_json:
        return json.dumps([_public_entry(entry) for entry in entries], ensure_ascii=False, indent=2)
    output = [f"파일: {path.name} ({len(lines)}줄)", ""]
    for entry in entries:
        signature = entry["signature"]
        if entry["kind"] == "function" and "." in entry["name"]:
            signature = entry["name"] + signature[signature.find("("):]
        output.append(f"{entry['line']:>4}  {signature}")
        if entry["docstring_first_line"] is not None:
            output.append(f"      \"{entry['docstring_first_line']}\"")
    return "\n".join(output)


def self_test() -> int:
    checks = 0
    try:
        with tempfile.TemporaryDirectory(prefix="code_outline_") as temp:
            root = Path(temp)
            py = root / "한글 코드.py"
            py.write_text(
                "def alpha(a, b=1):\n    return a + b\n\n"
                "def beta():\n    return '둘'\n\n"
                "def gamma():\n    \"\"\"설명 첫 줄\n    설명 둘째 줄\"\"\"\n    return 3\n\n"
                "class Box:\n    def open(self):\n        return 1\n\n"
                "    def close(self):\n        return 2\n",
                encoding="utf-8",
            )
            js = root / "sample.js"
            js.write_text("function send(x) {\n  return x;\n}\nclass Client {\n}\n", encoding="utf-8")
            unfinished = root / "unfinished.js"
            unfinished.write_text("function lost(x)\nclass Other {}\n", encoding="utf-8")
            broken = root / "broken.py"
            broken.write_text("def broken()\n    pass\n", encoding="utf-8")
            duplicate = root / "duplicate.py"
            duplicate.write_text("def same():\n    pass\ndef same():\n    pass\n", encoding="utf-8")

            def run(*args: str) -> subprocess.CompletedProcess:
                return subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), *map(str, args)],
                    capture_output=True, text=True, encoding="utf-8", errors="replace", check=False,
                )

            def check(condition: bool, label: str) -> None:
                nonlocal checks
                assert condition, label
                checks += 1

            outline = run(py)
            check(outline.returncode == 0, "Python 목차 종료코드")
            check("   1  def alpha(a, b=1):" in outline.stdout, "첫 함수 이름·줄번호·시그니처")
            check("   4  def beta():" in outline.stdout, "둘째 함수 이름·줄번호")
            check("설명 첫 줄" in outline.stdout and "설명 둘째 줄" not in outline.stdout, "docstring 첫 줄")
            check('"설명 첫 줄"' in outline.stdout and outline.stdout.count('"') == 2, "docstring 없는 함수 생략")
            check("Box.open(self)" in outline.stdout and "Box.close(self)" in outline.stdout, "클래스 메서드 두 개")
            body = run(py, "--symbol", "alpha")
            check(body.returncode == 0 and body.stdout.splitlines() == ["    1  def alpha(a, b=1):", "    2      return a + b"], "함수 본문 정확한 경계")
            method = run(py, "--symbol", "Box.close")
            check(method.returncode == 0 and method.stdout.splitlines() == ["   16      def close(self):", "   17          return 2"], "클래스.메서드 본문")
            missing = run(py, "--symbol", "alpa")
            check(missing.returncode != 0 and "alpha" in missing.stderr, "없는 심볼과 비슷한 이름")
            json_result = run(py, "--json")
            parsed = json.loads(json_result.stdout)
            check(json_result.returncode == 0 and parsed[0]["name"] == "alpha", "JSON 파싱")
            syntax = run(broken)
            check(syntax.returncode != 0 and "구문 오류: 1줄" in syntax.stderr and "Traceback" not in syntax.stderr, "구문 오류 변이 시험")
            javascript = run(js)
            check(javascript.returncode == 0 and "send" in javascript.stdout and "Client" in javascript.stdout, "JS 함수·클래스 목차")
            js_body = run(js, "--symbol", "send")
            check(js_body.returncode == 0 and js_body.stdout.splitlines() == ["    1  function send(x) {", "    2    return x;", "    3  }"], "JS 중괄호 본문 경계")
            failed_end = run(unfinished, "--symbol", "lost")
            check(failed_end.returncode != 0 and "본문 끝을 못 찾음" in failed_end.stderr and not failed_end.stdout, "JS 본문 끝 찾기 실패")
            duplicates = run(duplicate, "--symbol", "same")
            check(duplicates.returncode != 0 and "1줄" in duplicates.stderr and "3줄" in duplicates.stderr, "중복 심볼 줄번호 안내")
            markdown = root / "guide.md"
            markdown.write_text(
                "# Release 1.2\nIntro.\n## Details ##\n```text\n# Example only\n```\n# Next\nDone.\n",
                encoding="utf-8",
            )
            md = run(markdown, "--json")
            check(md.returncode == 0 and [(e["name"], e["line"]) for e in json.loads(md.stdout)]
                  == [("Release 1.2", 1), ("Details", 3), ("Next", 7)], "Markdown 제목·줄번호")
            md_outline = run(markdown)
            check(md_outline.returncode == 0 and "   1  # Release 1.2" in md_outline.stdout
                  and "Example only" not in md_outline.stdout, "Markdown 텍스트 목차")
            md_body = run(markdown, "--symbol", "Release 1.2")
            check(md_body.returncode == 0 and len(md_body.stdout.splitlines()) == 6
                  and "## Details ##" in md_body.stdout and "# Next" not in md_body.stdout, "Markdown 부모 섹션")
            details = run(markdown, "--symbol", "Details")
            check(details.returncode == 0 and len(details.stdout.splitlines()) == 4
                  and details.stdout.splitlines()[0] == "    3  ## Details ##", "Markdown 하위 섹션")
            check(run(markdown, "--symbol", "Next").stdout.splitlines() == ["    7  # Next", "    8  Done."],
                  "마지막 Markdown 섹션")
            unsupported = root / "note.txt"
            unsupported.write_text("text", encoding="utf-8")
            unsupported_result = run(unsupported)
            check(unsupported_result.returncode == 1 and "지원하지 않음" in unsupported_result.stderr, "지원하지 않는 확장자")
            absent = run(root / "absent.py")
            check(absent.returncode == 1 and "파일이 없습니다" in absent.stderr, "없는 파일 오류")
            relation = root / "relation.py"
            relation.write_text(
                "def target():\n    pass\n"
                "def outer():\n    target()\n    target()\n    obj.target()\n"
                "    sorted([], key=target)\n    def inner():\n        target()\n"
                "class Box:\n    def method(self):\n        target()\n",
                encoding="utf-8",
            )
            second = root / "second.py"
            second.write_text("from relation import target\ntarget()\nvalue = target\n", encoding="utf-8")
            (root / "ignored.bak.py").write_text("target()\n", encoding="utf-8")
            cache = root / "__pycache__"
            cache.mkdir()
            (cache / "ignored.py").write_text("target()\n", encoding="utf-8")
            callers = run(root, "--callers", "target")
            check(callers.returncode == 0 and "relation.py:4,5,6  outer" in callers.stdout, "직접·속성 호출과 같은 함수 묶음")
            check("relation.py:9  outer.inner" in callers.stdout and "relation.py:12  Box.method" in callers.stdout, "중첩·메서드 호출 범위")
            check("relation.py:7  outer" in callers.stdout and "second.py:3  <module>" in callers.stdout, "콜백·모듈 참조")
            check(not any(line.startswith("relation.py:1  ") for line in callers.stdout.splitlines()) and "ignored" not in callers.stdout, "정의·bak·캐시 제외")
            check("second.py:2  <module>" in callers.stdout and "건너뜀: 1개(문법 오류)" in callers.stdout, "다른 파일과 문법 오류 건너뛰기")
            callers_json = run(root, "--callers", "target", "--json")
            callers_data = json.loads(callers_json.stdout)
            check(callers_json.returncode == 0 and callers_data["skipped_syntax"] == 1 and callers_data["calls"][0]["scope"] == "outer", "호출 JSON")
            callees = run(relation, "--callees", "outer")
            check(callees.returncode == 0 and callees.stdout.splitlines() == ["4  target", "6  obj.target", "9  [inner] target"], "피호출 중복 제거·중첩 표시·내장 함수 빼기")
            callees_json = run(relation, "--callees", "outer", "--json")
            check(json.loads(callees_json.stdout)[-1] == {"name": "target", "line": 9, "nested": "inner"}, "피호출 JSON")
            empty = run(relation, "--callers", "missing")
            check(empty.returncode == 0 and empty.stdout.strip() == "없음", "결과 없음")
            invalid = run(js, "--callers", "target")
            check(invalid.returncode == 1 and "호출 관계는 .py 만 지원" in invalid.stderr, "비 Python 파일 오류")
            duplicate_callees = run(duplicate, "--callees", "same")
            check(duplicate_callees.returncode == 1 and "이름이 여러 개 매칭됨" in duplicate_callees.stderr, "피호출 중복 심볼 오류")
    except AssertionError as exc:
        print(f"self-test 실패: {exc}")
        return 1
    print(f"self-test 통과: {checks}건")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="코드 목차 또는 지정한 심볼의 본문을 읽는다")
    parser.add_argument("path", nargs="?", help=".py, .js, .ts, .html, .md 파일")
    parser.add_argument("--symbol", help="본문을 볼 함수·클래스 이름 (메서드는 클래스.메서드)")
    relations = parser.add_mutually_exclusive_group()
    relations.add_argument("--callers", metavar="NAME", help="이 이름을 호출하거나 참조하는 곳")
    relations.add_argument("--callees", metavar="NAME", help="이 함수 본문에서 부르는 이름")
    parser.add_argument("--json", action="store_true", help="목차를 JSON 배열로 출력")
    parser.add_argument("--self-test", action="store_true", help="임시 파일로 자체 검사")
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if not args.path:
        parser.error("파일경로가 필요합니다")
    try:
        path = Path(args.path)
        if args.callers or args.callees:
            if path.is_file() and path.suffix.lower() != ".py":
                raise OutlineError("호출 관계는 .py 만 지원")
            if args.callees and path.is_dir():
                raise OutlineError("--callees는 파일만 지원")
            if args.callers:
                print(_callers(path, args.callers, args.json))
            else:
                print(_callees(path, args.callees, args.json))
            return 0
        lines, entries = _load(path)
        print(_symbol_lines(lines, entries, args.symbol) if args.symbol else _outline(path, lines, entries, args.json))
    except OutlineError as exc:
        print(f"오류: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
