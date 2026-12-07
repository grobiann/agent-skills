# 원고 기록과 채점

프로젝트 루트에서 Python 3으로 `scripts/feedback.py`를 실행한다. 아래 예시의 `$ledger`는 설치된 스킬의 스크립트 경로다. 모든 명령은 같은 `--scope`를 사용한다. 다른 프로젝트에서 실행할 때는 해당 프로젝트 루트로 이동하거나 `--root`로 그 프로젝트의 학습 데이터 디렉터리를 지정한다.

## 원고와 요청

```powershell
$ledger = '.agents/skills/editorial-feedback/scripts/feedback.py'
python $ledger --scope ai-skills profile
python $ledger --scope ai-skills capture sample --kind ai-draft --file draft.md
python $ledger --scope ai-skills history sample
```

응답에 나온 실제 ID를 후속 명령에 사용한다. 아래는 초안이 버전 1이고 직접 수정본이 버전 2인 경우다. 본문을 직접 고치지 않고 재작성을 요청한 경우에는 요청 대상과 부모 버전 모두 최초 초안인 1을 가리킨다.

도입 전에 작성된 글에서 실제 AI 초안이 확인되지 않으면 작업 시작 시 현재 파일을 `capture 글ID --kind baseline --file 현재원고.md`로 보존한다. 이 버전을 기존 원고로 표시하고 이후 요청의 비교 기준으로만 사용한다. 현재 파일만으로 과거 작성 주체나 선호를 추론하지 않는다.

```powershell
python $ledger --scope ai-skills capture sample --kind user-edit --parent 1 --file edited.md
python $ledger --scope ai-skills diff sample 1 2
python $ledger --scope ai-skills request sample --on 2 --extent major --reason '기능 설명이 뒤에 있어. 목차부터 바꿔줘.' --key sample-outline-01
python $ledger --scope ai-skills capture sample --kind ai-rewrite --parent 2 --request 1 --file rewritten.md
```

`partial`은 특정 소제목·문장 등의 수정, `major`는 여러 절이나 구성을 다시 쓰는 요청, `full`은 원고 전체를 다시 쓰는 요청이다. 바뀐 글자 비율 대신 실제 요청 범위를 기록한다. `--key`는 같은 요청을 재시도할 때 재사용하고, 새 요청에는 새 값을 쓴다. 사용자가 나중에 이유를 설명하면 `clarify 글ID --request 요청ID --note '사용자의 설명'`으로 같은 요청에 원문을 덧붙인다. 설명을 추가해도 요청 횟수는 한 건이다.

## 선호 기준과 평가

규칙 하나에는 원고에서 확인할 수 있는 판단 하나를 쓴다. 예를 들어 ‘좋은 도입’보다 ‘스킬 분석 글은 첫 절에서 스킬의 역할과 작동 방식을 설명한다’가 적합하다. 직접 수정본으로부터 추론한 기준을 제안할 때는 `--revision`, 채팅 피드백과 연결할 때는 `--request`를 쓴다. 같은 연재의 여러 글에서 반복된 변경, 수정 전후 인용, 실제로 말한 이유를 사용자에게 보여준다.

```powershell
python $ledger --scope ai-skills propose --rule '첫 절에서 스킬의 역할과 작동 방식을 설명한다' --request 1
python $ledger --scope ai-skills approve 1 --confirmation '앞으로 AI 스킬 글은 이 기준으로 봐줘'
python $ledger --scope ai-skills profile
```

`approve`와 `retire`의 확인 문구에는 사용자가 실제로 한 말을 넣는다. 사례 한 건만 가진 추정, 사실 오류, 편집기의 자동 줄바꿈은 범용 문체 규칙으로 승격하지 않는다. 이후 사용자가 기존 기준을 철회하면 `retire 규칙ID --confirmation '실제 확인 문구'`로 이력을 남긴다.

평가는 AI가 **각 기준별로 근거를 판정**하고, CLI가 누락·합계·기준 버전을 검증해 저장한다. 2점은 충족, 1점은 부분 충족, 0점은 미충족이다. 실제로 적용할 수 없는 기준은 `null`로 두고 이유를 쓴다. 충족하지 못한 기준을 분모에서 빼지 않는다. 총점은 적용 항목의 획득점 합계를 가능한 최고점으로 나눈 백분율이다. 같은 규칙을 위반했다는 재작성 요청과 본문 차이를 두 번 감점하지 않는다.

아래는 규칙 1이 적용되는 원고의 UTF-8 평가 입력 파일 예시다. 파일은 작업용 임시 경로에 둔다.

```json
[{"rule_id": 1, "points": 1, "evidence": "첫 절에서 브라우저 조작 도구라고 밝혔고, 화면을 읽고 명령을 실행하는 설명은 세 번째 절에 나온다."}]
```

```powershell
python $ledger --scope ai-skills score 2 --rubric 1 --ratings ratings-before.json --request 1
python $ledger --scope ai-skills score 3 --rubric 1 --ratings ratings-after.json
python $ledger --scope ai-skills scores 2
```

이미 확인한 선호가 있으면 다음 글의 최초 채점에 사용한다. 기존 초안 이후 새 기준이 생겼다면 당시 점수는 그대로 두고, 비교할 두 버전을 같은 기준으로 다시 평가해 ‘현재 기준으로 재평가’라고 표시한다. 기준이 없는 최초 원고는 `score 버전ID`로 학습 전 상태를 남긴다. 장기 개선을 볼 때는 AI가 처음 제시한 원고끼리 비교하고, 사용자의 직접 편집이 들어간 결과는 따로 표시한다.
