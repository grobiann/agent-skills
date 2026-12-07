# Agent Skills

grobiann이 작성한 AI 에이전트 스킬 모음입니다.

| 스킬 | 용도 |
| --- | --- |
| [editorial-feedback](skills/editorial-feedback/SKILL.md) | AI 초안, 사용자 직접 수정본, AI 재작성본을 보존합니다. 수정 요청의 이유를 기록하고, 연재별로 승인한 선호를 기준으로 다음 원고를 평가합니다. |

## editorial-feedback 사용

프로젝트에서 사용하려면 이 저장소의 `skills/editorial-feedback/` 폴더를 대상 프로젝트의 `.agents/skills/editorial-feedback/`에 복사합니다. 원고 기록 도구는 Python 3.10 이상과 SQLite 3.35 이상에서 실행할 수 있습니다.

처음에는 선호 기준이 비어 있습니다. 원고를 작성하고 편집하는 과정에서 사용자가 명시하거나 승인한 기준이 쌓입니다. 원고 사본, 편집 이력, 점수는 사용하는 프로젝트 안에 보관됩니다. [기록과 채점 예시](skills/editorial-feedback/references/workflow.md)
