# 보안 정책 (Security Policy)

## 현재 지원 범위

현재 버전(`v0.1`)은 **1인·소팀 로컬(`127.0.0.1`) 운영**을 기본으로 한다.
API 포트(`8000`)는 외부 인터넷에 직접 노출하지 않는다.

## 안전 운영 체크리스트

- `.env`, `.streamlit/secrets.toml`, 운영 DB(`data/`) 등 비밀·운영 데이터는 절대 Git에 커밋하지 않는다.
- API 서버를 사용할 때는 32자 이상의 무작위 `API_TOKEN` 설정을 강력히 권장한다.
- 팀 로그인(Google OAuth 등)을 켤 때는 `cookie_secret`을 반드시 무작위 문자열로 직접 생성한다(예제 문구 사용 금지).
  ```bash
  python -c "import secrets; print(secrets.token_urlsafe(32))"
  ```
- 결재함 화면을 외부에서 접속하게 열 때는 반드시 **HTTPS 프록시/터널 + 로그인**을 함께 적용하고, API(`8000`)는 외부 비공개(`127.0.0.1`)로 유지한다.
- n8n 등 자동화 도구를 함께 쓸 때는 편집 화면을 외부에 무인증으로 노출하지 말고 접근 제어를 적용한다.
- 판정 시 공고 항목과 회사 소개가 외부 LLM API로 전송된다. 사내 비밀은 회사 소개에 적지 않는다.

## 취약점 제보

보안 취약점을 발견했다면 공개 이슈(Issue)나 PR에 재현 방법, 공격 입력, 민감 정보를 올리지 않는다.

대신 GitHub 저장소의 **Security → Report a vulnerability (Private Vulnerability Reporting)** 기능을 통해 비공개로 제보해 달라.
