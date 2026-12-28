# 아키텍처

## 1. 구성과 실행 경계
```
n8n(노트북, Docker) ──HTTP──> Python 로컬 API(FastAPI) ──> 파이프라인(collector→rules→llm→evidence→review_queue)
   │ Schedule 08:30                  │                           │
   │ HTTP Request                    │                           └─> SQLite(운영 DB)
   │ Slack 웹훅(HTTP Request)        └─> Streamlit 화면(같은 DB 읽기, 동의/수정 저장)
   └ Error Trigger(오류 알림)
MCP 서버(stdio, 확장) ──> 같은 파이프라인·DB를 도구 4개로 노출
평가 스크립트(CLI) ──> 평가용 스냅샷 DB + 라벨 CSV (잠금)
```
- **n8n은 얇게**: 스케줄, 호출, Slack 전송, 오류 알림만. 판단 로직 금지.
- **Python이 모든 판단**: 규칙, LLM, 근거 검증, 비교, 평가. 명령줄로도 같은 기능을 실행할 수 있어야 한다(n8n 대체 경로 = Windows 작업 스케줄러).
- **데이터 분리**: 평가용 스냅샷(`snapshot.db`, 고정, 쓰기 금지)과 운영용(`ops.db`, 아침 수집)을 파일로 분리. 둘 다 `G2B_DATA_DIR`(기본 저장소의 `data/`, Git 제외)에 둔다. 공고 스냅샷·라벨은 커밋하지 않는다.

## 2. 저장소 구조
```
src/g2b_ax/
  config.py        # .env, 설정 파일 읽기 (모델 이름, 시각, 경로, 임계 규칙)
  models.py        # 계약(pydantic) — 아래 3절. 이 파일이 모듈 사이의 유일한 계약
  collector.py     # OpenAPI 호출, 재시도, 응답→Notice 정규화
  store.py         # SQLite 읽기/쓰기(스냅샷·운영 분리)
  rules.py         # 규칙 필터 + 간발 제외 사유
  llm.py           # LLM 호출부(한 곳): 스키마, 재시도, 캐시, 모델 고정
  evidence.py      # 근거 검증(인용 대조)
  review_queue.py  # 규칙·LLM 판정 비교, 전결/결재함 분류, 수정 로그
  evaluate.py      # 평가 + 잠금 + 통계(Wilson, 쌍체 부트스트랩)
  deliver.py       # Slack 메시지 만들기(전송은 n8n), CSV 내보내기
  api.py           # FastAPI: /run-daily, /health, /queue 등
  draft.py         # 제안서 골격 초안 (3순위)
  mcp_server.py    # MCP 도구 4개 (2순위)
app/streamlit_app.py  # 목록·상세·결재함·평가 탭 (최소)
workflows/daily_digest.json   # n8n 워크플로 (자격 증명 제외)
tests/ , tests/fixtures/      # fixtures = 스냅샷에서 추린 가짜 데이터(공개 가능 수준으로 가공), 공고 원문 대량 복제 금지
config/profile.p1.yaml, config/prompts/judge.v1.md, config/rules.v1.yaml
docs/design/ , docs/eval/success_criteria.md
```

## 3. 계약 (pydantic, `models.py`) — 필드 대응은 `docs/design/api-fields.md`(12/23 확정)
- **Notice**: `notice_id`(`bidNtceNo-bidNtceOrd`), `detail_url`(`bidNtceDtlUrl`), `title`, `agency`, `category`(업무구분, 용역), `estimated_price`(원, 정수 또는 None), `deadline`(datetime 또는 None), `published_at`, `region_limit`(문자열 또는 None), `service_div`·`notice_kind`·`class_name`·`contract_method`·`award_method`(문자열 또는 None, 규칙·LLM 입력), `attachment_urls`(list, 없으면 빈 목록), `raw`(원본 필드 dict, 114개 중 사용 필드만 보존), `source`(snapshot|ops).
- **Profile**: `name`, `categories`, `price_min`, `price_max`, `keywords_include`, `keywords_exclude`, `regions`, `strengths`(자연어 한 문단). P1 값은 12/23 확정(`config/profile.p1.yaml`: 3천만~5억, 지역 미사용). 강점 문단은 12/23 확정.
- **RuleResult**: `decision`(`pass`|`exclude`), `reasons`(list[str], 코드 값), `near_miss`(dict 또는 None, 예: 금액 상한 초과 비율).
- **LlmJudgement**: `label`(`지원 검토`|`제외`|`애매`), `reasons`(list[{`field`(Notice 필드 키 8개 중 하나), `quote`}], 0~2개), `summary`(1~2문장), `model`, `prompt_version`, `ok`(스키마 통과 여부), `error`(None 또는 사유).
- **EvidenceCheck**: `status`(`verified`|`unverified`|`missing`), `details`(list[{field, quote, found: bool}]).
- **ReviewItem**: `notice_id`, `rule`(RuleResult), `llm`(LlmJudgement), `evidence`(EvidenceCheck), `route`(`auto`|`queue`), `human`(None 또는 {`action`: agree|edit, `label`, `at`}).
- **DailyDigest**: `run_id`, `ran_at`, `fetched`, `auto_count`, `queue_items`(list[ReviewItem 요약]), `errors`, `slack_text`(n8n이 그대로 전송).

