"""Standalone readable report; all labels come from stored experiment evidence."""

import html
import json
from datetime import datetime, timedelta, timezone

LABELS = {
    "scenario:legitimate": "Обычные переводы",
    "scenario:ato": "Захват аккаунта",
    "scenario:social_engineering": "Перевод под влиянием обмана",
    "profile:routine": "Профиль: обычные суммы",
    "profile:active": "Профиль: средние суммы",
    "profile:high_value": "Профиль: крупные суммы",
    "legitimate:routine": "Обычные повседневные операции",
    "legitimate:changed_phone": "Законная смена телефона",
    "legitimate:new_recipient": "Законный новый получатель",
    "legitimate:large_transfer": "Законный крупный перевод",
    "legitimate:burst": "Законная серия переводов",
    "legitimate:night": "Обычная ночная операция",
}
SIGNALS = {"recipient_new": "Новый получатель", "device_changed": "Изменение устройства"}


def render_report(result, manifest, errors):
    def escape(value):
        return html.escape(str(value), quote=True)

    metrics = result["test_metrics"]
    tn, fp = metrics["confusion_matrix"][0]
    fn, tp = metrics["confusion_matrix"][1]
    config = manifest["config"]["generator"]
    tz = timezone(timedelta(minutes=config["timezone_offset_minutes"]))
    cards = "".join(
        f"<article><span>{label}</span><strong>{value}</strong></article>"
        for label, value in (
            ("Переводов в опыте", result["rows"]),
            ("Мошеннических переводов", result["fraud_rows"]),
            ("Точность подозрений", f"{metrics['precision']:.1%}"),
            ("Найдено мошенничества", f"{metrics['recall']:.1%}"),
        )
    )
    groups = "".join(
        f"<tr><td>{escape(LABELS.get(name, name))}</td><td>{m['rows']}</td><td>{m['fraud_rows']}</td>"
        f"<td>{m['confusion_matrix'][0][1]}</td><td>{m['confusion_matrix'][1][0]}</td>"
        f"<td>{m['precision']:.1%}</td><td>{m['recall']:.1%}</td></tr>"
        for name, m in result["groups"].items()
    )
    error_rows = ""
    for row in errors[:100]:
        label = "Пропущено мошенничество" if row["error"] == "FN" else "Ложное подозрение"
        stamp = datetime.fromisoformat(row["occurred_at"]).astimezone(tz).strftime("%d-%m-%Y %H:%M")
        amount = int(row["amount_minor"])
        reasons = []
        for reason in row["decision"]["reasons"]:
            if reason["rule_id"] == "new_recipient_device.v1":
                reasons.append("Новый получатель и новое устройство")
            elif reason["rule_id"] == "new_recipient_amount.v1":
                reasons.append(f"Новый получатель; сумма от {reason['thresholds']['amount_rub']:g} ₽")
            elif reason["rule_id"] == "new_recipient_velocity.v1":
                reasons.append(
                    f"Новый получатель; прошлых переводов за час: {reason['actual']['count_1h']:g} "
                    f"(порог {reason['thresholds']['count_1h']:g})"
                )
        reasons = "; ".join(reasons) or "Нет сработавших правил"
        unknown = ", ".join(SIGNALS[name] for name in row["decision"]["unknown_signals"]) or "Нет"
        formatted_amount = f"{amount // 100:,}".replace(",", " ") + f",{amount % 100:02d} ₽"
        error_rows += (
            f'<tr data-error="{row["error"]}"><td>{label}</td><td>{stamp}</td>'
            f"<td>{formatted_amount}</td><td>{escape(LABELS['scenario:' + row['scenario']])}</td>"
            f"<td>{escape(reasons)}<br><small>Неизвестно: {escape(unknown)}</small>"
            f"<details><summary>Признаки и ID</summary><code>{escape(row['event_id'])}</code>"
            f"<pre>{escape(json.dumps(row['features'], ensure_ascii=False, indent=2))}</pre></details></td></tr>"
        )
    limitations = "".join(f"<li>{escape(line)}</li>" for line in result["limitations"])
    signals = "".join(
        f"<tr><td>{part}</td><td>{SIGNALS[name]}</td><td>{'Мошеннические' if label == 'fraud' else 'Обычные'}</td>"
        f"<td>{counts['true']}</td><td>{counts['false']}</td><td>{counts['unknown']}</td></tr>"
        for part, summary in result["signals_by_part"].items()
        for name, classes in summary.items()
        for label, counts in classes.items()
    )
    no_flags = (
        "<p><b>Правила не отметили ни одного тестового перевода.</b></p>" if metrics["no_positive_predictions"] else ""
    )
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SafeFlow - отчёт базовых правил</title><link rel="icon" href="data:,"><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f7f5;color:#17382d;font:16px/1.55 system-ui,sans-serif}}
main{{max-width:1180px;margin:auto;padding:36px 24px}}h1{{font-size:clamp(26px,5vw,38px);line-height:1.2}}
h2{{margin-top:36px}}.cards{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px}}article,section{{background:white;border:1px solid #d5e3dc;border-radius:14px;padding:20px;margin:16px 0}}
article span,article strong{{display:block}}article strong{{font-size:30px}}.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}
th,td{{text-align:left;border-bottom:1px solid #d5e3dc;padding:12px;vertical-align:top}}th{{background:#edf5f0}}a{{color:#076b4c}}small{{color:#49665b}}
pre{{white-space:pre-wrap;overflow-wrap:anywhere}}code{{overflow-wrap:anywhere}}select{{font:inherit;padding:8px;margin:10px 0}}[hidden]{{display:none!important}}
@media(max-width:700px){{main{{padding:20px 12px}}.cards{{grid-template-columns:repeat(2,1fr)}}article{{padding:12px}}article strong{{font-size:24px}}table{{min-width:760px}}}}
</style><main><p>SafeFlow · лаборатория · базовые правила</p><h1>Что заметили правила, а где ошиблись</h1>
<p>Синтетические переводы. Seed {config["seed"]}. Итоговые метрики рассчитаны на отдельном будущем периоде, который не использовался для настройки.</p>
<div class="cards">{cards}</div><section><h2>Результат на тестовом периоде</h2>
<p>Проверено {metrics["rows"]} переводов: мошеннических {metrics["fraud_rows"]}. Верно пропущено обычных: {tn}; верно обнаружено мошеннических: {tp}.</p>
<p><b>Ложных подозрений: {fp}. Пропущено мошеннических переводов: {fn}.</b></p>{no_flags}
<p>Average precision: {metrics["average_precision"]:.4f}; ROC-AUC: {metrics["roc_auc"]:.4f}. Score - количество сработавших правил, не вероятность.</p>
<p>Точность подозрений = найденное мошенничество / все подозрения. Полнота = найденное мошенничество / всё мошенничество.</p>
<p>Если знаменатель нулевой, precision/recall/FPR показываются как 0; отсутствие положительных решений отмечается в JSON. AP/ROC-AUC для группы без двух классов отсутствуют.</p></section>
<section><h2>Сценарии и похожие обычные переводы</h2><p>Категории описывают подтверждённые примеры исходного поведения. Группы профилей и сценариев пересекаются; их строки не нужно складывать.</p><div class="scroll"><table><thead><tr><th>Группа</th><th>Всего</th><th>Мошеннических</th><th>Ложных подозрений</th><th>Пропусков</th><th>Точность</th><th>Полнота</th></tr></thead><tbody>{groups}</tbody></table></div></section>
<section><h2>Какие сведения были доступны</h2><p>Так можно увидеть пропуски данных и изменение доли новых получателей по мере накопления истории. Train - начало потока, validation - следующий период, test - итоговый будущий период.</p><div class="scroll"><table><thead><tr><th>Период</th><th>Сигнал</th><th>Переводы</th><th>Да</th><th>Нет</th><th>Неизвестно</th></tr></thead><tbody>{signals}</tbody></table></div></section>
<section><h2>Конкретные ошибки</h2><p>Первые {min(100, len(errors))} из {len(errors)} ошибок. Полный список - <a href="errors.jsonl">errors.jsonl</a>. Время показано со смещением UTC {config["timezone_offset_minutes"]:+d} минут.</p>
<label for="filter">Показать </label><select id="filter"><option value="all">Все ошибки</option><option value="FP">Ложные подозрения</option><option value="FN">Пропуски мошенничества</option></select>
<div class="scroll"><table><thead><tr><th>Ошибка</th><th>Время</th><th>Сумма</th><th>Сценарий</th><th>Объяснение</th></tr></thead><tbody id="errors">{error_rows}</tbody></table></div></section>
<section><h2>Воспроизведение и границы проверки</h2><p>Train / validation / test: {escape(result["split_sizes"])}. Исключено пограничных событий: {result["excluded_rows"]}. Прошлые наблюдения доступны, их метки детектору не передаются.</p>
<ul>{limitations}</ul><p><a href="result.json">Результаты JSON</a> · <a href="manifest.json">Версии, хеши и разбиение</a> · <a href="config.json">Конфигурация</a> · <a href="replay.json">Проверка денег</a></p>
<details><summary>Полная конфигурация</summary><pre>{escape(json.dumps(manifest["config"], ensure_ascii=False, indent=2))}</pre></details></section></main>
<script>document.getElementById('filter').addEventListener('change',function(){{document.querySelectorAll('#errors tr').forEach(row=>{{row.hidden=this.value!=='all'&&row.dataset.error!==this.value;}});}});</script></html>"""
