"""Email-verify processor: honest per-layer output + nothing fabricated."""
from __future__ import annotations

from app.services.email_verify import verify_email


def test_syntax_and_role_layers_offline(monkeypatch):
    # No network in unit test.
    monkeypatch.setattr("app.services.email_verify._doh", lambda n, t: (3, ()))
    res = verify_email("not-an-email", allow_smtp=False)
    assert res["layers"]["1_syntax"]["status"] == "fail"
    assert res["verdict"] == "risky_or_invalid"


def test_role_based_and_disposable(monkeypatch):
    monkeypatch.setattr("app.services.email_verify._doh", lambda n, t: (0, ("1.2.3.4",)) if t in ("A", "NS") else (0, ()))
    monkeypatch.setattr("app.services.email_verify._mx_hosts", lambda d: ("mx.example.com",))

    disp = verify_email("x@mailinator.com", allow_smtp=False)
    assert disp["layers"]["6_disposable"]["status"] == "fail"

    role = verify_email("info@example.com", allow_smtp=False)
    assert role["layers"]["7_role_based"]["status"] == "fail"  # role address

    personal = verify_email("jane.doe@example.com", allow_smtp=False)
    assert personal["layers"]["7_role_based"]["status"] == "pass"


def test_smtp_unknown_not_fake_pass(monkeypatch):
    monkeypatch.setattr("app.services.email_verify._doh", lambda n, t: (0, ("1.2.3.4",)) if t == "A" else (0, ()))
    monkeypatch.setattr("app.services.email_verify._mx_hosts", lambda d: ("mx.example.com",))
    # SMTP cannot connect -> unknown, never pass.
    monkeypatch.setattr("app.services.email_verify.smtplib.SMTP", lambda *a, **k: (_ for _ in ()).throw(OSError("blocked")))
    res = verify_email("jane@example.com", allow_smtp=True)
    assert res["layers"]["5_smtp_ok"]["status"] == "unknown"
    assert res["layers"]["8_catch_all"]["status"] == "unknown"
    # unknown SMTP doesn't downgrade a syntax+domain+mx valid address to fail
    assert res["layers"]["1_syntax"]["status"] == "pass"


def test_layer10_always_not_supported(monkeypatch):
    monkeypatch.setattr("app.services.email_verify._doh", lambda n, t: (3, ()))
    res = verify_email("jane@example.com", allow_smtp=False)
    assert res["layers"]["10_actual_verification"]["status"] == "not_supported"
    assert len(res["layers"]) == 10


def test_layer_summary_is_honest_and_machine_readable(monkeypatch):
    """A valid address on a host without SMTP shows 6/10, not a fake 10/10.

    Pass: syntax, domain, DNS, MX, disposable, role. Unknown: SMTP,
    catch-all, spam-trap. Not supported: actual mailbox confirmation.
    """
    monkeypatch.setattr(
        "app.services.email_verify._doh",
        lambda n, t: (0, ("1.2.3.4",)) if t in ("A", "NS") else (0, ()),
    )
    monkeypatch.setattr(
        "app.services.email_verify._mx_hosts", lambda d: ("mx.example.com",)
    )
    res = verify_email("jane.doe@example.com", allow_smtp=False)
    assert res["layers_total"] == 10
    assert res["layers_passed"] == 6
    assert res["layers_unknown"] == 3
    assert res["layers_not_supported"] == 1
    assert res["verdict"] == "deliverable_likely"

    from app.engine.processors.email_verify import process_email_verify

    row = process_email_verify(
        {"value": "jane.doe@example.com"},
        {"input_column": "value", "smtp_check": False},
    )
    assert row["ev_layers_total"] == 10
    assert row["ev_layers_summary"] == "6/10 pass · 3 unknown · 1 not_supported"
    assert row["ev_verdict"] == "deliverable_likely"
