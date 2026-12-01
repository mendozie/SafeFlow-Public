"""HTTP context support; categorical equality is not authentication or fraud truth."""

from typing import Literal

from pydantic import Field, model_validator

from safeflow.contracts import Boundary

CONTEXT_VERSION = "native-login-context.v1"
FEATURES_VERSION = "features.http-context.v1"


class HttpContext(Boundary):
    codec_scope: str = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    ua_token: str | None = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    peer_token: str | None = Field(strict=True, pattern=r"^[0-9a-f]{64}$")
    peer_kind: Literal["missing", "invalid", "loopback", "private", "public"]

    @model_validator(mode="after")
    def peer_coverage(self):
        if (self.peer_kind in ("private", "public")) != (self.peer_token is not None):
            raise ValueError("peer token differs from transport coverage")
        return self


class LoginHistory(Boundary):
    login_count: int = Field(strict=True, ge=0)
    ua_seen: int = Field(strict=True, ge=0)
    peer_seen: int = Field(strict=True, ge=0)
    pair_seen: int = Field(strict=True, ge=0)
    through_id: int | None = Field(strict=True, ge=1)

    @model_validator(mode="after")
    def counts_coherent(self):
        lower = max(0, self.ua_seen + self.peer_seen - self.login_count)
        upper = min(self.ua_seen, self.peer_seen)
        if not lower <= self.pair_seen <= upper or max(self.ua_seen, self.peer_seen) > self.login_count:
            raise ValueError("history support counts are inconsistent")
        if bool(self.login_count) != (self.through_id is not None):
            raise ValueError("history cutoff differs from its support")
        return self


def http_context_features(origin, history, current):
    """Project a frozen pre-origin history and current request without bank clocks."""
    origin = HttpContext.model_validate(origin) if origin is not None else None
    current = HttpContext.model_validate(current) if current is not None else None
    linked = origin is not None
    if linked and history is None:
        raise ValueError("linked origin requires explicit recorded history")
    history = (
        LoginHistory.model_validate(history) if history is not None
        else LoginHistory(login_count=0, ua_seen=0, peer_seen=0, pair_seen=0, through_id=None)
    )
    if origin is not None and current is not None and origin.codec_scope != current.codec_scope:
        raise ValueError("context codec scopes differ")
    if not linked and history.login_count:
        raise ValueError("unknown origin has no associated history")
    ua, peer = (origin.ua_token, origin.peer_token) if linked else (None, None)
    if (not ua and history.ua_seen) or (not peer and history.peer_seen):
        raise ValueError("unknown origin properties cannot have known support")
    current_ua, current_peer = (current.ua_token, current.peer_token) if current is not None else (None, None)
    count = history.login_count
    return {
        "history_login_count": count,
        "cold_history": int(count == 0),
        "origin_ua_seen_count": history.ua_seen,
        "origin_peer_seen_count": history.peer_seen,
        "origin_pair_seen_count": history.pair_seen,
        "origin_ua_unknown": int(not ua),
        "origin_peer_unknown": int(not peer),
        "request_ua_matches_origin": int(bool(ua) and ua == current_ua),
        "request_peer_matches_origin": int(bool(peer) and peer == current_peer),
        "request_ua_unknown": int(not current_ua),
        "request_peer_unknown": int(not current_peer),
        "origin_unknown": int(not linked),
    }
