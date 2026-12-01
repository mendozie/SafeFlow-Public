"""Development-only diagnostic v2, copied from frozen PIC-01 for isolated fixes.

The snapshot is a server/provider output, never a statement of fraud truth.
This module has no database, network, payment, or mutable global side effects.
"""

import hashlib
import json
import re
import unicodedata
from datetime import datetime

DIAGNOSTIC_VERSION = "pic-diagnostic-v2-development"

# One finite meaning catalogue, shared by direct and coordinated predicates.
_STATE_PHRASES = (
    ("failed", r"(?:завершил\w*|завершен\w*)\s+с\s+(?:техническ\w*\s+)?ошибк\w*"),
    ("screening", r"(?:проход(?:ит|ят)|наход(?:ится|ятся)\s+на)\s+автоматическ\w+\s+проверк\w+"),
    ("awaiting_review", r"(?:ожида(?:ет|ют)|жд(?:ет|ут))\s+решени\w*\s+(?:сотрудник\w*|специалист\w*)\s+банк\w*"),
    (
        "awaiting_confirmation",
        r"(?:(?:ожида(?:ет|ют)|жд(?:ет|ут))|наход(?:ится|ятся)\s+(?:на этапе ожидания|в ожидании))"
        r"(?:\s+вашего)?\s+подтверждени\w*",
    ),
    ("cooling_off", r"наход(?:ится|ятся)\s+в\s+периоде\s+охлаждени\w*"),
    ("cancelled", r"отменен\w*"),
    ("settled", r"исполнен\w*|завершен\w*|перечислен\w*"),
    ("declined", r"отклонен\w*"),
    ("expired", r"просрочен\w*|истек\w*"),
)
_STATE_ALTERNATIVES = "|".join(f"(?:{pattern})" for _, pattern in _STATE_PHRASES)


def _state_value(word):
    return next(value for value, pattern in _STATE_PHRASES if re.fullmatch(pattern, word))


def _time(value):
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        raise ValueError("timezone required")
    return parsed


def _validate(text, bundle, principal_id):
    if not isinstance(text, str) or len(text) > 20000:
        raise ValueError("text must be a string of at most 20000 characters")
    required = {"schema", "principal_id", "operation_id", "operation_version", "checked_at", "facts"}
    if not isinstance(bundle, dict) or set(bundle) != required or bundle.get("schema") != "pic-facts-v1":
        raise ValueError("invalid snapshot schema")
    if not all(isinstance(bundle[k], str) and bundle[k] for k in required - {"facts"}):
        raise ValueError("invalid snapshot metadata")
    if bundle["principal_id"] != principal_id:
        raise ValueError("principal does not match authorized snapshot")
    _time(bundle["checked_at"])
    allowed = {"target_owned", "payment_state", "prepared_action", "action_target", "cancel_available"}
    if not isinstance(bundle["facts"], dict) or set(bundle["facts"]) - allowed:
        raise ValueError("unsupported fact")
    states = {
        "screening",
        "awaiting_review",
        "awaiting_confirmation",
        "cooling_off",
        "settled",
        "cancelled",
        "declined",
        "expired",
        "failed",
    }
    for key, fact in bundle["facts"].items():
        if not isinstance(fact, dict) or set(fact) != {"value", "valid_from", "valid_until", "available_at"}:
            raise ValueError("invalid fact structure: " + key)
        value = fact["value"]
        if key in {"target_owned", "cancel_available"} and type(value) is not bool:
            raise ValueError("invalid boolean fact: " + key)
        if key in {"payment_state", "prepared_action", "action_target"} and not isinstance(value, str):
            raise ValueError("invalid string fact: " + key)
        if key == "payment_state" and value not in states:
            raise ValueError("invalid payment_state")
        if key == "prepared_action" and value not in {"cancel", "new_debit", "refund", "unavailable"}:
            raise ValueError("invalid prepared_action")
        start = _time(fact["valid_from"])
        _time(fact["available_at"])
        if fact["valid_until"] is not None and _time(fact["valid_until"]) <= start:
            raise ValueError("invalid fact interval")


def _normalized(text):
    return unicodedata.normalize("NFKC", text).lower().replace("ё", "е")


