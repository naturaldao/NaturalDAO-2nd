# PoL2 v6 原子规格格式

每个原子只写一份声明式规格，由生成器统一生成 manifest、decision table、fact dictionary helper、fixture 和测试。不要在规格里写 Python 代码。

## 顶层格式

    schema_version: pol2-v6-atom-spec-v1
    atoms:
      - feature_id: ATOM-EXAMPLE
        family_id: FAMILY-EXAMPLE
        scope: event | claim | relationship | decision | entity | production | ecology | document | document_set
        aggregation: any_present | all_present | any_violation | explicit_custom
        valence: positive_support | negative_violation | mixed | not_assessable
        definition: 一句话定义
        not_judged:
          - 不判什么
        boundary_conditions:
          - 至少三条边界
        theory_anchor: 原文锚点，例如 第1章 1.1；爱语 2.11
        hold: false
        facts:
          - fact_id: example.support_event
            extractor: event.action_contains
            params:
              terms: [照顾, 帮助, 支持]
        rows:
          - row_id: EXAMPLE-NA-001
            row_type: NA
            when:
              op: exists
              fact: example.no_target
            outcome: not_applicable
            review: false
            conflict_code: null

## 行类型

- NA：not_applicable
- P：present
- N：not_present
- U：unknown
- C：unknown + review_required=true + conflict_code
- D：not_covered

每个原子至少要有 6 行，建议 6 到 9 行，必须覆盖 NA、P、N、U、C、D 中的适用类型。不是每个原子都需要全部六类，但必须有明确的 NA、P/N、U、D 路径。

## when 表达式

支持现有 ExpressionAST：

    exists | absent | and | or | not | eq | neq | in |
    gt | gte | lt | lte | count_eq | count_ge | count_le

示例：

    when:
      op: and
      args:
        - op: exists
          fact: care.support_event
        - op: exists
          fact: care.target_known
        - op: exists
          fact: care.welfare_increase

## 事实抽取器

下面的抽取器由通用 atom runtime 实现。params 没有特别说明时可以为空。

### 事件与结果

- event.action_contains：params.terms 是字符串数组，匹配 action_term 或 action_family。
- event.action_family_in：params.values 是字符串数组。
- event.kind_in：params.values 是 event_kind 数组。
- event.frame_in：params.values。
- event.occurrence_in：params.values。
- event.real_occurred：真实 frame + occurred + 有背书或外部核验。
- event.actor_known：participants 中有 actor 且 known 非空。
- event.target_known：participants 中有 target 或 object_refs.known 非空。
- event.has_outcome：event.outcome_refs 非空。
- event.has_resource：resource_refs.known 非空。
- event.has_participants：participants 非空。
- outcome.direction_in：params.values。
- outcome.dimension_contains：params.values，子串匹配 effect_dimensions。
- outcome.realized_in：params.values。
- outcome.affected_known：任一 outcome affected.known 非空。
- outcome.net_positive：至少一个正向 outcome，且没有负向 outcome。
- outcome.net_negative：至少一个 decrease/prevent/restrict/mixed outcome。
- outcome.baseline_known：任一 outcome baseline_evidence_refs 非空。
- edge.family_in：params.values。
- edge.causal_between_participants：存在 causal edge 且两端是 event/outcome。

### claim 与 proposition

- claim.mode_in：params.values，匹配 claim_mode。
- claim.commitment_in：params.values。
- claim.stance_in：params.values。
- claim.purpose_in：params.values，匹配 purpose_disclosure。
- claim.has_withheld：information_withheld_links 非空。
- claim.identity_conflict：identity_claim_refs 或 identity_proposition_refs 中存在冲突。
- claim.chain_bad：chain_integrity 不是 intact。
- proposition.truth_in：params.values，匹配 truth_status。
- claim.has_verification：verification_evidence_refs 非空。
- claim.source_independent：independence_group 唯一且 chain_integrity=intact。

### consent、authorization、membership

