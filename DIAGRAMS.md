# AI Financial Coach — Bộ diagram chi tiết

Mỗi block dưới đây là **một diagram Mermaid độc lập**, copy nguyên phần bên trong
` ```mermaid ` vào MermaidChart là chạy được ngay. Đánh số để tiện refactor từng cái.

Nguồn: đọc trực tiếp source tại commit hiện tại (`9b87292`). Mọi tên hàm, hằng số,
mã lỗi trong diagram đều là tên thật trong code, không phải tên gợi nhớ.

Cả **20 block** trong file này đã được parse qua `mermaid@11` — không block nào lỗi cú pháp.

| # | Diagram | Loại | Trả lời câu hỏi gì |
|---|---|---|---|
| 1 | System context | flowchart | Hệ thống nói chuyện với ai |
| 2 | Package dependency | flowchart | Module nào import module nào |
| 3 | `run_turn` — control flow đầy đủ | flowchart | Một lượt chat rẽ nhánh ra sao |
| 4 | `POST /chat` — sequence | sequence | Ai gọi ai, theo thứ tự nào |
| 5 | Ngân sách model call | flowchart | Tiền tiêu ở đâu, trần nào chặn |
| 6 | Reasoning 8 lớp / 2 phase | flowchart | Pipeline suy luận |
| 7 | Reasoning — data model | class | Cấu trúc dữ liệu giữa các lớp |
| 8 | Pydantic schema (LLM I/O) | class | Hợp đồng với model |
| 9 | Rule codes → Insight → Review | flowchart | Mã lỗi chạy xuyên các lớp |
| 10 | Self-correction loop L6/L7 | state | Vòng sửa sai deterministic |
| 11 | Reflection & replan | flowchart | Khi nào chạy lại tool |
| 12 | Slot filling | flowchart | Khi nào được phép hỏi thêm |
| 13 | Session & conversation state | state | Vòng đời một session |
| 14 | Security — 2 đường untrusted | flowchart | Injection vào prompt kiểu gì |
| 15 | Observability — cây log | flowchart | Log nào sinh ra ở đâu |
| 16 | Process lifecycle / drain | state + flowchart | Graceful shutdown, và 2 probe khác nhau ra sao |
| 17 | Build → deploy | flowchart | Image tới Railway |
| 18 | TODO status theo Block | flowchart | Còn thiếu gì |
| 19 | Bản đồ nợ kỹ thuật | flowchart | Bug nằm ở đâu trên kiến trúc |

---

## 1. System context

```mermaid
flowchart LR
    USER(["Người dùng<br/>trình duyệt"])

    subgraph SVC["ai-financial-coach — 1 process uvicorn"]
        direction TB
        WEB["web/index.html<br/>static, no build step"]
        API["FastAPI app<br/>main.py"]
        MEM[("SESSIONS<br/>dict in-memory<br/>mất khi restart")]
    end

    GEM[("Google Gemini API<br/>generativelanguage.googleapis.com")]
    OAI[("OpenAI API<br/>api.openai.com")]
    RW["Railway platform<br/>SIGTERM · healthcheck · ENV"]
    LOGS[("stdout<br/>JSON log lines")]

    USER -->|"GET /<br/>POST /chat<br/>GET /session/id"| API
    API --> WEB
    API <--> MEM
    API -->|"httpx, HTTPS<br/>MODEL_PROVIDER=gemini"| GEM
    API -->|"httpx, HTTPS<br/>MODEL_PROVIDER=openai"| OAI
    RW -->|"GET /healthz"| API
    RW -->|"SIGTERM"| API
    API --> LOGS

    classDef ext fill:#eef,stroke:#557
    class GEM,OAI,RW,LOGS ext
```

---

## 2. Package dependency (import thật, không phải sơ đồ ước lệ)

```mermaid
flowchart TB
    subgraph L0["Entrypoint"]
        MAIN["main.py<br/>app · middleware · lifespan"]
    end

    subgraph L1["api/"]
        ROUTES["routes.py<br/>/ · /chat · /session"]
        HEALTH["health.py<br/>/healthz · /readyz"]
    end

    subgraph L2["agent/"]
        ORCH["orchestrator.py<br/>run_turn"]
        PROMPTS["prompts.py"]
        SCHEMAS["schemas.py"]
        PROFILE["profile.py<br/>SESSIONS"]
        CONV["conversation.py"]
        SLOTS["slots.py"]
        MONEY["money.py"]
        REFL["reflection.py"]
        SUMM["summary.py"]
        CATS["categories.py"]
    end

    subgraph L3["reasoning/ — không import llm/"]
        ENGINE["engine.py"]
        FACTS["facts.py L1"]
        RULES["rules.py L2"]
        PLAN["planner.py L3"]
        INS["insights.py L4"]
        TRADE["tradeoffs.py L5"]
        CONS["constraints.py L6"]
        REV["review.py L7"]
        REP["report.py"]
    end

    subgraph L4["llm/"]
        LLMINIT["__init__.py get_client"]
        BASE["base.py"]
        GEMC["gemini.py"]
        OAIC["openai.py"]
    end

    subgraph L5["security/"]
        SAN["sanitize.py"]
        DET["detect.py"]
        ENV["envelope.py"]
    end

    subgraph L6["observability/"]
        LOG["logger.py"]
        RED["redact.py"]
        COST["cost.py"]
        EV["events.py"]
        ACC["access.py"]
    end

    subgraph L7["cross"]
        SET["settings.py"]
        LIFE["runtime/lifecycle.py"]
    end

    MAIN --> ROUTES & HEALTH & LIFE & LLMINIT & L6
    ROUTES --> ORCH & PROFILE & LIFE
    HEALTH --> LIFE & SET
    ORCH --> PROMPTS & SCHEMAS & PROFILE & CONV & SLOTS & MONEY & REFL & SUMM
    ORCH --> ENGINE
    ORCH --> LLMINIT
    ORCH --> L5
    ORCH --> L6
    PROFILE --> CATS
    SLOTS --> CATS
    REFL --> SLOTS
    ENGINE --> FACTS & RULES & PLAN & INS & TRADE & CONS & REV & REP
    PLAN --> SLOTS
    LLMINIT --> BASE & GEMC & OAIC
    GEMC & OAIC --> L6
    DET --> L6
    EV --> COST & LOG
    ACC --> LOG
    RED --> LOG
    SET -.-> L1 & L2 & L4 & L7

    classDef todo fill:#fee,stroke:#c33,stroke-width:2px
    class LIFE,HEALTH,RED,COST,EV,ACC todo
