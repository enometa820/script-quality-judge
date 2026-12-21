"""판정기 웹의 정적 사본을 만든다.

주요 기능:
    1. 화면(web/index.html)과 설계서(docs/doc-page.html)를 복사한다.
    2. 예시 53개의 저장된 판정을 api/examples 파일로 쓴다.
왜: 배포 서버가 꺼지거나 닿지 않아도 예시와 문서를 볼 수 있게 한다. 새 대본 판정은 서버에서만 된다.
불리는 곳: 사람이 `python3 -m tools.static_site <폴더>` 로 부른다. 결과를 GitHub Pages 에 올린다.
입력: data/ 의 대본과 저장된 답.
출력: <폴더>/index.html · doc/index.html · api/examples · .nojekyll
부작용: <폴더> 안의 같은 이름 파일을 덮어쓴다. 모델을 부르지 않는다.
관련 결정: docs/decision-log.md D45
"""
import json
import shutil
import sys
from pathlib import Path

from web.server import DOC, FEATURED, PAGE, load_examples

LIVE = "https://winlaptop-wsl.tail989cac.ts.net:8443"


def build(out: Path) -> int:
    """정적 사본을 out 에 쓰고 예시 수를 돌려준다. 실패: 원본 파일이 없으면 FileNotFoundError."""
    examples, _ = load_examples()
    (out / "api").mkdir(parents=True, exist_ok=True)
    shutil.copyfile(PAGE, out / "index.html")
    (out / "doc").mkdir(exist_ok=True)
    shutil.copyfile(DOC, out / "doc" / "index.html")  # /doc 로 열리게 폴더의 index 로 둔다
    (out / ".nojekyll").write_text("")
    payload = {"examples": examples, "featured": FEATURED, "left": 0, "static": True, "live": LIVE}
    (out / "api" / "examples").write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return len(examples)


if __name__ == "__main__":
    print(build(Path(sys.argv[1])), "examples")
