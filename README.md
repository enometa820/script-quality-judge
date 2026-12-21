# 쇼츠 대본 품질 판정기

원문과 쇼츠 대본을 견줘, 영상을 만들기 전에 「통과」인지 「수정 필요」인지 알려 준다. 고쳐야 하면 문제 문장과 원문 근거를 같이 보인다.

패스트뷰 AI Engineer 사전 과제 제출물이다.

| 제출물 | 위치 |
|---|---|
| 1. 코드와 실행 방법 | 이 문서. 저장소는 https://github.com/enometa820/script-quality-judge , 배포 주소는 https://script-quality-judge.vercel.app 이다 |
| 2. 기준 → 판정 방식 → 검증 | [docs/submission.md](docs/submission.md), 설계서 [docs/design.md](docs/design.md) |
| 3. 결정 기록과 사용 시간 | [docs/decision-log.md](docs/decision-log.md) |
| 항상 열리는 사본 | https://enometa820.github.io/script-quality-judge/ 예시 53개와 설계서를 본다. 새 대본 판정은 배포 주소에서 한다 |
| 2 · 3 을 한 장으로 | 배포 주소의 「설계서」 메뉴(`/doc`), 파일은 `docs/doc-page.html` |

## 결과 예

쇼더스가 만든 책상 정리함 대본(`s003`)을 판정한 결과다.

```text
결과: 수정 필요

1. 결론을 바꾸는 누락 (F4 · 3/3 일치)
   두께 5cm가 넘는 상판에는 설치할 수 없다 책상 상판 아래에 고정한다고만 해서
   두꺼운 상판 책상에도 달 수 있다고 오해해 구매할 수 있다.
   원문: 두께 5cm 가 넘는 상판에는 달 수 없다.

분량: 161자, 낭독 22.6초 / 목표 35초 (64%), 약 89자 부족
```

## 실행

Python 3.11 이상이면 된다. 아래 세 명령은 저장된 모델 답을 다시 쓰므로 키가 없어도 돈다.

```bash
python3 -m judge data/scripts/s003.json     # 대본 하나 판정
python3 -m evals.mutations                  # 결함을 심은 대본 43개로 시험
python3 -m evals.labels --split dev         # 고치는 데 쓴 라벨 30개와 비교
python3 -m evals.labels --split reviewed    # 3회차 10개의 동의율
python3 -m web.server --port 4710           # 웹 화면
```

처음 보는 대본으로 잰 결과는 `data/evals/labels-v5-test.json`, `labels-v6-test.json`, `labels-v7-test.json` 에 있다. 고치는 데 쓰지 않은 대본으로 한 마지막 검증은 `labels-v7-clean.json`(판정), `data/labels/round4-ai-blind.json`(독립 검토자), `audit-v7-clean.json`(지적별 대조)에 있다. 판마다 한 번만 재기로 해서 `--split test` 를 다시 돌리면 거절한다. 앞 판의 코드는 저장소의 git 태그 `judge-v5`, `judge-v6` 에 있다.

새 대본을 판정하려면 모델 연결이 필요하다. 둘 중 하나면 된다.

- `pip install anthropic` 뒤에 `ANTHROPIC_API_KEY` 를 넣는다.
- `claude` CLI 에 로그인한다.

두 연결 모두 새 대본을 판정해 봤다. 배포한 서버는 SDK 로 돈다.

배포 주소에서는 설치 없이 예시 53개를 보고 새 대본을 판정할 수 있다. 새 대본 판정은 하루 전체 30번, 한 사람 5번까지다. 같은 서버가 개인 노트북(https://winlaptop-wsl.tail989cac.ts.net:8443)에서도 돈다. 이쪽은 꺼져 있을 수 있다. 운영 방법은 [docs/runbook.md](docs/runbook.md)에 있다.

웹 화면의 메뉴는 판정 · 기준 · 판정 방식 · 검증이다. 판정 메뉴에서 예시 53개의 결과를 보고, 새 대본을 넣어 판정하고, 재생성 지시문을 만든다.

명령으로 새 대본을 넣을 때 입력은 JSON 파일이다. `kind` · `format` · `target_sec` 은 없어도 된다.

```json
{
  "source": "원문 글",
  "scenes": ["첫 장면 문장", "둘째 장면 문장"],
  "kind": "news",
  "target_sec": 35
}
```

`--json` 을 붙이면 JSON 으로 낸다. 종료 코드는 통과 0, 수정 필요 1, 판정 못 함 2 다.

## 시험

```bash
python3 -m unittest discover -s tests
```

## 폴더

| 폴더 | 내용 |
|---|---|
| `judge/` | 판정기. 규칙 검사, 모델 질문, 인용 확인 |
| `web/` | 웹 화면과 서버 |
| `evals/` | 결함 시험과 사람 라벨 비교 |
| `tools/label/` | 라벨을 붙이고, 판정기의 의견을 보며 검토한 화면 |
| `data/scripts/` | 쇼더스에서 모은 대본 53개와 원문 |
| `data/labels/` | 사람 라벨 40개. 혼자 붙인 것과 판정을 보고 붙인 것을 나눠 둔다 |
| `docs/spec/` | 기준과 판정기의 자세한 명세 |
| `docs/research/` | 조사한 근거와 출처 |

원문은 직접 지은 글, 위키백과(CC BY-SA 4.0), 정책브리핑(공공누리 제1유형)이다. 출처 주소는 대본 파일마다 `source_url` 에 있다.