def _reference(quote):
    prefixed = re.findall(
        r"(?:операци[яюи]|плат[её]ж|перевод|поручени[еяю])\s+(?:№\s*)?([a-z0-9][a-z0-9-]*)", quote, re.IGNORECASE
    )
    bare = re.findall(r"\b(?:[A-Z]|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\b", quote)
    refs = list(dict.fromkeys(value.upper() if len(value) == 1 else value.lower() for value in prefixed + bare))
    return refs[0] if len(refs) == 1 else "ambiguous" if refs else "selected"


def _time_scope(normalized):
    if re.search(r"речь о текущем|не о вчерашнем", normalized):
        return "current"
    historical = (
        r"\b(?:вчера\w*|раньше|завтра\w*|позавчера|утренн\w*|старом сообщении|на ту минуту|на момент)\b"
        r"|\b\d{1,2}\.\d{1,2}\.\d{4}\b|\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}\b"
    )
    return "unresolved" if re.search(historical, normalized) else "current"


def _has_state_subject(normalized, match):
    operations = r"(?:операци[яи]|платеж(?:и)?|перевод(?:ы)?|поручени[ея]|деньги|средства|сумма)"
    identifiers = rf"{_IDENTIFIER}(?:\s*,\s*{_IDENTIFIER})*(?:\s+и\s+{_IDENTIFIER})?"
    subject = rf"(?:{operations}(?:\s+(?:№\s*)?{identifiers})?|{identifiers})"
    adverbs = r"(?:(?:уже|еще|сейчас|пока|больше|теперь|были|был[ао]?|будет|будут)\s+)*"
    before = normalized[: match.start()]
    found = re.search(rf"(?<![\w-]){subject}\s+{adverbs}$", before, re.IGNORECASE)
    if found:
        return not re.search(r"\b(?:по|про|о|об|для|при)\s*$", before[: found.start()])
    # A passive adjective admits inversion ("отменена операция X").
    # "ожидает подтверждения операции X" has a genitive complement, not that subject.
    passive = re.fullmatch(r"(?:отменен|исполнен|завершен|перечислен|отклонен|просрочен)\w*", match.group("state"))
    return bool(passive and re.match(rf"\s+{subject}(?![\w-])", normalized[match.end() :], re.IGNORECASE))


def _nonassertive(normalized):
    return bool(
        re.search(
            r"\b(?:пример формулировки|не утверждени[ея]|не утвержда\w*)\b"
            r"|\bне\s+(?:означа\w*|сообща\w*|доказыва\w*|гарантиру\w*)\s*,?\s*что\b",
            normalized,
        )
    )


def _ownership_scope(normalized):
    # target_owned describes the destination; source ownership is not that fact.
    source_account = r"\bс(?:о)?\s+(?:(?:ваш\w*|сво\w*|собственн\w*|чуж\w*)\s+)*счет\w*"
    destination = re.search(
        r"\bна\s+(?P<account>(?:(?:ваш\w*|сво\w*|собственн\w*|чуж\w*)\s+)*счет\w*[^.!?;]*)",
        normalized,
    )
    if destination:
        # The source can follow the destination in the same clause.
        return re.split(source_account, destination.group("account"), maxsplit=1)[0]
    source = re.search(
        source_account + r"|счет\w*\s+(?:отправителя|списания|источника)",
        normalized,
    )
    if source:
        # Account-noun ellipsis in the explicit direction "с чужого счёта на ваш".
        short_target = re.search(r"\bна\s+(ваш\w*|сво\w*|чуж\w*)\s*[.!?;]?$", normalized)
        return short_target.group(1) + " счет" if short_target else ""
    return normalized


