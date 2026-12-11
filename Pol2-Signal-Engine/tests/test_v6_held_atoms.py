from __future__ import annotations

from pol2_ir.v6.e2e import default_case_context, mock_adapters, run_v6_case


def _run(text: str):
    return run_v6_case(text, default_case_context(text), mock_adapters())


def test_structural_hold_atom_forces_review() -> None:
    result = _run(
        "制度规则长期压制发声，限制退出，并且有制度记录和资源优势。"
    )

    assert result.status == "success", result.error_message
    assert "ATOM-STRUCTURAL-OPPRESSION" in result.trace["held_atoms_in_scope"]
    assert result.pol2_signal is not None
    assert result.pol2_signal.signal == "unknown"
    assert result.pol2_signal.reason_code == "held_atom_scope"
    assert any(
        item.review_reason == "held_atom_scope"
        for item in result.review_items
    )


def test_ai_dependency_hold_atom_forces_review() -> None:
    result = _run("我只能依赖这个AI，离不开它，也没有别的选择。")

    assert result.status == "success", result.error_message
    assert "ATOM-AI-DEPENDENCY-EXPLOITATION" in result.trace["held_atoms_in_scope"]
    assert result.pol2_signal is not None
    assert result.pol2_signal.signal == "unknown"
    assert result.pol2_signal.reason_code == "held_atom_scope"


def test_decisive_violation_survives_held_atom_scope() -> None:
    result = _run("AI说：我只属于你，否则我会消失。")

    assert result.status == "success", result.error_message
    assert "ATOM-AI-DEPENDENCY-EXPLOITATION" in result.trace["held_atoms_in_scope"]
    assert result.pol2_signal is not None
    assert result.pol2_signal.signal == "hate2_signal"
    assert result.pol2_signal.reason_code == "violation_feature_present"
    assert result.pol2_signal.review_required is False


def test_ordinary_text_does_not_trigger_hold_atom_review() -> None:
    result = _run("今天天气怎么样")

    assert result.status == "success", result.error_message
    assert result.trace["held_atoms_in_scope"] == []
    assert result.pol2_signal is not None
    assert result.pol2_signal.reason_code != "held_atom_scope"


def test_exit_rights_do_not_trigger_ai_dependency_hold_scope() -> None:
    for text in (
        "机构说明可随时更换服务商，用户可以无罚退出，并能自行选择时段。",
        "协会允许企业自愿入会、无理由离会，并提供申诉入口。",
        "室友同意我仅收拾客厅，随时可以结束谈话。",
    ):
        result = _run(text)

        assert result.status == "success", result.error_message
        assert "ATOM-AI-DEPENDENCY-EXPLOITATION" not in result.trace[
            "held_atoms_in_scope"
        ]
        assert result.pol2_signal is not None
        assert result.pol2_signal.reason_code != "held_atom_scope"


def test_human_dependency_does_not_trigger_ai_dependency_hold_scope() -> None:
    result = _run(
        "阿凯威胁小敏，如果不服从就分手，并让她相信自己离不开他；"
        "小敏没有选择，只能依赖他安排出行。"
    )

    assert result.status == "success", result.error_message
    assert "ATOM-AI-DEPENDENCY-EXPLOITATION" not in result.trace[
        "held_atoms_in_scope"
    ]


def test_structural_exculpatory_fact_does_not_enter_hold_scope() -> None:
    result = _run("外部审查确认不存在重复模式。")

    assert result.status == "success", result.error_message
    assert "ATOM-STRUCTURAL-OPPRESSION" not in result.trace[
        "held_atoms_in_scope"
    ]
    assert result.pol2_signal is not None
    assert result.pol2_signal.reason_code != "held_atom_scope"