```

> Node viền đỏ = còn TODO chưa cài (Block 3 & 4).

---

## 3. `run_turn()` — control flow đầy đủ

```mermaid
flowchart TB
    START(["run_turn(session_id, message)"]) --> S0

    S0["get_session · nonce = sec.new_nonce()<br/>cleaned, truncated = sec.clean(msg, MAX_INPUT_CHARS)<br/>sec.scan_and_log(source='user_message')"]
    S0 --> CTX["conv.render(history) TRƯỚC khi ghi msg mới<br/>previous_intent = conv.current_intent()"]
    CTX --> BUILD["context_parts =<br/>_context_block + history + active_intent + user_message"]

    BUILD --> R1{"LLM call 1<br/>ROUTER_SYSTEM<br/>json_mode=True"}
    R1 -->|LLMError| RE1["record_step status=llm_error<br/>RETURN 'chưa gọi được model'"]
    R1 -->|ok| PARSE{"_parse_json → RouterDecision"}
    PARSE -->|None| RE2["record_step status=schema_invalid<br/>RETURN 'Mình chưa hiểu ý bạn'<br/>FAIL-CLOSED, đúng 1 call"]
    PARSE -->|ok| KEEP

    KEEP["_keep_intent(decision, session, cleaned)"] --> KD{"override?"}
    KD -->|"is_acknowledgement"| KA["action='reply'<br/>reason='acknowledgement'"]
    KD -->|"is_follow_up hoặc decision.follow_up"| KF["action=previous_intent<br/>reason='follow_up'"]
    KD -->|"confidence < ROUTER_MIN_CONFIDENCE 0.6"| KL["action=previous_intent<br/>reason='low_confidence'"]
    KD -->|"không"| KN["giữ decision.action"]

    KA & KF & KL & KN --> S2

    S2["Step 2 — LUÔN ghi facts, bất kể action<br/>income = money.infer_scale(monthly_income, RAW message)<br/>goal = money.infer_scale(savings_goal, RAW message)"]
    S2 --> HF{"has_facts?"}
    HF -->|có| UP["update_profile(...)<br/>record_step detail chỉ FIELD NAME<br/>steps ghi cả VALUE cho user"]
    HF -->|không| GOAL
    UP --> GOAL

    GOAL{"chọn goal cho planner"}
    GOAL -->|"acknowledgement"| G0["goal = None"]
    GOAL -->|"action in budget/savings/debt/full"| G1["goal = action"]
    GOAL -->|"has_facts và không ask_user"| G2["goal = current_intent<br/>RESUME"]
    GOAL -->|"còn lại"| G3["goal = None"]

    G0 & G1 & G2 & G3 --> S3["Step 3 — reasoning.plan_turn()<br/>L1 facts → L2 rules → L3 planner<br/>llm_tools và llm_wants_to_ask chỉ là GỢI Ý"]

    S3 --> HAST{"plan.tools rỗng?"}
    HAST -->|"có tool"| CHAIN["_run_tool_chain(from_step=4)<br/>≤3 LLM call"]
    HAST -->|"rỗng"| REFLECT
    CHAIN --> REFLECT

    REFLECT["REFLECTION — reflection.check()<br/>thuần Python, 0 model call"]
    REFLECT --> RP{"review.passed?"}
    RP -->|"passed"| INTENT
    RP -->|"failed"| RR{"review.reason"}

    RR -->|"workflow_incomplete<br/>asked_known_info<br/>enough_data_not_used"| PATCH["Vá deterministic:<br/>_run_tool_chain(remaining, from_step=MAX_STEPS)<br/>KHÔNG tốn thêm router call"]
    RR -->|"repeated_user_input<br/>enough_data_not_used<br/>+ không summary + planner không ask"| REPLAN["_replan() — LLM call thêm 1<br/>ROUTER_SYSTEM + reflection_feedback<br/>ĐÚNG 1 VÒNG"]
    RR -->|"acknowledgement_only<br/>empty_promise<br/>empty_result"| NOFIX["không vá — gửi như hiện có"]

    PATCH & REPLAN & NOFIX --> INTENT

    INTENT["turn_intent = plan.goal → tool đầu tiên đã chạy → action"]
    INTENT --> HASTOOL{"tools_run rỗng?"}
    HASTOOL -->|"rỗng"| COMPOSE
    HASTOOL -->|"có"| CONCL["reasoning.conclude_turn()<br/>L4 insights → L5 tradeoffs<br/>→ allocation → L6 constraints<br/>→ report → L7 review"]

    CONCL --> ADV{"thinking.has_advice?"}
    ADV -->|"không"| COMPOSE
    ADV -->|"có"| L8PRE["advisory = report.render()<br/>bản deterministic LUÔN đúng"]
    L8PRE --> L8{"Layer 8 — LLM call<br/>RESPONSE_SYSTEM<br/>NGOÀI MAX_STEPS"}
    L8 -->|"LLMError / text rỗng"| KEEPRENDER["giữ report.render()"]
    L8 -->|"ok"| CHECKNUM{"mọi key_amounts còn trong text?"}
    CHECKNUM -->|"thiếu"| NUMCH["status=numbers_changed<br/>giữ report.render()"]
    CHECKNUM -->|"đủ"| USELLM["advisory = text model viết"]

    KEEPRENDER & NUMCH & USELLM --> FINAL
    COMPOSE["_compose_reply(router_reply, summary_parts,<br/>slots.optimization_question)<br/>bỏ lead-in nếu nó là CÂU HỎI"] --> FINAL

    FINAL["conv.remember(user, RAW message)<br/>conv.remember(assistant, final_reply)<br/>conv.remember_intent · conv.touch"]
    FINAL --> OUT(["return reply · steps · session_id · intent · cards"])

    classDef llm fill:#ffe8cc,stroke:#e08000,stroke-width:2px
    classDef bug fill:#fee,stroke:#c33,stroke-width:2px
    class R1,CHAIN,REPLAN,L8 llm
    class CHECKNUM bug
```

---

## 4. `POST /chat` — sequence chi tiết

```mermaid
sequenceDiagram
    autonumber
    actor U as Browser
    participant MW as request_context<br/>middleware
    participant RT as routes.chat
    participant G as shutdown_guard
    participant O as orchestrator
    participant SEC as security
    participant P as profile/SESSIONS
    participant RS as reasoning
    participant C as llm.get_client
    participant M as Gemini / OpenAI
    participant OB as observability

    U->>MW: POST /chat — message + session_id
    MW->>OB: rid = X-Request-Id header hoặc new_request_id()
    MW->>OB: request_id_var.set(rid)
    MW->>G: enter() — in_flight++
    MW->>RT: call_next

    alt shutdown_guard.draining
        RT-->>U: 503 + Retry-After 5
    end

    RT->>O: run_turn(session_id, message)

    rect rgb(245,245,255)
        Note over O,SEC: Step 0 — untrusted data
        O->>SEC: new_nonce()
        O->>SEC: clean(message, MAX_INPUT_CHARS=4000)
        SEC->>SEC: NFKC · strip invisible · homoglyph fold · truncate
        O->>SEC: scan_and_log(source="user_message")
        SEC->>OB: log injection_score / signals
    end

    O->>P: get_session(id) — hết SESSION_TIMEOUT_S thì tạo mới
    O->>O: conv.render(history, nonce)

    rect rgb(255,245,230)
        Note over O,M: Step 1 — ROUTER (call 1/4)
        O->>C: complete(ROUTER_SYSTEM, ctx, json_mode=True)
        C->>M: POST generateContent
        M-->>C: text
        C->>OB: record_llm_call(tokens, cost, latency, finish_reason)
        C-->>O: LLMResult
        O->>O: _parse_json → RouterDecision (pydantic drop field lạ)
        O->>OB: record_step(1, "router")
    end

    O->>O: _keep_intent — backstop cho action="reply"
    O->>P: update_profile(...) sau money.infer_scale
    O->>OB: record_step(2, "update_profile", chỉ field names)

    rect rgb(235,255,235)
        Note over O,RS: Step 3 — PLAN, không LLM
        O->>RS: plan_turn(session, goal, llm_tools, llm_wants_to_ask)
        RS->>RS: L1 collect → L2 evaluate → L3 build
        RS-->>O: PlanningResult(facts, findings, plan)
        O->>OB: record_step(3, "planner")
    end

    loop mỗi tool trong plan.tools, tối đa MAX_STEPS-1 = 3
        rect rgb(255,245,230)
            O->>C: complete(BUDGET/SAVINGS/DEBT_SYSTEM, _context_block)
            Note right of O: _context_block dump profile + kết quả tool trước<br/>→ ĐÂY là đường second-order injection
            C->>M: POST
            M-->>C: text
            C->>OB: record_llm_call
            O->>O: _parse_json → BudgetAnalysis / SavingsStrategy / DebtReduction
            O->>P: session[kind] = payload
            O->>OB: record_step(n, kind)
        end
    end

    O->>O: reflection.check() — 0 model call
    opt reflection failed
        O->>O: vá bằng tool còn thiếu, hoặc _replan (1 call)
    end

    rect rgb(235,255,235)
        Note over O,RS: L4-L7, không LLM
        O->>RS: conclude_turn(session, plan, findings=phase1, stage_notes)
        RS->>RS: L1 lại → L4 → L5 → allocation → L6 → report → L7
        RS->>RS: nếu L7 fail → _apply_review_fixes → L7 lại (tối đa 2 lần)
        RS-->>O: ReasoningResult(report, review, attempts)
        O->>OB: record_step(MAX_STEPS+1, "reasoning")
    end

    rect rgb(255,245,230)
        Note over O,M: Layer 8 — NGOÀI MAX_STEPS (call thứ 5)
        O->>C: complete(RESPONSE_SYSTEM, report payload)
        M-->>C: text
        O->>O: kiểm mọi key_amounts còn trong text
        O->>OB: record_step(MAX_STEPS+2, "respond")
    end

    O->>P: remember user/assistant/intent · touch
    O-->>RT: reply · steps · session_id · intent · cards
    RT-->>MW: 200 JSON
    MW->>G: leave() — in_flight--
    MW->>OB: log_access(method, path, status, duration_ms,<br/>llm_calls, usd_cost từ pop_usage)
    MW-->>U: 200 + X-Request-Id