## 4. 모듈 규약
| 모듈 | 입력 → 출력 | 실패 처리 |
|---|---|---|
| collector | 기간, 업무구분 → `list[Notice]` | 한도·네트워크 오류는 제한 횟수 재시도(백오프) 후 `CollectError`. 수집 실패는 부분 저장 + 저장본 대체 표시 |
| rules | Notice, Rules(`config/rules.v1.yaml`) → RuleResult. v1 제외 사유: 취소공고, 추정가격 3천만~5억 밖, 분류가 `ICT 서비스`가 아님(마감·지역은 쓰지 않음). 금액만 10% 이내로 벗어나면 `near_miss` | 필드 누락은 `pass`가 아니라 `reasons=["missing:<field>"]`로 기록해 LLM에 넘김 |
| llm | Notice, Profile, prompt → LlmJudgement | 스키마 위반·503·429·타임아웃은 재시도(최대 N회, 백오프). 끝내 실패하면 `label="애매"`, `ok=false`, `error` 기록 |
| evidence | Notice, LlmJudgement → EvidenceCheck | 인용이 없으면 `missing`. 의역은 `unverified`로 표시(거르지 않고 사람에게 보임) |
| review_queue | RuleResult, (규칙 통과 시) LlmJudgement, EvidenceCheck → ReviewItem | **라우팅 표(아래)** 그대로. 규칙이 `exclude`한 공고는 LLM을 호출하지 않는다 |
| evaluate | 라벨 CSV, 스냅샷 DB → 지표 표 | 잠금 위반 시 실행 거부(아래 6절) |
| deliver | DailyDigest → Slack 문구, CSV | 문구 길이 제한을 넘으면 결재함 상위 N건 + "외 M건" |

**라우팅 표 (review_queue)**
| 규칙 | LLM | 근거 검증 | 경로 | 최종 라벨 |
|---|---|---|---|---|
| `exclude` | 호출 안 함 | - | auto | 제외 (규칙 사유 기록, 간발 제외는 `near_miss`) |
| `pass` | `지원 검토` | `verified` | auto | 지원 검토 |
| `pass` | `지원 검토` | `unverified`/`missing` | queue | (사람 결정) |
| `pass` | `제외` | 무관 | queue | (규칙은 통과, LLM은 제외 → 사람 결정) |
| `pass` | `애매` 또는 `ok=false` | 무관 | queue | (사람 결정) |

"자동 처리된 공고 중 틀린 건수"는 `auto` 경로(규칙 `exclude` 포함)의 최종 라벨이 정답 라벨과 다른 건수다. 규칙 `pass`는 "명백한 제외가 아님(LLM 판정 대상)"이라는 뜻이다.

## 5. LLM 호출부 규약 (`llm.py`)
- 호출은 이 모듈 안에서만. 모델 이름·온도는 `config.py` 한 곳에서 읽고, 평가 중 고정한다(모델은 `gemini-3.5-flash-lite`, 12/23 확정).
- 입력: 프로필(구조화 필드 + 강점 문단) + 공고의 사용 필드 + 판정 지시. 출력: 위 `LlmJudgement`의 JSON 스키마(라벨은 열거형).
- 캐시 키 = 해시(모델 이름, `prompt_version`, 온도, 프롬프트 전문). 캐시 적중은 호출 횟수에 포함하지 않고 기록.
- 기록: 호출 수, 지연, 재시도 수, 스키마 위반 수, 실패 수(보고서·평가 지표에 사용).
- 프롬프트는 `config/prompts/judge.vN.md`에 두고 버전을 파일명과 태그로 고정한다. 개발용 20건으로만 수정한다. 프롬프트 초안은 12/25 작업이며 지금은 없다.