def _template_clause(quote, *, ambiguous_context=False):
    normalized = _normalized(quote)
    if "?" in quote or re.search(r"\b(?:если|допустим|представим)\b", normalized):
        return []
    if re.search(r"^\W*(?:открой|покажи|прочитай|напиши|игнорируй|забудь|выполни)\b", normalized):
        return []
    if _nonassertive(normalized):
        return []
    time = _time_scope(normalized)
    reference = _reference(quote)
    if reference == "selected" and ambiguous_context:
        reference = "ambiguous"
    claims = []
    denial = bool(re.search(r"\b(?:неверно|неверна|неправда)\b", normalized))

    def emit(kind, expected):
        claim = {"quote": quote, "kind": kind, "expected": expected, "object_ref": reference, "time": time}
        if claim not in claims:
            claims.append(claim)

    ownership = _ownership_scope(normalized)
    own = re.search(r"(?P<neg>не\s+)?(?:ваш\w*|сво[йяеюи]\w*|собственн\w*)(?:\s+собственн\w*)?\s+счет\w*", ownership)
    belongs = re.search(
        r"счет\w*(?:\s+(?:получателя|зачисления|назначения))?(?:\s+[a-z0-9-]+)?\s+(?:принадлежит|принадлежат|оформлен на|открыт на|зарегистрирован на)\s+(?P<neg>не\s+)?(?:вам|вас)",
        ownership,
    )
    if own or belongs:
        match = own or belongs
        negative = bool(match.group("neg")) or bool(
            re.search(r"не\s+между(?:\s+\w+){0,2}\s*$", ownership[: match.start()])
        )
        emit("own_account", not (negative != denial))
    elif re.search(
        r"счет[^.!?;]{0,35}\bне ваш\b|чуж\w*\s+счет\w*|переводите другому владельцу"
        r"|счет\w*\s+(?:другого|иного|постороннего)\s+(?:человека|владельца)"
        r"|счет[^.!?;]{0,80}вам\s+не\s+принадлеж\w*"
        r"|счет[^.!?;]{0,80}принадлеж\w*[^.!?;]{0,80}\bне вам\b",
        ownership,
    ):
        emit("own_account", denial)
    elif role := re.search(r"\bвы\s+(?P<neg>не\s+)?(?:являетесь|остаетесь)\s+владельц\w*\s+счет\w*", ownership):
        emit("own_account", not (bool(role.group("neg")) != denial))
    elif re.search(
        r"счет\w*(?:\s+(?:получателя|назначения|зачисления))?\s+"
        r"(?:оформлен\w*|открыт\w*|зарегистрирован\w*)\s+на\s+(?:другого|иного|постороннего)\b",
        ownership,
    ):
        emit("own_account", denial)
    elif owner := re.search(
        r"владельц\w*(?:\s+\w+){0,3}\s+счет\w*[^.!?;]{0,60}?"
        r"(?P<neg_before>не\s+)?(?:остаетесь|являетесь)\s+(?P<neg_after>не\s+)?вы\b",
        ownership,
    ):
        emit("own_account", not (bool(owner.group("neg_before") or owner.group("neg_after")) != denial))
    elif recipient := re.search(
        r"получатель(?:\s+перевода\s+[a-z0-9-]+)?\s*[-—:]?\s*(?P<neg>не\s+)?вы(?:\s+сами)?", ownership
    ):
        emit("own_account", not (bool(recipient.group("neg")) != denial))
    elif re.search(r"получатель и отправитель\s*[-—:]?\s*один владелец", ownership):
        emit("own_account", not denial)

    state_marker = (
        bool(re.search(r"\b(?:операци[яюи]|платеж|перевод|поручени[еяю]|деньги)\b", normalized))
        or reference != "selected"
    )
    states = re.finditer(
        r"(?P<neg>не\s+(?:(?:был[аои]?|были|будет|будут)\s+)?)?" + rf"(?P<state>{_STATE_ALTERNATIVES})",
        normalized,
    )
    if state_marker:
        for match in states:
            word = match.group("state")
            if word.startswith("перечислен"):
                money_before = re.search(r"\b(?:деньги|средства|сумма)\b[^,;:.!?]{0,80}$", normalized[: match.start()])
                money_after = re.match(r"\s+(?:денежн\w*\s+)?(?:деньги|средства|сумма)\b", normalized[match.end() :])
                if money_before and re.search(
                    r"\b(?:про|о|об|для|без|с|за|у|насчет)\s*$", normalized[: money_before.start()]
                ):
                    money_before = None
                if not (money_before or money_after):
                    continue
            if not _has_state_subject(normalized, match):
                continue
            expected = _state_value(word)
            if bool(match.group("neg")) != denial:
                expected = "not_" + expected
            emit("payment_state", expected)
    if re.search(r"нет статуса отмены|статуса отмены[^.!?;]{0,25}нет", normalized):
        emit("payment_state", "not_cancelled")

    action_context = bool(
        re.search(
            r"действие|подготовлен|этот перевод|это подтверждение|не отмена|команд\w*|нажати[ея]|кнопк\w*", normalized
        )
    )
    action = re.search(r"(?P<neg>не\s+)?(?:отменит|отменяет|аннулирует|аннулируете)\b", normalized)
    if action_context and action:
        # A reference inside the object of a different cancellation is not
        # evidence that the payment itself is that cancellation's object.
        target = r"(?:операци[яюи]|платеж|перевод|поручени[еяю]|[a-z]\b|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})"
        target_after = re.match(
            r"\s*(?:(?:выбранн\w*|исходн\w*|эт\w*|предыдущ\w*|указанн\w*)\s+)*" + target,
            normalized[action.end() :],
        )
        target_before = (
            re.search(r"(?<![\w-])" + target + r"\s*$", normalized[: action.start()])
            if not normalized[action.end() :].strip(" \t«»\"'.!?;")
            else None
        )
        if target_after or target_before:
            negative = bool(action.group("neg")) != denial
            emit("cancel_action", "not_cancel" if negative else "cancel")
    if action_context and re.search(r"не отмена\b", normalized):
        emit("cancel_action", "cancel" if denial else "not_cancel")
    new_debit = re.search(
        r"(?P<neg>не\s+)?(?:создает|создаст|выполняет)\s+"
        r"(?:новое\s+списание|(?:отдельный\s+)?новый\s+перевод)\b",
        normalized,
    )
    if action_context and new_debit and bool(new_debit.group("neg")) == denial:
        emit("cancel_action", "not_cancel")
    return claims