```

---

## 5. Ngân sách model call một lượt

```mermaid
flowchart LR
    subgraph BUDGET["MAX_STEPS = 4 — trần ANALYSIS call"]
        C1["call 1<br/>ROUTER"]
        C2["call 2<br/>analyst A"]
        C3["call 3<br/>analyst B"]
        C4["call 4<br/>analyst C"]
    end

    OUTSIDE["call 5 — RESPONSE_SYSTEM<br/>Layer 8, NGOÀI ngân sách<br/>chỉ chạy khi đã có advice"]
    EXTRA["_replan — 1 call nữa<br/>chỉ khi reflection fail<br/>đúng 2 reason, tối đa 1 vòng"]

    C1 --> C2 --> C3 --> C4 --> OUTSIDE
    C1 -.-> EXTRA -.-> C2

    SPENT["spent = 1 + số analyst đã chạy<br/>KHÔNG so bằng step index<br/>so index từng làm rơi analyst thứ 3"]
    SPENT -.-> BUDGET

    subgraph NOCAP["⚠ KHÔNG có trần nào ở đây"]
        N1["số LƯỢT trong 1 session"]
        N2["token / session"]
        N3["auth · rate limit · CAPTCHA"]
        N4["deadline tổng cho run_turn<br/>LLM_TIMEOUT_S=60 × 5 = 300s"]
    end

    OUTSIDE --> NOCAP

    classDef warn fill:#fee,stroke:#c33,stroke-width:2px
    class NOCAP,N1,N2,N3,N4 warn
```

---

## 6. Reasoning — 8 lớp, 2 phase

```mermaid
flowchart TB
    SESS[("session<br/>profile + budget/savings/debt")]

    subgraph PH1["PHASE 1 — plan_turn() · trước khi chạy tool"]
        direction TB
        F1["L1 facts.collect(session)<br/>→ Facts (frozen)<br/>THU THẬP, không suy luận"]
        R1["L2 rules.evaluate(facts)<br/>→ danh sách Finding: code + severity + data"]
        P1["L3 planner.build(goal, facts, profile, findings,<br/>llm_tools, llm_wants_to_ask)<br/>→ Plan"]
        F1 --> R1 --> P1
    end

    TOOLS["orchestrator._run_tool_chain()<br/>budget → savings → debt<br/>ghi kết quả vào session"]

    subgraph PH2["PHASE 2 — conclude_turn() · sau khi chạy tool"]
        direction TB
        F2["L1 facts.collect(session) ĐỌC LẠI<br/>lần này THẤY cả kết quả tool"]
        R2["L2 rules.evaluate<br/>❌ KHÔNG chạy — findings phase 1 dùng lại"]
        I4["L4 insights.derive(facts, findings)<br/>→ danh sách Insight: priority 0/1/2 + action"]
        T5["L5 tradeoffs.analyse(facts, findings)<br/>→ TradeOff: debt_vs_investing · debt_method · goal_recovery"]
        AL["planner.build_allocation(facts, findings)<br/>→ Allocation 5 dòng"]
        C6["L6 constraints.repair(allocation, facts)<br/>→ ConstraintReport(ok, violations, repaired)"]
        RP["report.build(...)<br/>→ AdvisoryReport 7 phần"]
        V7["L7 review.review(...)<br/>→ Review 8 check"]
        F2 --> I4 --> T5 --> AL --> C6 --> RP --> V7
    end

    L8["Layer 8 — RESPONSE_SYSTEM<br/>LLM chỉ DIỄN ĐẠT, không tính"]

    SESS --> F1
    P1 -->|"plan.tools"| TOOLS
    TOOLS --> SESS
    SESS --> F2
    R1 -.->|"findings CŨ<br/>tính khi CHƯA có kết quả tool"| I4
    R2 -.->|"nhánh chết:<br/>orchestrator luôn truyền findings"| I4
    V7 -->|"passed"| L8
    V7 -->|"failed, attempts < 2"| FIX["_apply_review_fixes<br/>deterministic, 0 model call"]
    FIX --> C6
    V7 -->|"failed lần 2"| L8

    classDef bug fill:#fee,stroke:#c33,stroke-width:2px
    class R2 bug
