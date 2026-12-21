---
type: spec
status: active
created: 2026-12-22
---

# 라벨 붙이기

## 규칙

- 한 사람이 판정기 결과를 보기 전에 20개를 붙인다. s001 ~ s003 은 예시로 썼으므로 뺀다.
- 항목마다 「통과 / 수정 필요」를 고르고 이유를 한 줄 적는다. 수정 필요에는 이유가 꼭 있어야 한다.
- 기준에 없는 문제는 「기타」로 적는다. 기타가 되풀이되면 기준을 고칠 근거다.
- 조정용 8개와 시험용 12개로 나눈다(`data/labels/split.json`). 화면에는 어느 쪽인지 보이지 않는다.
- s011 과 s013 은 라벨 전에 대화에서 언급돼 조정용에 넣었다. 원문이 같은 s010 과 s024 는 같은 쪽에 둔다.
- 시험용 라벨은 기준과 프롬프트를 고정하기 전에 읽지 않는다.

## 2회차

기준을 버전 6 으로 고친 뒤 새 대본 10개(`split2.json`)에 붙인다. 지난 20개는 모두 조정용이 된다. 문제 종류의 이름을 짧게 바꾸고 「재미없음」과 「순서가 이상함」을 더했다. 지난 라벨은 고치지 않는다.

실행: `python3 tools/label/server.py --port 4700 --round round2`

## 검토 단계

혼자 붙인 라벨을 고정한 뒤, 판정기의 의견과 원문 근거를 보면서 최종 판단을 다시 고른다. 처음 라벨(`round2.json`)은 바뀌지 않고 최종 판단은 `round2-reviewed.json` 에 `first_verdict` 와 같이 남는다. 판정기의 의견을 본 뒤의 판단이라 판정기의 정확도를 재는 데는 쓰지 않는다.

실행: `python3 tools/label/server.py --port 4700 --review`

## 파일

| 파일 | 내용 |
|---|---|
| `tools/label/make_split.py` | 나누기. 시드가 같으면 결과가 같다 |
| `tools/label/server.py` | 127.0.0.1 에서 화면을 열고 라벨을 저장한다 |
| `tools/label/index.html` | 라벨 화면 |
| `data/labels/round1.json` | 라벨. 항목마다 verdict · reasons · scenes · note · unsure · seconds · labeled_at |

실행: `python3 tools/label/server.py --port 4700`

## 오류

- 판정이 비었거나 수정 필요에 이유가 없으면 400 으로 거절한다.
- 저장은 임시 파일에 쓴 뒤 바꾼다. 도중에 꺼져도 앞 라벨이 남는다.
