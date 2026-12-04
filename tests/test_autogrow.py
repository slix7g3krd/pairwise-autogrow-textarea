import pytest
import web.autogrow as mod

CASES = [
    ("agr_measure_height", (1,)),
    ("agr_caret_visible", (1,)),
    ("agr_user_anchor", (1,)),
    ("agr_cap_dynamic", (1,)),
    ("agr_frame_merge", (1,)),
    ("agr_keyboard_viewport", (1,)),
    ("load_autogrow", (1,)),
    ("build_autogrow", (1,)),
    ("render_autogrow", (1,)),
    ("validate_autogrow", (1,)),
    ("metrics_autogrow", (1,)),
    ("audit_autogrow", (1,)),
    ("fallback_autogrow", (1,)),
    ("determinism_autogrow", (1,)),
    ("replay_autogrow", (1,)),
]

@pytest.mark.parametrize("fn_name,args", CASES)
def test_contract(fn_name, args):
    fn = getattr(mod, fn_name)
    assert fn(*args) is not None