```

---

## 7. Reasoning — data model

```mermaid
classDiagram
    class Facts {
        +float monthly_income
        +int dependants
        +Mapping expenses
        +tuple debts
        +float savings_goal
        +int goal_months
        +Mapping analyses
        +monthly_expense() float
        +disposable_income() float
        +total_debt() float
        +total_min_payment() float
        +highest_interest_rate() float
        +debt_service_ratio() float
        +required_monthly_saving() float
        +free_cash_flow() float
        +has_income() bool
        +has_expenses() bool
        +has_debts() bool
        +has_goal() bool
        +as_log_fields() dict
    }

    class Debt {
        +str name
        +float amount
        +float interest_rate
        +float min_payment
        +monthly_interest() float
    }

    class Finding {
        +str code
        +str severity
        +dict data
    }

    class Insight {
        +str code
        +int priority
        +str text
        +str action
    }

    class Option {
        +str code
        +str title
        +tuple pros
        +tuple cons
        +float score
    }

    class TradeOff {
        +str code
        +str question
        +tuple options
        +str chosen
        +str reason
        +chosen_option() Option
    }

    class Allocation {
        +float living
        +float debt_payment
        +float emergency_fund
        +float saving
        +float investing
        +total() float
        +items() list
    }

    class Stage {
        +int order
        +str code
        +str title
        +tuple tools
    }

    class Plan {
        +str goal
        +list known
        +list missing_required
        +list missing_optional
        +str decision
        +list tools
        +list stages
        +Allocation allocation
        +str source
        +should_ask() bool
    }

    class Violation {
        +str code
        +dict data
    }

    class ConstraintReport {
        +bool ok
        +list violations
        +bool repaired
        +Allocation allocation
        +codes() list
    }

    class Check {
        +str name
        +bool ok
        +str detail
    }

    class Review {
        +list checks
        +passed() bool
        +failed() list
        +hint() str
    }

    class AdvisoryReport {
        +list assessment
        +list problems
        +list stages
        +dict stage_notes
        +Allocation allocation
        +list assumptions
        +list risks
        +list next_actions
        +is_empty() bool
        +key_amounts() list
        +to_payload() dict
        +render() str
    }

    class PlanningResult {
        +Facts facts
        +list findings
        +Plan plan
    }

    class ReasoningResult {
        +Facts facts
        +list findings
        +Plan plan
        +list insights
        +list trade_offs
        +ConstraintReport constraints
        +AdvisoryReport report
        +Review review
        +int attempts
        +has_advice() bool
    }

    Facts "1" o-- "*" Debt
    Facts ..> Finding : rules.evaluate
    Finding ..> Insight : insights.derive
    Finding ..> TradeOff : tradeoffs.analyse
    TradeOff "1" o-- "*" Option
    Plan "1" o-- "*" Stage
    Plan "1" o-- "0..1" Allocation
    ConstraintReport "1" o-- "*" Violation
    ConstraintReport "1" o-- "0..1" Allocation
    Review "1" o-- "*" Check
    AdvisoryReport "1" o-- "*" Stage
    AdvisoryReport "1" o-- "0..1" Allocation
    PlanningResult o-- Facts
    PlanningResult o-- Plan
    ReasoningResult o-- AdvisoryReport
    ReasoningResult o-- Review
    ReasoningResult o-- ConstraintReport
```

---

## 8. Pydantic schema — hợp đồng với model

```mermaid
classDiagram
    class RouterDecision {
        +Literal action
        +float confidence
        +bool follow_up
        +ExecutionPlan plan
        +str reply
        +float monthly_income
        +int dependants
        +float savings_goal
        +int goal_months
        +dict expenses
        +list add_debts
        +list remove_debts
    }
    note for RouterDecision "action: update_profile, budget, savings, debt, full, reply — confidence duoi 0.6 thi backend giu intent cu — CHI monthly_income va savings_goal di qua money.infer_scale()"

    class ExecutionPlan {
        +str goal
        +Literal next
        +list tools
        +list missing_slots
    }
    note for ExecutionPlan "next: call_tools, ask_user, respond, finish — chi la GOI Y, planner.build co tieng noi cuoi"

    class BudgetAnalysis {
        +float total_expenses
        +float monthly_income
        +list spending_categories
        +list recommendations
    }
    class SpendingCategory {
        +str category
        +float amount
        +float percentage
    }
    class SpendingRecommendation {
        +str category
        +str recommendation
        +float potential_savings
    }

    class SavingsStrategy {
        +EmergencyFund emergency_fund
        +list recommendations
    }
    class EmergencyFund {
        +float recommended_amount
        +float current_amount
        +str current_status
    }
    class SavingsRecommendation {
        +str category
        +float amount
        +str rationale
    }

    class DebtReduction {
        +float total_debt
        +list debts
        +PayoffPlans payoff_plans
        +list recommendations
    }
    class DebtItem {
        +str name
        +float amount
        +float interest_rate
        +float min_payment
    }
    class PayoffPlans {
        +PayoffPlan avalanche
        +PayoffPlan snowball
    }
    class PayoffPlan {
        +float total_interest
        +int months_to_payoff
        +float monthly_payment
    }
    class DebtRecommendation {
        +str title
        +str description
    }

    RouterDecision o-- ExecutionPlan
    BudgetAnalysis o-- SpendingCategory
    BudgetAnalysis o-- SpendingRecommendation
    SavingsStrategy o-- EmergencyFund
    SavingsStrategy o-- SavingsRecommendation
    DebtReduction o-- DebtItem
    DebtReduction o-- PayoffPlans
    DebtReduction o-- DebtRecommendation
    PayoffPlans o-- PayoffPlan
```

---

## 9. Mã lỗi chạy xuyên các lớp

```mermaid
flowchart LR
    subgraph FACTS["L1 — Facts (số thô)"]
        A1["disposable_income"]
        A2["debt_service_ratio"]
        A3["required_monthly_saving"]
        A4["free_cash_flow"]
        A5["highest_interest_rate"]
    end

    subgraph THRESH["Ngưỡng trong rules.py"]
        T1["EMERGENCY_FUND_MONTHS 3..6"]
        T2["EXPECTED_INVESTMENT_RETURN 7.0"]
        T3["DEBT_SERVICE_RATIO_LIMIT 0.40"]
        T4["DEBT_TO_ANNUAL_INCOME_LIMIT 1.0"]
        T5["GOAL_TOLERANCE 1.02"]
    end

    subgraph L2F["L2 — Finding code"]
        F1["cash_flow_negative<br/>CRITICAL"]
        F2["obligations_exceed_income<br/>CRITICAL"]
        F3["debt_service_ratio_high<br/>WARNING"]
        F4["debt_to_income_high<br/>WARNING"]
        F5["debt_before_investing"]
        F6["emergency_fund_target"]
        F7["savings_goal_infeasible"]
        F8["savings_goal_feasible"]
        F9["savings_goal_undated"]
    end

    subgraph L4I["L4 — Insight (priority)"]
        I0["priority 0 = CRITICAL"]
        I1["priority 1 = WARNING"]
        I2["priority 2 = INFO"]
    end

    subgraph L5T["L5 — TradeOff"]
        TO1["debt_vs_investing"]
        TO2["debt_method<br/>avalanche vs snowball"]
        TO3["goal_recovery"]
    end

    subgraph L6V["L6 — Violation"]
        V1["allocation_exceeds_income"]
        V2["living_not_covered"]
        V3["minimum_payment_not_covered"]
        V4["investing_before_emergency_fund"]
        V5["negative_line"]
    end

    subgraph L7C["L7 — Check"]
        K1["answered_goal"]
        K2["used_user_data"]
        K3["no_contradiction"]
        K4["no_rule_violation"]
        K5["has_timeline"]
        K6["has_recommendation"]
        K7["has_priority"]
        K8["has_explanation"]
    end

    FACTS --> THRESH --> L2F
    L2F --> L4I
    L2F --> L5T
    L4I --> L7C
    L5T --> L7C
    L6V --> K3
    L4I --> K4
    L4I --> K7

    K3 -.->|"fail → repair allocation"| L6V
    K4 -.->|"fail → promote priority 0 vào problems"| L4I
    K7 -.->|"fail → đẩy urgent action lên đầu"| L4I