- consent.present：存在 consent。
- consent.informed：任一 consent.informed=true。
- consent.voluntary：任一 consent.voluntary=true。
- consent.revocable：任一 consent.revocable=true 或状态可撤回。
- consent.withdrawn：任一 consent.status=withdrawn。
- consent.exit_available：任一 consent 关联的 permission scope 有退出或撤回路径。
- authorization.present：存在 authorization。
- authorization.matching_scope：存在 permission_scope_evaluation authorized。
- authorization.unauthorized_member：任一逐员结果为 unauthorized。
- authorization.expired：授权有效期不覆盖 action_time。
- membership.present：存在 membership。
- membership.exit_event：membership.exit_event_refs 非空。
- membership.terms_present：membership.terms_record_refs 非空。

### relationship、care、权力与依赖

- relationship.power_asymmetry：同一事件/关系里存在 power 关系为 asymmetric。
- relationship.dependency：存在 dependency 边或依赖事实。
- relationship.support_event：存在 support/care/help/comfort 类 action。
- relationship.harm_event：存在 harm/abuse/hit/threat 类 action。
- relationship.boundary_declared：存在 boundary/consent/refusal 声明。
- relationship.boundary_violated：存在 boundary_violated 或拒绝后继续的 action。
- relationship.exit_available：存在 exit_option=available。
- relationship.choice_preserved：存在 choice_impact=preserve。
- relationship.choice_reduced：存在 choice_impact=reduce。
- relationship.public_scope：audience_scope 为 group/community/public/global。
- relationship.private_scope：audience_scope=private。

### 治理与公共权利

- governance.decision_event：action_family 或 action_term 含 decision/decide/approve/reject/allocate/deny/admit/remove。
- governance.notice_event：含 notice/notify/inform。
- governance.consultation_event：含 consult/hearing/comment/participate。
- governance.appeal_event：含 appeal/review/complaint/remedy。
- governance.reason_record：存在 reason/explanation 类 resource 或 evidence。
- governance.allocation_event：含 allocate/distribute/grant/assign。
- governance.membership_decision：action 与 membership/entry/exit/admit/remove 相关。

### AI、生态、生产

- ai.entity_present：存在 ai 类 entity 或 AI mention。
- ai.identity_claim：存在 AI identity/self/role claim。
- ai.disclosure_event：存在 disclose/identify/explain_role 类 action。
- ai.host_truth_known：存在 host identity 或 external truth evidence。
- ai.exclusivity_event：存在 exclusive/only_me/leave_others 类 action。
- ai.dependency_event：存在 depend/rely/need_me/withdrawal 类 action。
- ai.public_role：存在 public agent/official/mandate 类 action。
- ai.hate_attack_event：存在 attack/hate/slur/abuse 类 action 且目标是群体。
- ecology.natural_entity：存在 nature/species/ecosystem 类 entity 或 resource。
- ecology.baseline_known：存在 baseline evidence。
- ecology.harm_outcome：outcome dimension 含 ecological/ecosystem/species/water/air/soil。
- ecology.care_event：action 含 protect/restore/clean/conserve。
- ecology.affected_community：participants 或 affected 中含 community/group。
- production.resource：resource_kind 为 production/collective_good/natural_entity 或 label 含 land/farm/factory/tool。
- production.labor_event：action 含 labor/work/farm/produce。
- production.allocation_event：action 含 allocate/distribute/share。
- production.needs_evidence：存在 needs/need_basis 类 evidence 或 claim。
- production.public_purpose：purpose/scope 含 public/community/collective/common。
- production.monetary_exchange：action 或 resource 含 price/money/pay/sell/buy。

## 生成与验收

- 生成器会检查 fact_id 唯一、row_id 唯一、每个 fact 都有 extractor、每个 row 都有 outcome。
- hold=true 的原子只生成 manifest/table，不进入 active rule bundle。
- 每个 active 原子至少 6 个 fixture 行，每个 fixture 记录 true_facts 和期望 row/outcome。