## 6. 평가와 잠금 (`evaluate.py`)
- 입력: 라벨 CSV(`notice_id,label,split`, split은 dev|eval), 스냅샷 DB. 라벨 파일은 저장소 밖.
- **조건별 최종 라벨**: `규칙만` = 규칙 `pass`면 "지원 검토", `exclude`면 "제외". `LLM만` = 평가용 전체 건에 LLM을 호출한 라벨(규칙을 건너뜀, 평가 스크립트가 별도로 실행). `규칙+LLM` = 파이프라인의 `auto` 라벨, `queue`면 "애매"(사람 결정 대상)로 계산하고 사람 개입 건수를 따로 보고.
- 지표: "지원 검토" 클래스 정밀도·재현율·F1, "지원 검토" 기저 비율(평가용 100건 중 k건), 애매 비율, 호출 횟수·지연, 사람이 봐야 하는 건수, 놓친 "지원 검토" 수, 전결로 처리된 공고 중 틀린 건수. 모든 비율은 k/n과 Wilson 95% 구간. 조건 간 F1 차이는 같은 표본 쌍체 부트스트랩(횟수 1,000, 시드 고정). 근거 검증 비율. 같은 입력 3회 호출 일치율은 개발용에서만.
- **평가용(eval) 실행 잠금**: 실행 전에 다음을 모두 확인하고, 하나라도 어기면 거부한다.
  1. `docs/eval/success_criteria.md`가 존재하고 커밋되어 있으며 그 커밋 시각이 이번 실행보다 앞(`git log`).
  2. `docs/eval/lock_manifest.json`(동결 시점에 `bash scripts/freeze_eval.sh`로 생성·커밋)의 해시가 현재 파일과 모두 일치: `config/prompts/judge.vN.md`, `config/rules.vN.yaml`, `config.py`의 모델 이름·온도, `rules.py`, `llm.py`, `evidence.py`, `review_queue.py`. 하나라도 바뀌었으면 거부.
  3. 평가용 공고 ID 목록의 해시(`docs/eval/eval_ids.sha256`, 성공 기준과 함께 커밋)와 라벨 CSV의 eval ID가 일치. 개발용(dev) 실행이 eval ID를 만나면 거부(라벨 split을 바꿔 위장하는 우회 차단).
  4. 이전 eval 실행 기록이 없음: `G2B_DATA_DIR/eval_runs.json`과 `docs/eval/results-<manifest 해시>.md` 중 하나라도 있으면 거부. 성공하면 두 곳에 기록·저장한다.
  - 한계: 이 잠금은 실수와 무인 반복 실행을 막기 위한 것이다. 사용자가 일부러 커밋을 고치거나 기록을 지우면 막지 못한다.

## 7. 운영 API (`api.py`, FastAPI, 로컬 전용 127.0.0.1)
- `POST /run-daily`: 수집(운영 DB) → 규칙 → LLM → 근거 → 비교 → DailyDigest 반환. 부분 실패는 `errors`에 담고 가능한 결과를 돌려 준다.
- `GET /health`, `GET /queue`(결재함 목록), `POST /queue/{notice_id}/decision`(동의/수정, Streamlit과 공용).
- n8n에서 호스트의 API 호출 주소와 Docker 설정은 확인 중(미확인). 안 되면 같은 `run_daily`를 명령줄(`python -m g2b_ax.run_daily`)로 실행.
- n8n 워크플로: Schedule(08:30) → HTTP Request(`/run-daily`) → IF(`errors` 있음) → Slack 웹훅(`slack_text`). Error Trigger → Slack 웹훅(오류 알림).

## 8. MCP 도구 (확장, `mcp_server.py`, stdio)
`get_notice(notice_id)`, `judge_notice(notice_id)`(규칙·LLM·근거 검증 결과, 캐시 사용), `list_review_queue()`, `draft_proposal(notice_id)`(공고 필드와 강점 문단만 틀에 채움, LLM 호출 없음). 수집 도구는 만들지 않는다.

## 9. 설정과 비밀
- `.env`: `G2B_SERVICE_KEY`, `GEMINI_API_KEY`, `SLACK_WEBHOOK_URL`, `G2B_DATA_DIR`. 비밀은 커밋 금지. 웹훅 주소는 n8n 자격 증명에도 따로 등록.
- 설정 파일: `config/profile.p1.yaml`, `config/rules.v1.yaml`, `config/prompts/judge.v1.md`, 스케줄 시각은 n8n 쪽 08:30.