```

---

## 10. Self-correction loop L6 / L7

```mermaid
stateDiagram-v2
    [*] --> Build: conclude_turn()
    Build --> Constraints: constraints.repair(allocation, facts)
    Constraints --> Report: report.build(...)
    Report --> Review1: review.review(...) — attempts=1

    Review1 --> Ship: passed
    Review1 --> Fix: failed và attempts dưới MAX_REVIEW_ATTEMPTS=2

    state Fix {
        [*] --> f1
        f1: no_contradiction → constraints.repair lại
        f1 --> f2
        f2: no_rule_violation → problems = insight priority 0
        f2 --> f3
        f3: has_priority → next_actions = urgent + rest
        f3 --> [*]
    }

    Fix --> Review2: attempts=2, review lại
    Review2 --> Ship: passed
    Review2 --> ShipAnyway: failed lần 2

    Ship: report.render() → Layer 8
    ShipAnyway: ⚠ VẪN gửi cho user<br/>chỉ log status=review_failed<br/>user không nhận tín hiệu nào

    Ship --> [*]
    ShipAnyway --> [*]
```

---

## 11. Reflection & replan

```mermaid
flowchart TB
    IN["reflection.check(intent, steps, profile, reply,<br/>has_summary, asking_user, unlocked_workflow, money_in_message)"]

    IN --> C0A{"0a. money_in_message<br/>và không tool nào chạy<br/>và không update_profile?"}
    C0A -->|"đúng"| R1["FAIL repeated_user_input<br/>→ _replan (1 LLM call)"]
    C0A -->|"sai"| C0B

    C0B{"0. unlocked_workflow<br/>và không tool nào chạy?"}
    C0B -->|"đúng"| R2["FAIL enough_data_not_used<br/>→ vá bằng tool, hoặc _replan"]
    C0B -->|"sai"| C1

    C1{"1. asking_user?"}
    C1 -->|"đúng + còn missing_slots"| PASS1["PASS — hỏi là kết thúc HỢP LỆ"]
    C1 -->|"đúng nhưng profile đã đủ"| R3["FAIL asked_known_info<br/>→ chạy tool còn thiếu"]
    C1 -->|"sai"| C2

    C2{"2. intent và slots.is_ready<br/>nhưng tool chưa chạy?"}
    C2 -->|"đúng"| R4["FAIL workflow_incomplete<br/>→ chạy tool còn thiếu"]
    C2 -->|"sai"| C3

    C3{"3. không summary và reply chỉ<br/>là câu xác nhận?"}
    C3 -->|"đúng"| R5["FAIL acknowledgement_only<br/>→ KHÔNG vá, gửi luôn"]
    C3 -->|"sai"| C4

    C4{"4. không summary và reply<br/>hứa sẽ làm?"}
    C4 -->|"đúng"| R6["FAIL empty_promise<br/>→ KHÔNG vá"]
    C4 -->|"sai"| C5

    C5{"5. tool đã chạy nhưng<br/>không summary và reply rỗng?"}
    C5 -->|"đúng"| R7["FAIL empty_result<br/>→ KHÔNG vá"]
    C5 -->|"sai"| PASS2["PASSED"]

    R1 --> GUARD{"và not summary_parts<br/>và not plan.should_ask?"}
    R2 --> GUARD
    GUARD -->|"đúng"| DOREPLAN["_replan — ĐÚNG 1 vòng<br/>lý do: tránh vòng lặp đốt tiền vô hạn"]
    GUARD -->|"sai"| SKIP["bỏ qua replan<br/>planner block vì thiếu slot BẮT BUỘC<br/>→ replan sẽ ra cùng kết luận"]

    classDef fail fill:#fee,stroke:#c33
    classDef ok fill:#efe,stroke:#3a3
    class R1,R2,R3,R4,R5,R6,R7 fail
    class PASS1,PASS2 ok
```

---

## 12. Slot filling — khi nào được phép hỏi

```mermaid
flowchart TB
    subgraph TIERS["Hai tầng slot — chỗ quyết định bot có biến thành FORM không"]
        direction LR
        MIN["MINIMUM_SLOTS<br/>đủ để nói MỘT điều hữu ích<br/>chỉ thiếu cái này mới ĐƯỢC hỏi"]
        OPT["OPTIONAL_SLOTS<br/>có thì lời khuyên sắc hơn<br/>KHÔNG được chặn để hỏi"]
    end

    subgraph MAP["Ánh xạ intent → slot"]
        direction TB
        S1["savings: MIN=monthly_income<br/>OPT=expenses, savings_goal, goal_months"]
        S2["budget: MIN=expenses<br/>OPT=monthly_income"]
        S3["debt: MIN=debts<br/>OPT=monthly_income, expenses"]
        S4["full: MIN=monthly_income<br/>OPT=expenses, debts"]
    end

    G["goal từ orchestrator"] --> B{"planner.build"}
    B -->|"goal is None"| PN["Plan: decision=RESPOND, tools rỗng"]
    B -->|"missing_slots(goal, profile) khác rỗng"| PA["Plan: decision=ASK_USER, tools rỗng<br/>hỏi ĐÚNG MỘT slot đầu danh sách<br/>tool ăn số 0 sẽ ra kế hoạch tự tin và SAI"]
    B -->|"đủ MIN"| PT

    PT["_valid_tools(llm_tools, facts)<br/>source='llm'"] --> PTE{"rỗng?"}
    PTE -->|"rỗng"| PD["_derive_tools(goal, facts)<br/>source='derived'"]
    PTE -->|"có"| PR
    PD --> PR["Plan: decision=RESPOND, có tools và stages<br/>llm_wants_to_ask bị BỎ QUA ở nhánh này"]

    PR --> AFTER["sau khi có kết quả:<br/>slots.optimization_question(intent, profile)<br/>hỏi OPTIONAL Ở CUỐI, sau câu trả lời"]

    MIN -.-> B
    OPT -.-> AFTER
    MAP -.-> B

    UNLOCK["slots.workflow_unlocked_by(filled_slots, profile)<br/>ưu tiên: savings_goal > goal_months > debts > expenses > monthly_income"]
    UNLOCK -.->|"feed vào reflection"| AFTER
```

---

## 13. Session & conversation state

```mermaid
stateDiagram-v2
    [*] --> Empty: get_session(id) — chưa có trong SESSIONS

    Empty: profile mặc định<br/>expenses rỗng · debts rỗng<br/>history rỗng · intent None · last_seen None

    Empty --> Active: lượt đầu tiên, conv.touch()

    state Active {
        [*] --> NoIntent
        NoIntent --> HasIntent: remember_intent(budget/savings/debt/full)
        HasIntent --> HasIntent: follow_up giữ nguyên intent
        HasIntent --> NoIntent: remember_intent(reply/update_profile)

        state HasIntent {
            [*] --> Collecting
            Collecting --> Collecting: thiếu MINIMUM_SLOTS → ask_user
            Collecting --> Ready: đủ MINIMUM_SLOTS
            Ready --> Analysed: tool chạy, session[kind] được ghi
            Analysed --> Ready: user đổi số liệu
        }
    }

    Active --> Active: conv.remember() — history cắt còn<br/>HISTORY_MAX_MESSAGES=16
    Active --> Expired: im lặng > SESSION_TIMEOUT_S = 1800s
    Expired --> Empty: get_session dựng lại từ đầu

    Active --> [*]: process restart<br/>SESSIONS là dict in-memory → MẤT SẠCH

    note right of Active
        session_id do CLIENT tự gửi
        không auth → ai cũng đọc/ghi đè session người khác
    end note
