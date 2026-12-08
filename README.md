# code-outline

AI 코딩 도구(Claude Code·Codex 등)에 코드 파일을 **통째로 넘기지 않고**,
목차와 필요한 함수 본문만 뽑아 넘겨 문맥(토큰)을 아끼는 작은 도구입니다.
파이썬 표준 라이브러리만 씁니다.

지원: `.py` · `.js` · `.ts` · `.html` · `.md`

Markdown에서는 코드 울타리 밖의 `#` 제목을 목차로 표시합니다. `--symbol`에
제목을 주면 다음 같은 단계 이상 제목 전까지의 본문을 출력합니다.

## 쓰는 법

```bash
python code_outline.py app.py                     # 목차(함수·클래스·첫 줄 설명, 줄 번호)
python code_outline.py app.py --json              # 기계용 목차
python code_outline.py app.py --symbol main       # 그 함수 원문 줄만
python code_outline.py app.py --symbol Foo.bar    # 메서드
python code_outline.py src/ --callers save        # 이 이름을 부르거나 참조하는 곳(.py)
python code_outline.py app.py --callees main      # 이 함수 본문이 부르는 이름
python code_outline.py --self-test                # 자가검사
```

## 왜
긴 파일을 통째로 읽히면 매 턴 그 분량이 문맥에 따라다닙니다.
목차로 위치를 찾고 필요한 함수만 읽으면 같은 일을 훨씬 적은 문맥으로 합니다.

## 기여
이슈·PR 환영합니다. 새 언어 지원은 자가검사 사례를 함께 넣어 주세요.

## 라이선스
MIT

## English

`code-outline` gives AI coding agents a file outline, then the source of only the symbol they need. This can save context compared with sending entire files. It uses only the Python standard library and currently outlines `.py`, `.js`, `.ts`, `.html`, and `.md` files. Call relationships are available for Python files.

For Markdown, the outline shows `#` headings outside fenced blocks. Pass a heading
title to `--symbol` to extract its section through the line before the next
heading of the same or higher level.

```bash
python code_outline.py app.py                     # Outline: functions, classes, first docstring line, line numbers
python code_outline.py app.py --json              # Machine-readable outline
python code_outline.py app.py --symbol main       # Numbered source lines for a function or class
python code_outline.py app.py --symbol Foo.bar    # Numbered source lines for a method
python code_outline.py src/ --callers save        # Python calls and references to a name
python code_outline.py app.py --callees main      # Names called from a Python function
python code_outline.py --self-test                # Run the built-in self-test
```

Issues and pull requests are welcome. Please include self-test cases when adding language support. Licensed under MIT.