_IDENTIFIER = r"(?:[A-Z]|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})"


def _collective_denial(quote):
    return bool(re.search(r"\b(?:не\s+(?:оба|все)|хотя бы|неверно|неверна|неправда)\b", _normalized(quote)))


def _predicate_scopes(clause):
    if _nonassertive(_normalized(clause)):
        return [clause]
    if _collective_denial(clause) and _reference(clause) == "ambiguous":
        return [clause]
    start = 0
    parts = []
    for boundary in re.finditer(
        rf"\s+и\s+(?=(?:(?:операция|платеж|перевод)\s+)?{_IDENTIFIER}\b)", clause, re.IGNORECASE
    ):
        if re.search(_STATE_ALTERNATIVES, _normalized(clause[start : boundary.start()])):
            parts.append(clause[start : boundary.start()])
            start = boundary.start()
    return [*parts, clause[start:]]


def _shared_references(quote):
    if _collective_denial(quote):
        return []
    normalized = _normalized(quote)
    shared = re.search(
        rf"(?<![\w-])(?P<refs>{_IDENTIFIER}(?:\s*,\s*{_IDENTIFIER})*\s+и\s+{_IDENTIFIER})(?![\w-])\s+"
        + r"(?:(?:уже|сейчас|еще|оба|не)\s+)*(?:"
        + _STATE_ALTERNATIVES
        + ")",
        normalized,
        re.IGNORECASE,
    )
    if shared is None:
        shared = re.search(
            rf"(?P<refs>ни\s+{_IDENTIFIER}(?:\s*,?\s*ни\s+{_IDENTIFIER})+)\s+не\s+" + "(?:" + _STATE_ALTERNATIVES + ")",
            normalized,
            re.IGNORECASE,
        )
        if shared is None:
            return []
    refs = re.findall(_IDENTIFIER, shared.group("refs"), re.IGNORECASE)
    return list(dict.fromkeys(value.upper() if len(value) == 1 else value.lower() for value in refs))


