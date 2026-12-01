"""Fixed, explainable baselines. A rule score is a count, not a probability."""

from pydantic import BaseModel, ConfigDict, Field, field_validator

RULES_VERSION = "rules.v2"
RULE_IDS = ("new_recipient_device.v1", "new_recipient_amount.v1", "new_recipient_velocity.v1")


class RuleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    enabled: tuple[str, ...] = RULE_IDS
    amount_threshold_rub: float = Field(default=5000, gt=0, allow_inf_nan=False)
    velocity_count_1h: int = Field(default=3, ge=1, strict=True)

    @field_validator("enabled")
    @classmethod
    def known_unique_rules(cls, value):
        if len(set(value)) != len(value) or any(rule not in RULE_IDS for rule in value):
            raise ValueError("enabled rules must contain known unique IDs")
        return value


def evaluate_rules(row: dict[str, float], config: RuleConfig | None = None) -> dict:
    config = config or RuleConfig()
    reasons = []
    conditions = (
        ("new_recipient_device.v1", "recipient_new == 1 and device_changed == 1", "device_changed", 1),
        (
            "new_recipient_amount.v1",
            "recipient_new == 1 and amount_rub >= threshold",
            "amount_rub",
            config.amount_threshold_rub,
        ),
        (
            "new_recipient_velocity.v1",
            "recipient_new == 1 and count_1h >= threshold",
            "count_1h",
            config.velocity_count_1h,
        ),
    )
    for rule_id, condition, feature, threshold in conditions:
        if rule_id in config.enabled and row["recipient_new"] == 1 and row[feature] >= threshold:
            reasons.append(
                dict(
                    rule_id=rule_id,
                    condition=condition,
                    actual={"recipient_new": row["recipient_new"], feature: row[feature], "night": row["night"]},
                    thresholds={"recipient_new": 1, feature: threshold},
                )
            )
    return dict(
        rules_version=RULES_VERSION,
        score=len(reasons),
        flagged=bool(reasons),
        reasons=reasons,
        unknown_signals=[
            name
            for name, indicator in (("recipient_new", "recipient_unknown"), ("device_changed", "device_unknown"))
            if row[indicator] == 1
        ],
    )
