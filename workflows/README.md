# n8n 워크플로 (`daily_digest.json`)

1. API를 띄운다: `python -m uvicorn g2b_ax.api:app --host 127.0.0.1 --port 8000`
2. n8n에서 이 파일을 Import 한다.
3. `REPLACE_WITH_SLACK_WEBHOOK_URL` 두 곳에 웹훅 주소를 n8n 화면에서 넣는다. 주소가 든 상태로 내보내 저장소에 올리지 않는다.
4. `.env`에 `API_TOKEN`을 넣었다면 호출 노드에 `X-Token` 헤더를 추가한다.
5. 수동 실행으로 확인한 뒤 Activate 한다.

n8n을 Docker로 돌리면 `host.docker.internal:8000`으로 API를 부른다. n8n 없이 쓰려면 작업 스케줄러나 cron으로 `python -m g2b_ax.run_daily`를 돌린다.
