# 나라장터 용역 공고 응답 필드 (2026-12-22 수집 기준)

`getBidPblancListInfoServc02`(용역), 최근 7일(12/16~12/22) 4,965건을 받아 확인했다. 필드 114개 중 담당자 이름·전화·이메일 6개(`ntceInsttOfclNm`, `ntceInsttOfclTelNo`, `ntceInsttOfclEmailAdrs`, `dminsttOfclEmailAdrs`, `exctvNm`, `crdtrNm`)는 수집 단계에서 지우고 108개를 저장한다. 공고번호+차수는 4,965건 모두 고유했다. 값은 모두 문자열이다.

## Notice 대응
| Notice 필드 | 원본 필드 | 채움 비율 | 비고 |
|---|---|---|---|
| `notice_id` | `bidNtceNo` + `-` + `bidNtceOrd` | 100% | |
| `title` | `bidNtceNm` | 100% | |
| `agency` | `ntceInsttNm` | 100% | 수요기관은 `dminsttNm` |
| `estimated_price` | `presmptPrce`(추정가격) | 100% | 배정예산은 `asignBdgtAmt`(99%). 문자열 정수 |
| `deadline` | `bidClseDt`(입찰마감) | 94% | `YYYY-MM-DD HH:MM:SS`. 개찰은 `opengDt` |
| `published_at` | `bidNtceDt` | 100% | |
| `detail_url` | `bidNtceDtlUrl` | 100% | |
| `region_limit` | `rgnLmtBidLocplcJdgmBssNm` | 28% | 지역제한 공고(1,409건)는 `rgnLmtBid...` 계열이 채워짐 |
| `service_div` | `srvceDivNm` | 100% | 일반용역 4,235, 기술용역 729 |
| `notice_kind` | `ntceKindNm` | 100% | 등록 3,707, 재공고 692, 취소 299, 변경 267 |
| `class_name` | `pubPrcrmntLrgClsfcNm` | 99% | 대분류. 아래 분포 |
| `contract_method` | `cntrctCnclsMthdNm` | 100% | 수의계약 2,575, 제한경쟁 1,616, 일반경쟁 696, 지명경쟁 78 |
| `award_method` | `sucsfbidMthdNm` | 100% | "협상에 의한 낙찰자 결정(SW사업)" 154건 |
| `attachment_urls` | `ntceSpecDocUrl1~10`, `stdNtceDocUrl` | 87%(1번) | 첨부는 `...AtchFileInfo02` 오퍼레이션으로 분리 예정이라는 안내가 있음 |

## 분포에서 알게 된 것 (규칙·프로필 설계에 씀)
- **대분류**: 시설물관리 및 청소서비스 840, **ICT 서비스 818**, 기술용역 708, 폐기물 처리 648, 행사관리 479, 교육 및 전문직종 460 등. P1(SW 개발·유지보수)과 가장 가까운 신호는 `ICT 서비스`다.
- **제목 키워드는 잡음이 크다**: 제목에 "유지관리"가 있는 477건 중 상당수는 시설물 유지관리이고, 키워드 히트 1,251건 중 `ICT 서비스`는 753건이다. 키워드만으로 지원 검토를 정하면 틀린다.
- **취소공고 299건**은 지원 대상이 아니므로 규칙에서 명백한 제외로 둘 수 있다.
- **추정가격 분위(전체)**: 10% 1,724만, 25% 3,636만, 중앙값 8,021만, 75% 2억 4,071만, 90% 7억 7,610만 원.
- **공고 수는 날짜별로 다르다**: 평일 하루 약 700~1,000건, 12/19~20(주말)은 매우 적다.