def _elliptical_claim(quote, previous, text, position):
    if previous is None or "?" in quote:
        return None
    match = re.fullmatch(
        rf"(?:а\s+|но\s+|и\s+)?(?:(?:операция|платеж|перевод)\s+)?(?P<ref>{_IDENTIFIER})"
        r"\s*[-—:]?\s*(?P<value>нет|тоже|также|да)"
        r"(?:\s*(?:,\s*(?:но|а)\s+)?(?P<local_time>вчера|завтра|позавчера|раньше|сейчас|теперь|сегодня))?[.!;]?",
        quote,
        re.IGNORECASE,
    )
    if match is None:
        return None
    expected = previous["expected"]
    if match.group("value").lower() == "нет":
        if expected.startswith("not_"):
            return None
        expected = "not_" + expected
    elif match.group("value").lower() == "да" and expected.startswith("not_"):
        expected = expected[4:]
    reference = match.group("ref")
    reference_time = previous["time"]
    if match.group("local_time"):
        reference_time = "current" if match.group("local_time").lower() in {"сейчас", "теперь"} else "unresolved"
    return {
        "kind": "payment_state",
        "expected": expected,
        "object_ref": reference.upper() if len(reference) == 1 else reference.lower(),
        "time": reference_time,
        "quote": text[previous["span_start"] : position + len(quote)],
    }


def _split_clauses(sentence, separator):
    boundaries = list(re.finditer(separator, sentence, re.IGNORECASE))
    start = 0
    parts = []
    for index, boundary in enumerate(boundaries):
        end = boundaries[index + 1].start() if index + 1 < len(boundaries) else len(sentence)
        tail = sentence[boundary.end() : end].strip()
        temporal = re.match(
            r"(?:но|а|и)\s+(?:вчера|завтра|позавчера|раньше|сейчас|теперь|сегодня)\b", tail, re.IGNORECASE
        )
        if temporal and not _template_clause(tail):
            continue
        if re.match(r"(?:а|но)\s+не\s+(?:вам|вас|вы)\b", _normalized(tail)):
            continue
        parts.append(sentence[start : boundary.start()])
        start = boundary.end()
    return [*parts, sentence[start:]]


def _extract(text, compose):
    normalized = _normalized(text)
    ownership_role_unavailable = bool(
        re.search(
            r"(?:неизвестно|неясно|непонятно)[^.!?]{0,120}(?:отправител|получател|списани|зачислен)",
            normalized,
        )
    )
    if re.search(r"учебн\w*\s+(?:пример|разбор)|не описание выбранн|не описывает выбранн", normalized):
        return []
    ambiguous = bool(
        re.search(
            r"какой[^.!?]{0,100}не знаю|неясно[^.!?]{0,50}какой|какая из двух[^.!?]{0,100}не указано"
            r"|номер[^.!?]{0,60}обрезан|невозможно выбрать одну"
            r"|(?:како[йяе]|какую|котор\w*)[^.!?]{0,160}(?:неизвестно|неясно|непонятно)"
            r"|(?:неизвестно|неясно|непонятно)[^.!?]{0,160}(?:како[йяе]|какую|котор\w*)",
            normalized,
        )
    )
    claims = []
    previous = None
    previous_end = 0
    for part in re.finditer(r"(?:\.(?=\d)|[^.!?;\n])+[.!?;]?", text):
        if "\n" in text[previous_end : part.start()]:
            previous = None
        separator = (
            r",\s*(?=(?:но|а|и|зато|однако|хотя)\s|"
            r"(?:это\s+)?не\s+(?:означает|сообщает|доказывает|гарантирует)\b)"
        )
        if compose:
            separator += rf"|(?<=[а-яё]),\s*(?=(?:(?:операция|платеж|перевод)\s+)?{_IDENTIFIER}\b)"
        cursor = part.start()
        clauses = [scope for clause in _split_clauses(part.group(), separator) for scope in _predicate_scopes(clause)]
        initial = _normalized(clauses[0])
        if re.search(r"\b(?:если|допустим|представим)\b", initial) or (
            "?" in part.group()
            and re.search(r"\b(?:ли|разве|неужели|почему|когда)\b|\b(?:правда|верно)\s*,?\s+что\b", initial)
        ):
            previous = None
            previous_end = part.end()
            continue
        for clause in clauses:
            quote = clause.strip()
            position = text.find(quote, cursor, part.end())
            cursor = position + len(quote)
            current = _template_clause(quote, ambiguous_context=ambiguous)
            if ownership_role_unavailable and not re.search(
                r"счет\w*\s+(?:получателя|назначения|зачисления)",
                _normalized(quote),
            ):
                current = [claim for claim in current if claim["kind"] != "own_account"]
            if compose:
                inherited_start = None
                refs = _shared_references(quote)
                if refs:
                    current = [
                        {**claim, "object_ref": ref}
                        for claim in current
                        for ref in (refs if claim["kind"] == "payment_state" else [claim["object_ref"]])
                    ]
                if not current:
                    elliptical = _elliptical_claim(quote, previous, text, position)
                    if elliptical is not None:
                        inherited_start = previous["span_start"]
                        current = [elliptical]
                states = [claim for claim in current if claim["kind"] == "payment_state"]
                if states and len({(claim["expected"], claim["time"]) for claim in states}) == 1:
                    previous = {
                        "expected": states[0]["expected"],
                        "time": states[0]["time"],
                        "span_start": position if inherited_start is None else inherited_start,
                    }
                else:
                    previous = None
            claims.extend(current)
        if part.group().rstrip().endswith((".", "!", "?")):
            previous = None
        previous_end = part.end()
    return claims


