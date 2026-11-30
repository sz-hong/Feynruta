"""interfaces §2.2、§2.3；FR-ACC-1、FR-ACC-4。"""
from backend.auth.passwords import hash_password, verify_password
from backend.auth.tokens import TokenStore


def test_hash_does_not_contain_plaintext_and_verifies():
    pw = "correct-horse-battery"
    h = hash_password(pw)
    assert isinstance(h, str) and pw not in h
    assert verify_password(pw, h)
    assert not verify_password("wrong-password", h)


def test_hash_is_salted():
    assert hash_password("samepassword") != hash_password("samepassword")


def test_verify_garbage_hash_is_false():
    assert verify_password("x", "not-a-hash") is False


def test_issue_and_lookup():
    ts = TokenStore()
    tok, old = ts.issue("alice")
    assert old is None and isinstance(tok, str) and tok
    assert ts.user_for(tok) == "alice"
    assert ts.user_for("bogus") is None


def test_reissue_invalidates_old_and_returns_it():
    ts = TokenStore()
    t1, _ = ts.issue("alice")
    t2, old = ts.issue("alice")
    assert old == t1 and t2 != t1
    assert ts.user_for(t1) is None
    assert ts.user_for(t2) == "alice"


def test_tokens_independent_per_user():
    ts = TokenStore()
    ta, _ = ts.issue("alice")
    tb, old = ts.issue("bob")
    assert old is None
    assert ts.user_for(ta) == "alice" and ts.user_for(tb) == "bob"


def test_revoke():
    ts = TokenStore()
    t, _ = ts.issue("alice")
    ts.revoke("alice")
    assert ts.user_for(t) is None
    ts.revoke("alice")  # 不存在時不報錯
    ts.revoke("nobody")