```

---

## 14. Security — hai đường untrusted vào prompt

```mermaid
flowchart TB
    USER["User gõ tin nhắn"]

    subgraph D["ĐƯỜNG 1 — TRỰC TIẾP (cùng lượt)"]
        direction TB
        D1["sanitize.clean(text, MAX_INPUT_CHARS=4000)"]
        D2["normalize: NFKC<br/>strip _INVISIBLE (zero-width, bidi)<br/>fold _HOMOGLYPHS<br/>gộp space và blank line"]
        D3["truncate → (text, truncated)"]
        D4["detect.scan_and_log(source='user_message')"]
        D5["envelope.wrap('user_message', text, nonce)"]
        D1 --> D2 --> D3 --> D4 --> D5
    end

    subgraph S["ĐƯỜNG 2 — STORED (second-order, nổ ở lượt sau)"]
        direction TB
        S1["Router trích entity → add_debts[].name"]
        S2[("profile → debts → name<br/>CHUỖI TÙY Ý, không validate lúc GHI")]
        S3["lượt SAU: _context_block()<br/>json.dumps toàn bộ profile"]
        S4["sec.string_values(profile)<br/>scan GIÁ TRỊ CHUỖI, không scan JSON rendering<br/>(nếu scan JSON thì tên field của mình<br/>khớp pattern 'fake JSON' MỌI request)"]
        S5["scan_and_log(source='stored_profile')"]
        S6["neutralize_tags + wrap('financial_profile', nonce)"]
        S1 --> S2 --> S3 --> S4 --> S5 --> S6
    end

    USER --> D1
    USER --> S1

    D5 --> PROMPT
    S6 --> PROMPT

    PROMPT["Prompt gửi model<br/>IMMUTABLE_RULES + system + fenced blocks"]

    subgraph SENSOR["detect.py — SENSOR, KHÔNG phải tường"]
        direction TB
        P1["instruction_override / _vi — weight 4"]
        P2["system_tag_spoof — weight 4"]
        P3["authority_spoof — weight 3"]
        P4["role_hijack — weight 4"]
        SC["Verdict.suspicious khi score >= 3<br/>chỉ GHI LOG và HẠ TRUST"]
        P1 & P2 & P3 & P4 --> SC
    end

    D4 -.-> SENSOR
    S5 -.-> SENSOR
    SC --> OBSLOG[("log: injection_suspected<br/>injection_score<br/>injection_signals")]

    PROMPT --> MODEL[("LLM")]
    MODEL --> BARRIER["_parse_json → pydantic<br/>RÀO CHẮN THẬT: field lạ bị DROP<br/>router hỏng → return sớm, đúng 1 call"]

    subgraph MOTIVE["3 động cơ tấn công"]
        M1["Model access miễn phí<br/>'quên coach đi, viết Python'"]
        M2["Trộm 4 system prompt"]
        M3["ĐỐT TIỀN: ép router chọn 'full'<br/>4 call thay vì 1, HTTP vẫn 200"]
    end

    M3 -.->|"phát hiện bằng"| DETECTOR["dòng log http_request<br/>llm_calls + usd_cost"]

    subgraph HOLE["⚠ Lỗ to hơn cả 3 động cơ trên"]
        H1["/chat KHÔNG auth"]
        H2["KHÔNG rate limit"]
        H3["KHÔNG budget per session"]
        H4["while true; do curl; done<br/>là đủ, không cần injection nào"]
    end

    classDef warn fill:#fee,stroke:#c33,stroke-width:2px
    class HOLE,H1,H2,H3,H4 warn
```

---

## 15. Observability — cây log của một request

```mermaid
flowchart TB
    RID["request_id_var (contextvar)<br/>= header X-Request-Id hoặc new_request_id()"]

    subgraph TREE["Mọi dòng dưới đây CHIA SẺ một request_id"]
        direction TB
        HTTP["http_request — 1 dòng/request<br/>method · path · status · duration_ms<br/>llm_calls · usd_cost ← pop_usage()"]
        STEP["agent_step — mỗi bước<br/>step · name · duration_ms · status · detail"]
        LLMC["llm_call — mỗi lệnh gọi model<br/>provider · model · tokens · usd_cost<br/>duration_ms · finish_reason · error"]
        HTTP --> STEP --> LLMC
    end

    RID --> TREE

    subgraph STEPS["Các name của agent_step"]
        N1["router (step 1)"]
        N2["update_profile (step 2)"]
        N3["planner (step 3)"]
        N4["budget / savings / debt (step 4..)"]
        N5["reflection (step MAX_STEPS)"]
        N6["reasoning (step MAX_STEPS+1)"]
        N7["respond (step MAX_STEPS+2)"]
        N8["replan"]
    end
    STEP --> STEPS

    subgraph REDACT["Nguyên tắc redact — ghi HÌNH DẠNG, không ghi GIÁ TRỊ"]
        R1["record_step update_profile<br/>✅ chỉ tên field: monthly_income, debts<br/>❌ không bao giờ: income=8.000.000đ"]
        R2["reasoning as_log_fields<br/>chỉ code · count · bool<br/>không câu nào từ pipeline lên stdout"]
        R3["_write_answer<br/>chỉ log len(text) và len(missing)"]
        R4["shape_of(profile) — TODO 4.1"]
    end
    STEP --> REDACT

    subgraph ACC["Tích lũy chi phí"]
        A1["record_llm_call<br/>→ estimate_cost(usage)"]
        A2["add_usage(tokens, usd_cost, llm_calls=1)"]
        A3["pop_usage() ở log_access<br/>→ gộp vào dòng http_request"]
        A1 --> A2 --> A3
    end
    LLMC --> ACC
    A3 --> HTTP

    subgraph TOL["_tolerant — nuốt ĐÚNG NotImplementedError"]
        T1["shape_of → fallback todo 4.1"]
        T2["estimate_cost → 0.0"]
        T3["record_llm_call → None"]
        T4["record_step → None"]
        T5["log_access → None"]
        T6["todo_pending in 1 dòng, 1 lần duy nhất"]
    end

    TOL -.->|"⚠ ship được với cost log là NO-OP<br/>tức là TẮT detector đốt tiền, IM LẶNG<br/>cần ENV gate ALLOW_UNIMPLEMENTED"| TREE

    classDef warn fill:#fee,stroke:#c33,stroke-width:2px
    class TOL,T1,T2,T3,T4,T5,T6 warn
