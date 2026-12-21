---
figure: none
figure_reason: 명령 목록만 있는 운영 문서
---

# 판정기 웹 운영

배포한 판정기 웹을 올리고, 확인하고, 내리는 방법이다.

| 항목 | 값 |
|---|---|
| 주소 | https://winlaptop-wsl.tail989cac.ts.net:8443 |
| 기기 | winlaptop 의 WSL (`ssh winlaptop-wsl`) |
| 서비스 | systemd 사용자 서비스 `script-quality-judge.service` |
| 코드 | `~/apps/script-quality-judge/releases/<커밋>` 이고 `current` 가 가리킨다 |
| 바깥 연결 | Tailscale Funnel 8443 → `127.0.0.1:4710` |
| 모델 연결 | `~/.config/script-quality-judge/env` 의 `ANTHROPIC_API_KEY` (권한 600) |
| 한도 | 하루 전체 30번, 한 사람 5번. 횟수는 `~/apps/script-quality-judge/state/usage.json` 에 남는다 |

## 정적 사본

주소는 https://enometa820.github.io/script-quality-judge/ 이다. 공개 저장소의 `gh-pages` 브랜치에서 나간다. 화면이나 설계서를 바꾸면 다시 만든다.

```bash
python3 -m tools.static_site /tmp/sqj-pages   # index.html · doc/index.html · api/examples
```

## 알려진 문제

Tailscale Funnel 의 공개 주소 둘 중 `103.84.155.153` 으로 들어온 접속이 응답하지 않는다(2026-12-22 확인). 서버의 tailscaled 로그에 그 입구 노드의 IPv6 접속이 `Drop … no rules matched` 로 남는다. tailscaled 재시작과 WSL 의 IPv6 끄기로는 풀리지 않았다. 확인 명령은 아래다.

```bash
H=winlaptop-wsl.tail989cac.ts.net
for ip in $(dig +short @1.1.1.1 $H); do curl -s -m 10 -o /dev/null -w "$ip %{http_code}\n" --resolve $H:8443:$ip https://$H:8443/healthz; done
```

## 새 판 올리기

맥북의 레포에서 커밋한 뒤 돌린다. 서버에서 코드를 직접 고치지 않는다.

```bash
SHA=$(git rev-parse --short HEAD)
git archive --prefix=$SHA/ HEAD | ssh winlaptop-wsl "tar -x -C ~/apps/script-quality-judge/releases && ln -sfn releases/$SHA ~/apps/script-quality-judge/current"
ssh winlaptop-wsl 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user restart script-quality-judge.service'
```

## 확인

```bash
curl -s -o /dev/null -w "%{http_code}\n" https://winlaptop-wsl.tail989cac.ts.net:8443/healthz   # 200
ssh winlaptop-wsl 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user status script-quality-judge.service'
ssh winlaptop-wsl 'tail -5 ~/apps/script-quality-judge/current/logs/errors.jsonl'
```

## 되돌리기

`current` 를 앞 커밋 폴더로 돌리고 서비스를 다시 켠다.

```bash
ssh winlaptop-wsl "ln -sfn releases/<앞 커밋> ~/apps/script-quality-judge/current"
ssh winlaptop-wsl 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user restart script-quality-judge.service'
```

## 내리기

채용 평가가 끝나면 내린다.

```bash
ssh winlaptop-wsl 'tailscale funnel --https=8443 off'
ssh winlaptop-wsl 'XDG_RUNTIME_DIR=/run/user/$(id -u) systemctl --user disable --now script-quality-judge.service'
```