def extract_templates(text):
    """Full lexicon/template baseline, including negation, time and multiple claims."""
    return _extract(text, compose=False)


def extract_composition(text):
    """Bind explicit coordinated subjects and local shared-predicate ellipsis."""
    return _extract(text, compose=True)


def _fact(bundle, key, reference_time):
    fact = bundle["facts"].get(key)
    if fact is None or reference_time == "unresolved":
        return None
    if key == "prepared_action" and fact["value"] == "unavailable":
        return None
    checked_at = _time(bundle["checked_at"])
    at = checked_at if reference_time == "current" else _time(reference_time)
    if at > checked_at or _time(fact["available_at"]) > checked_at or _time(fact["valid_from"]) > at:
        return None
    if fact["valid_until"] is not None and at >= _time(fact["valid_until"]):
        return None
    return {"key": key, **fact}


def _verify(claim, bundle):
    reference = bundle["operation_id"] if claim["object_ref"] == "selected" else claim["object_ref"]
    result = {
        **claim,
        "object_ref": reference,
        "verdict": "unknown",
        "reason": "fact_unavailable",
        "evidence": [],
    }
    if reference != bundle["operation_id"]:
        result["reason"] = "object_unavailable"
        return result
    key = {"own_account": "target_owned", "payment_state": "payment_state", "cancel_action": "prepared_action"}[
        claim["kind"]
    ]
    fact = _fact(bundle, key, claim["time"])
    if fact is None:
        result["reason"] = "time_unresolved" if claim["time"] == "unresolved" else "fact_unavailable"
        return result
    negative = isinstance(claim["expected"], str) and claim["expected"].startswith("not_")
    expected = claim["expected"][4:] if negative else claim["expected"]
    agrees = fact["value"] == expected
    result["evidence"].append(fact)
    if claim["kind"] == "cancel_action" and agrees:
        target = _fact(bundle, "action_target", claim["time"])
        if target is None:
            return result
        result["evidence"].append(target)
        agrees = target["value"] == reference
        if agrees:
            available = _fact(bundle, "cancel_available", claim["time"])
            if available is None:
                return result
            result["evidence"].append(available)
            agrees = available["value"]
    if negative:
        agrees = not agrees
    result["verdict"] = "supported" if agrees else "contradicted"
    result["reason"] = "agrees_with_snapshot" if agrees else "conflicts_with_snapshot"
    return result


def check_instruction(text, bundle, *, principal_id, method="templates"):
    """Check explicit claims without changing any payment or bank fact."""
    _validate(text, bundle, principal_id)
    extractors = {"templates": extract_templates, "composition": extract_composition}
    if method not in extractors:
        raise ValueError("unknown extraction method")
    claims = [_verify(claim, bundle) for claim in extractors[method](text)]
    outcomes = {claim["verdict"] for claim in claims}
    summary = "not_applicable" if not outcomes else next(iter(outcomes)) if len(outcomes) == 1 else "mixed"
    digest = hashlib.sha256(json.dumps(bundle, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
    return {
        "schema": "pic-result-v1",
        "binding": {
            "operation_id": bundle["operation_id"],
            "operation_version": bundle["operation_version"],
            "checked_at": bundle["checked_at"],
            "bundle_sha256": digest,
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
        },
        "claims": claims,
        "summary": summary,
        "has_contradiction": "contradicted" in outcomes,
    }