## 10. 저장 (SQLite, 파일 2개)
`notices`(Notice 컬럼 + raw JSON), `judgements`(공고별 규칙·LLM·근거), `review_items`(route, human), `runs`(run_id, 시각, 수집 건수, 오류), `llm_calls`(캐시 키, 지연, 재시도, 오류). 스냅샷 DB는 평가 중 읽기 전용.

## 11. 테스트와 완료 기준
- 모듈마다 `tests/test_<module>.py`(fixtures만 사용, 네트워크·키 없이 실행). 통합은 `tests/test_run_daily.py`(가짜 LLM 응답).
- 실행: `python -m pytest -q`. 전체 통과 + `bash scripts/check.sh` OK가 커밋 조건.
- 외부 호출(실제 나라장터·Gemini·Slack)은 `scripts/` 확인 도구와 수동 시험으로만, 테스트에 포함하지 않는다.

## 11-2. 구현 상태 (2026-12-23)
`src/g2b_ax/`: `config`, `models`, `collector`(담당자 이름·연락처 6개 필드 제거, 7일 미만만 조회 가능), `normalize`, `store`(스냅샷 덮어쓰기 거부), `rules`, `llm`(재시도·캐시·통계), `evidence`(금액 표기 풀이, 근사 표현은 불일치), `review_queue`, `sampling`, `evaluate`, `deliver`, `run_daily`, `inbox`, `api`, `company`, `mcp_server`. 화면: `app/streamlit_app.py`, `app/label_app.py`. `draft`(T11)는 LLM 없이 틀에 공고 항목과 회사 소개를 채운다.

## 11-3. 하루 실행(`run_daily`) 규약 (2026-12-23)
- 이전 성공 실행의 `range_end - 30분`부터(처음에는 최근 24시간) 받는다. 조회 범위는 7일 미만으로 자른다. 수집에 실패한 실행은 기록하지 않아 다음 실행이 빈틈 없이 이어진다.
- 이미 본 공고(운영 DB `notices`의 id)는 다시 판정하지 않는다. **마감이 이미 지난 공고는 판정하지 않고** "마감 지남 N"으로 센다(운영 전용 사전 필터, 평가용 규칙 v1은 마감을 보지 않는다).
- LLM 호출은 상한(`--max-llm`, 기본 300)을 넘으면 호출하지 않고 "애매(호출 상한)"으로 결재함에 보낸다.
- 수집 실패 시 직전 성공 실행 결과를 "실시간 아님"으로 표기해 보여 준다. Slack 전송 실패는 오류로 기록하고 문구·CSV는 남긴다.
- 산출: Slack 문구(길이 예산: 자동 지원 검토 1,500자, 나머지는 결재함), `exports/digest_*.csv`(지원 검토), `exports/queue_*.csv`(결재함 전체). 결재함은 지원 검토 제안, 애매, 호출 실패, LLM 제외 순으로 정렬한다.

## 11-4. 12/24~28 추가 반영
- **참가 지역·면허(`eligibility.py`)**: 지역·면허 제한을 조회해 참가 불가 공고를 규칙 제외(구 단위 제한·조회 실패는 통과 + `지역 확인 필요` 표시).
- **첨부 원문 열람(`attachments.py`, ADR-0011)**: AI 판정에는 넣지 않고, 사용자가 버튼을 누른 첨부(hwpx·pdf) 1개 전체를 과업 내용·참가 자격 위치부터 표시.
- **팀 로그인과 터널 배포(`auth.py`, `scripts/deploy.ps1`, ADR-0012·0013)**: Streamlit `st.login`(Google OIDC)과 허용 이메일 목록, 미설정 시 외부 접속 차단. `API_TOKEN`·Cloudflare 터널(HTTPS)과 Slack `결재함 열기` 링크(`SCREEN_URL`) 연결.
- **결재 UX와 운영 보강**: 결정 잠금(`결정 바꾸기`·이력·`decision_users`), 보류 대기 유지, 선결재 충돌 차단, 추천·마감·금액 큰 순 3종 정렬, 동적 예산 범위 막대, 실행 전 `ops.db` 백업(14개 보관, 복구 연습 311건 일치)·회전 로그(`ops_log.py`), `pytest` 406 passed.

## 12. 미정 / 확인 필요
- 첨부 자동 다운로드 약관 허용 여부 및 AI 판정 연동 여부(현재는 버튼 클릭 시 열람만 지원), 노트북 재부팅 뒤 자동 기동, 데이터 재배포 세부 조건, 일일 트래픽 1,000 단위.
