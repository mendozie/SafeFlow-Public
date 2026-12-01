"""Native HTTP collection and causal snapshots; no secrets or fraud labels."""

from dataclasses import dataclass
from ipaddress import ip_address
from uuid import UUID

from django.contrib.auth import get_user_model
from django.contrib.auth import login as auth_login
from django.db import transaction
from django.db.models import Count, Max, Q
from django.utils import timezone
from django.utils.crypto import salted_hmac

from bank.login_context_models import NativeLoginContext, PaymentLoginContext
from bank.release_policy import require_world_write
from safeflow.http_context import CONTEXT_VERSION, FEATURES_VERSION, http_context_features

BINDING_KEY = "safeflow_login_context"


@dataclass(frozen=True)
class RequestContext:
    owner_id: int
    binding: UUID | None
    codec_scope: str
    ua_token: str | None
    peer_token: str | None
    peer_kind: str

    def facts(self):
        return {
            "codec_scope": self.codec_scope,
            "ua_token": self.ua_token,
            "peer_token": self.peer_token,
            "peer_kind": self.peer_kind,
        }


def capture_request_context(request):
    """Use actual transport metadata; forwarded headers are not peer evidence."""
    owner_id = request.user.pk

    def fingerprint(kind, value):
        return salted_hmac("safeflow.http-context.v1." + kind, f"{owner_id}:{value}", algorithm="sha256").hexdigest()

    ua = request.META.get("HTTP_USER_AGENT")
    ua = ua.strip() if isinstance(ua, str) and len(ua) <= 1024 else None
    peer, peer_kind = None, "missing"
    raw_peer = request.META.get("REMOTE_ADDR")
    if raw_peer is not None and raw_peer != "":
        try:
            if not isinstance(raw_peer, str) or len(raw_peer) > 128:
                raise ValueError("peer must be bounded transport text")
            address = ip_address(raw_peer.strip())
            address = getattr(address, "ipv4_mapped", None) or address
            if address.is_loopback:
                peer_kind = "loopback"
            else:
                peer = str(address)
                peer_kind = "public" if address.is_global else "private"
        except ValueError:
            peer_kind = "invalid"
    try:
        binding = UUID(request.session.get(BINDING_KEY, ""))
    except (ValueError, TypeError, AttributeError):
        binding = None
    return RequestContext(
        owner_id=owner_id,
        binding=binding,
        codec_scope=fingerprint("scope", "codec"),
        ua_token=fingerprint("ua", ua) if ua else None,
        peer_token=fingerprint("peer", peer) if peer else None,
        peer_kind=peer_kind,
    )


@transaction.atomic
def record_password_login(request, user):
    """Successful login is an observation, not evidence of lawful ownership."""
    owner = get_user_model().objects.select_for_update().get(pk=user.pk)
    if not owner.is_active or owner.password != user.password:
        return False
    auth_login(request, user)
    context = capture_request_context(request)
    prior = NativeLoginContext.objects.filter(owner=owner, context__codec_scope=context.codec_scope)
    counts = prior.aggregate(
        login_count=Count("pk"),
        ua_seen=Count("pk", filter=Q(context__ua_token=context.ua_token)),
        peer_seen=Count("pk", filter=Q(context__peer_token=context.peer_token)),
        pair_seen=Count("pk", filter=Q(context__ua_token=context.ua_token, context__peer_token=context.peer_token)),
        through_id=Max("pk"),
    )
    if context.ua_token is None:
        counts["ua_seen"] = counts["pair_seen"] = 0
    if context.peer_token is None:
        counts["peer_seen"] = counts["pair_seen"] = 0
    observed = NativeLoginContext.objects.create(
        owner=owner, observed_at=timezone.now(), context=context.facts(),
        history=counts,
    )
    request.session[BINDING_KEY] = str(observed.binding)
    return True


def prepare_payment_context(actor, request_context):
    """Called under the same owner lock as every login writer and new payment."""
    decision_at = timezone.now()
    origin = None
    if request_context is not None and request_context.owner_id == actor.pk:
        origin = NativeLoginContext.objects.filter(
            binding=request_context.binding, owner=actor,
            context__codec_scope=request_context.codec_scope,
        ).first()
    facts = request_context.facts() if request_context is not None and request_context.owner_id == actor.pk else None
    origin_facts = origin.context if origin is not None else None
    history = origin.history if origin is not None else None
    return origin, {
        "version": CONTEXT_VERSION,
        "features_version": FEATURES_VERSION,
        "status": "linked" if origin is not None else "origin_unknown",
        "decision_at": decision_at.isoformat(),
        "provenance": {
            "ua": "client_claim", "peer": "transport_peer",
            "peer_kind": facts["peer_kind"] if facts is not None else "missing",
        },
        "features": http_context_features(origin_facts, history, facts),
        "input": {"origin": origin_facts, "history": history, "request": facts},
    }


def save_payment_context(payment, prepared):
    require_world_write(payment.world)
    origin, snapshot = prepared
    PaymentLoginContext.objects.create(
        payment=payment, origin=origin,
        snapshot={**snapshot, "logical_at": payment.created_at.isoformat(), "event_seq": payment.event["event_seq"]},
    )


def payment_context_data(payment):
    row = PaymentLoginContext.objects.filter(payment=payment).first()
    if row is None:
        return {"version": CONTEXT_VERSION, "status": "uncollected"}
    return {key: value for key, value in row.snapshot.items() if key != "input"}