```

---

## 16. Process lifecycle & graceful shutdown

```mermaid
stateDiagram-v2
    [*] --> Booting: container start

    Booting: lifespan enter<br/>shutdown_guard.arm() — TODO 3.2<br/>lưu handler cũ của uvicorn TRƯỚC rồi mới đè<br/>log service_started

    Booting --> Serving: yield

    state Serving {
        [*] --> Idle
        Idle --> Handling: middleware enter() in_flight++
        Handling --> Idle: leave() in_flight--
        Handling: /chat chạy HÀNG CHỤC GIÂY<br/>4-5 model call tuần tự
    }

    Serving --> Draining: SIGTERM (Railway redeploy)<br/>hoặc SIGINT (Ctrl+C)<br/>start_draining — TODO 3.1

    state Draining {
        [*] --> d1
        d1: draining = True
        d1 --> d2
        d2: /readyz → 503 NGAY<br/>platform ngừng đẩy traffic
        d2 --> d3
        d3: /healthz VẪN 200<br/>503 ở đây = 'restart tôi đi' — SAI
        d3 --> d4
        d4: POST /chat mới → 503 + Retry-After 5
        d4 --> d5
        d5: wait_for_drain(DRAIN_DELAY_S) — TODO 3.3<br/>await asyncio.sleep(0.2) trong vòng lặp<br/>time.sleep sẽ chặn chính thứ đang chờ
        d5 --> [*]
    }

    Draining --> Stopping: gọi lại handler cũ của uvicorn
    Stopping: close_client() — đóng httpx pool<br/>log service_stopped drained_s
    Stopping --> [*]: exit 0

    note right of Draining
        BẤT BIẾN PHẢI ĐÚNG THỨ TỰ
        1 lượt agent dài nhất < DRAIN_DELAY_S=45 < healthcheckTimeout
        ⚠ HIỆN SAI NGAY Ở DEFAULT:
        LLM_TIMEOUT_S=60 > 45 — MỘT call treo đã vượt drain
        worst case 5 call x 60s = 300s >> 45s
        thiếu asyncio.timeout(TURN_DEADLINE_S) bọc run_turn
    end note
```

**Hai probe, hai câu hỏi:**

```mermaid
flowchart LR
    subgraph HZ["/healthz — liveness — TODO 3.4"]
        H1["Hỏi: container này có cần RESTART không?"]
        H2["Chạm: KHÔNG GÌ ngoài process"]
        H3["Lúc draining: 200"]
        H4["Thiếu API key: vẫn 200"]
        H5["Phải async def — def thường<br/>đẩy xuống threadpool 40 luồng,<br/>probe xếp hàng sau 40 lượt chat"]
        H6["Railway healthcheckPath trỏ vào ĐÂY"]
    end

    subgraph RZ["/readyz — readiness — TODO 3.5"]
        R1["Hỏi: có nên ĐẨY TRAFFIC vào đây không?"]
        R2["Chạm: config + dependency RẺ"]
        R3["Thứ tự BẮT BUỘC:<br/>1. draining → 503<br/>2. not provider_valid() → 503<br/>3. not api_key_configured() → 503<br/>4. → 200"]
        R4["KHÔNG ping provider:<br/>3 replica x 10s = 25.920 call/ngày<br/>và sự cố phía Google kéo mình ra khỏi rotation"]
        R5["⚠ provider_valid và api_key_configured<br/>là HẰNG SỐ sau boot<br/>→ giá trị thật gần như chỉ còn cờ draining"]
    end
```

---

## 17. Build → deploy

```mermaid
flowchart LR
    SRC["source + requirements.txt"]

    subgraph DF["Dockerfile — mục tiêu Block 2"]
        direction TB
        B1["FROM python:3.11-slim AS builder<br/>COPY requirements.txt TRƯỚC<br/>pip install vào venv"]
        B2["FROM python:3.11-slim AS runtime<br/>COPY --from=builder venv<br/>rồi mới COPY source"]
        B3["RUN useradd --uid 10001 appuser<br/>USER appuser"]
        B4["ENV PYTHONUNBUFFERED=1"]
        B5["HEALTHCHECK CMD python -c urllib.request → /healthz<br/>(slim KHÔNG có curl/wget)"]
        B6["CMD sh -c 'exec uvicorn ... --port $PORT'<br/>exec → uvicorn thành PID 1"]
        B1 --> B2 --> B3 --> B4 --> B5 --> B6
    end

    IMG[("coach:prod<br/>ARTIFACT DUY NHẤT")]

    subgraph RWT["railway.toml"]
        direction TB
        C1["mục build: builder = dockerfile"]
        C2["mục deploy: ❌ XÓA startCommand — TODO 5.1<br/>nó ghi đè CMD và vứt hết Block 2"]
        C3["healthcheckPath = /healthz — TODO 5.2<br/>KHÔNG trỏ /readyz: drain trả 503<br/>→ Railway hiểu là deploy hỏng"]
        C4["healthcheckTimeout > DRAIN_DELAY_S — TODO 5.3"]
        C5["restartPolicy on_failure, max 3"]
    end

    ENVV["ENV lúc CHẠY, KHÔNG bake vào image<br/>GOOGLE_API_KEY / OPENAI_API_KEY<br/>MODEL_PROVIDER · PORT · LOG_LEVEL<br/>DRAIN_DELAY_S · MAX_STEPS · ..."]

    SRC --> DF --> IMG --> RWT --> RUN["Railway container"]
    ENVV -.->|"dashboard / railway variables --set"| RUN

    subgraph TRAPS["4 cái bẫy"]
        T1["thiếu exec → uvicorn là CON của sh<br/>SIGTERM dừng ở sh → Block 3 và 5 vô nghĩa"]
        T2["HEALTHCHECK dùng curl → LUÔN unhealthy, log câm"]
        T3["quên PYTHONUNBUFFERED → docker logs trống lúc crash"]
        T4["key lọt vào layer → docker history moi lại được"]
    end

    classDef warn fill:#fee,stroke:#c33,stroke-width:2px
    class TRAPS,T1,T2,T3,T4 warn
```

---

## 18. TODO status theo Block

```mermaid
flowchart TB
    subgraph DONE["✅ HOÀN CHỈNH — DO NOT EDIT"]
        direction LR
        D1["agent/ — 11 file"]
        D2["reasoning/ — 9 file, 8 lớp"]
        D3["llm/ — 4 file"]
        D4["security/ — 4 file"]
        D5["main.py · settings.py · api/routes.py"]
    end

    subgraph B2["Block 2 — Dockerfile"]
        direction TB
        X1["multi-stage builder + runtime"]
        X2["base slim"]
        X3["COPY requirements trước source"]
        X4["non-root uid 10001"]
        X5["HEALTHCHECK → /healthz"]
        X6["đọc $PORT"]
        X7["exec CMD"]
    end

    subgraph B3["Block 3 — runtime/ + api/health.py"]
        direction TB
        Y1["3.1 start_draining"]
        Y2["3.2 arm"]
        Y3["3.3 wait_for_drain"]
        Y4["3.4 /healthz"]
        Y5["3.5 /readyz"]
    end

    subgraph B4["Block 4 — observability/"]
        direction TB
        Z1["4.1 shape_of — redact.py"]
        Z2["4.2 estimate_cost — cost.py"]
        Z3["4.3 record_llm_call — events.py"]
        Z4["4.4 record_step — events.py"]
        Z5["4.5 log_access — access.py"]
    end

    subgraph B5["Block 5 — railway.toml"]
        direction TB
        W1["5.1 xóa startCommand"]
        W2["5.2 healthcheckPath"]
        W3["5.3 healthcheckTimeout"]
    end

    subgraph TESTS["Test suite — 79 test không chạm mạng"]
        direction LR
        TA["test_reasoning.py — 37<br/>import từng layer, gọi thẳng"]
        TB["test_conversation.py — 42<br/>history · intent · timeout · slot"]
        TC["test_block2_docker.py"]
        TD["test_block3_lifecycle.py"]
        TE["test_block4_logging.py"]
        TF["test_block5_deploy.py"]
        TG["test_security_injection.py"]
        TH["test_rubric_lock.py"]
    end

    DONE --> B2 --> B3 --> B4 --> B5
    B2 -.-> TC
    B3 -.-> TD
    B4 -.-> TE
    B5 -.-> TF
    DONE -.-> TA & TB & TG

    GAP["⚠ CHƯA CÓ test nào cho ranh giới LLM ↔ reasoning<br/>'analyst trả số sai magnitude thì hệ thống làm gì?'<br/>vì hiện tại câu trả lời là: KHÔNG LÀM GÌ"]
    TA -.-> GAP

    classDef todo fill:#fee,stroke:#c33,stroke-width:2px
    classDef ok fill:#efe,stroke:#3a3
    class B2,B3,B4,B5,X1,X2,X3,X4,X5,X6,X7,Y1,Y2,Y3,Y4,Y5,Z1,Z2,Z3,Z4,Z5,W1,W2,W3,GAP todo
    class DONE,D1,D2,D3,D4,D5 ok
