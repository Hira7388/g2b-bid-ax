# 결정 기록 (ADR)

한 결정에 파일 하나. 파일명은 `NNNN-짧은-제목.md`. 형식은 `template.md`.
상태는 `Proposed` / `Accepted` / `Superseded` / `Deprecated` 중 하나. 결정을 뒤집으면 기존 파일을 지우지 않고 상태를 `Superseded`로 바꾸고 새 ADR에서 가리킨다.

기록할 것: 되돌리기 비싼 결정, 대안이 있었던 결정, 나중에 이유를 물을 결정.
기록하지 않을 것: 변수명·폴더 위치 같은 사소한 선택, 결정 없이 사실만 정리한 조사(→ `docs/archive/idea-review.md`).

| 번호 | 제목 | 상태 |
|---|---|---|
| [0004](0004-external-data-policy.md) | 외부 데이터 수집 원칙 | Accepted |
| [0008](0008-llm-model-flash-lite.md) | 판정 LLM은 gemini-3.5-flash-lite | Accepted |
| [0009](0009-ci-only-no-web-deploy.md) | CI만 쓰고 웹에는 배포하지 않는다 | Accepted |
| [0010](0010-eval-v2-after-v1.md) | v1 평가 뒤 새 데이터로 v2 평가를 한다 | Accepted |