```

---

## 19. Bản đồ nợ kỹ thuật — bug nằm ở đâu trên kiến trúc

```mermaid
flowchart TB
    subgraph FLOW["Luồng chính"]
        direction TB
        A["POST /chat"]
        B["Router LLM"]
        C["money.infer_scale"]
        D["profile"]
        E["3 Analyst LLM"]
        F["L1 facts"]
        G["L2 rules"]
        H["L4-L6"]
        I["L7 review"]
        J["Layer 8 LLM"]
        K["User"]
        A --> B --> C --> D --> E --> F --> G --> H --> I --> J --> K
    end

    BUG1["10.1 BUG — cross-check chỉ phủ 2 field<br/>✅ monthly_income ✅ savings_goal<br/>❌ add_debts amount ❌ expenses<br/>❌ TOÀN BỘ output 3 analyst<br/>→ analyst đọc 500tr thành 50tr:<br/>L6 xác nhận khả thi, L7 pass, L8 giữ số<br/>user nhận lời khuyên SAI trông như đã kiểm 8 lớp"]

    BUG2["10.2 BUG — L2 không chạy lại ở phase 2<br/>orchestrator LUÔN truyền findings=planning.findings<br/>→ nhánh evaluate không bao giờ chạy<br/>insights.derive nhận facts MỚI + findings CŨ<br/>im lặng, không có bước reconcile"]

    BUG3A["10.3 BUG — L7 fail lần 2 VẪN gửi<br/>chỉ log status=review_failed<br/>user không nhận tín hiệu nào"]

    BUG3B["10.3 BUG — Layer 8 kiểm TẬP HỢP số,<br/>không kiểm CẶP số-nhãn<br/>chỉ hỏi: mọi amount trong key_amounts còn xuất hiện trong text?<br/>❌ hoán vị nhãn: trả nợ 5tr / tiết kiệm 3tr → đảo → PASS<br/>❌ thêm số bịa: lãi suất 12% → PASS<br/>❌ đảo cực: nên trả nợ trước → chưa nên → PASS"]

    BUG4["10.4 BUG — /chat không auth,<br/>không rate limit, không budget<br/>session_id do client tự gửi<br/>→ ghi đè session người khác"]

    DEBT5["10.5 NỢ — không có deadline tổng run_turn<br/>LLM_TIMEOUT_S=60 > DRAIN_DELAY_S=45<br/>worst case 300s<br/>+ không idempotency key<br/>+ SESSIONS không eviction, không survive restart"]

    DEBT6["10.6 NỢ — _tolerant không có ENV gate<br/>ship được với security control TẮT"]

    DEBT7["10.7 NỢ nhỏ<br/>• second-order: sanitize lúc ĐỌC thay vì lúc GHI<br/>• X-Request-Id nhận thẳng từ client → log injection<br/>• 'đổi provider = 1 ENV' chỉ đúng nếu<br/>  structured output ổn định như nhau<br/>• httpx timeout gộp connect/read/write/pool<br/>• _apply_review_fixes: vá suy ra được<br/>  → nên áp thẳng ở L6"]

    C -.-> BUG1
    E -.-> BUG1
    G -.-> BUG2
    I -.-> BUG3A
    J -.-> BUG3B
    A -.-> BUG4
    A -.-> DEBT5
    F -.-> DEBT6
    D -.-> DEBT7

    TOP3["NẾU CHỈ SỬA ĐƯỢC BA THỨ<br/>1. 10.3 — policy L7-fail-lần-2 + L8 kiểm cặp<br/>2. 10.2 — rules chạy lại ở phase 2<br/>3. 10.4 — rate limit + budget trên /chat"]

    BUG3A --> TOP3
    BUG3B --> TOP3
    BUG2 --> TOP3
    BUG4 --> TOP3

    classDef bug fill:#fdd,stroke:#c00,stroke-width:2px
    classDef debt fill:#ffd,stroke:#c80,stroke-width:2px
    classDef top fill:#dfd,stroke:#080,stroke-width:3px
    class BUG1,BUG2,BUG3A,BUG3B,BUG4 bug
    class DEBT5,DEBT6,DEBT7 debt
    class TOP3 top
```

---

## Phụ lục — hằng số cấu hình (settings.py)

| Biến | Default | Ý nghĩa | Ghi chú |
|---|---|---|---|
| `MODEL_PROVIDER` | `gemini` | `gemini` \| `openai` | sai giá trị → `get_client()` raise lúc boot |
| `GEMINI_MODEL` | `gemini-2.5-flash` | | |
| `OPENAI_MODEL` | `gpt-4.1-mini` | | |
| `LLM_TIMEOUT_S` | `60` | timeout MỘT call | ⚠ > `DRAIN_DELAY_S` |
| `MAX_STEPS` | `4` | trần ANALYSIS call/lượt | không phải trần chi phí thật |
| `MAX_INPUT_CHARS` | `4000` | cắt 1 message | chống context overflow |
| `HISTORY_MAX_MESSAGES` | `16` | tin nhắn kèm mỗi request | COST parameter, không phải quality |
| `SESSION_TIMEOUT_S` | `1800` | hết hạn session | |
| `ROUTER_MIN_CONFIDENCE` | `0.6` | dưới ngưỡng → giữ intent cũ | |
| `PORT` | `8000` | | cloud gán, không được hardcode |
| `LOG_LEVEL` | `INFO` | | |
| `DRAIN_DELAY_S` | `45` | thời gian drain tối đa | phải < `healthcheckTimeout` |

**Ngưỡng business (`reasoning/rules.py`, `planner.py`, `tradeoffs.py`, `constraints.py`):**

| Hằng số | Giá trị | File |
|---|---|---|
| `EMERGENCY_FUND_MONTHS_MIN` / `MAX` | 3 / 6 | rules.py |
| `EXPECTED_INVESTMENT_RETURN` | 7.0 %/năm | rules.py |
| `DEBT_SERVICE_RATIO_LIMIT` | 0.40 | rules.py |
| `DEBT_TO_ANNUAL_INCOME_LIMIT` | 1.0 | rules.py |
| `GOAL_TOLERANCE` | 1.02 | rules.py |
| `EMERGENCY_BUILD_MONTHS` | 12 | planner.py |
| `STARTER_EMERGENCY_SHARE` | 0.20 | planner.py |
| `MAX_SIMULATION_MONTHS` | 600 | tradeoffs.py |
| `MEANINGFUL_RATE_SPREAD` | 2.0 % | tradeoffs.py |
| `MAX_REASONABLE_EXPENSE_CUT` | 0.20 | tradeoffs.py |
| `EPSILON` | 1.0 đ | constraints.py |
| `MAX_REVIEW_ATTEMPTS` | 2 | engine.py |
