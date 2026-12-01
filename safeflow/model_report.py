"""Self-contained comparison of frozen experimental candidate outputs."""

import html
import json
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath

from safeflow.report import LABELS

MODEL_NAMES = {
    "rules": "Базовые правила",
    "logistic": "Логистическая регрессия",
    "random_forest": "Случайный лес",
    "hybrid": "Гибрид",
}


def _escape(value):
    return html.escape(str(value), quote=True)


def _number(value, percent=False):
    if value is None:
        return "Нет данных"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:.1%}" if percent else f"{value:.4f}"
    return _escape(value)


def _json(value):
    return _escape(json.dumps(value, ensure_ascii=False, indent=2))


def _file_links(files):
    links = []
    for label, filename in files.items():
        # Report links refer only to sibling experiment outputs, never scripts
        # or remote schemes supplied through an arbitrary result document.
        path = PurePosixPath(str(filename).replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in str(path):
            raise ValueError("report file links must be relative experiment paths")
        links.append(f'<a href="{_escape(path)}">{_escape(label)}</a>')
    return " · ".join(links) or "Ссылки на сохранённые файлы не переданы."


def _reliability_plot(bins, title):
    points = []
    for bucket in bins:
        score, rate = bucket.get("mean_score"), bucket.get("fraud_rate")
        if bucket.get("count", 0) and score is not None and rate is not None:
            if not (0 <= score <= 1 and 0 <= rate <= 1):
                raise ValueError("reliability coordinates must lie between zero and one")
            points.append((40 + score * 330, 280 - rate * 250, score, rate, bucket["count"]))
    path = " ".join(f"{x:.2f},{y:.2f}" for x, y, *_ in points)
    dots = "".join(
        f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" fill="#076b4c"><title>'
        f"Средняя оценка {score:.4f}; доля мошенничества {rate:.4f}; операций {count}</title></circle>"
        for x, y, score, rate, count in points
    )
    return f"""<figure class="reliability"><svg viewBox="0 0 420 330" role="img" aria-label="Диаграмма надёжности: {_escape(title)}">
<title>Средняя оценка и фактическая доля мошенничества</title><rect x="40" y="30" width="330" height="250" fill="#f3f7f5"/>
<path d="M40 30V280H370" fill="none" stroke="#49665b"/><path d="M40 280L370 30" stroke="#829b90" stroke-dasharray="5 4"/>
<polyline points="{path}" fill="none" stroke="#076b4c" stroke-width="2"/>{dots}
<g font-size="12" fill="#17382d"><text x="36" y="297">0</text><text x="201" y="297">0,5</text><text x="366" y="297">1</text>
<text x="24" y="284">0</text><text x="13" y="159">0,5</text><text x="24" y="34">1</text>
<text x="143" y="320">Средняя оценка</text><text transform="translate(10,260) rotate(-90)">Доля мошенничества</text></g></svg>
<figcaption>Пунктир - совпадение оценки и частоты. Точки - непустые интервалы test; численность каждого интервала указана ниже.</figcaption></figure>"""


def render_model_report(result) -> str:
    """Render supplied measurements; this function does not select or activate a model."""
    models = result["models"]
    selected = result["selected_model"]
    if selected is not None and selected not in models:
        raise ValueError("selected_model is absent from models")
    config = result["config"]
    experiment = config.get("experiment", config)
    offset = experiment.get("generator", experiment).get("timezone_offset_minutes", 180)
    tz = timezone(timedelta(minutes=offset))
    budget = result.get("validation_fpr_budget", config.get("validation_fpr_budget"))
    summary, sections = [], []
    for index, (model_id, model) in enumerate(models.items()):
        title = MODEL_NAMES.get(model_id, model_id)
        metrics, validation = model["test_metrics"], model["validation_metrics"]
        tn, fp = metrics["confusion_matrix"][0]
        fn, tp = metrics["confusion_matrix"][1]
        badge = '<span class="badge">Выбран на validation</span>' if selected == model_id else ""
        summary.append(
            f'<tr><th scope="row"><a href="#model-{index}">{_escape(title)}</a><br>{badge}</th>'
            f"<td>{metrics['rows']}</td><td>{_number(metrics.get('precision'), True)}</td>"
            f"<td>{_number(metrics.get('recall'), True)}</td><td>{fp}</td><td>{fn}</td>"
            f"<td>{_number(metrics.get('false_positive_rate'), True)}</td>"
            f"<td>{_number(metrics.get('average_precision'))}</td><td>{_number(metrics.get('roc_auc'))}</td></tr>"
        )
        errors = model.get("errors", [])
        error_rows = []
        for row in errors[:100]:
            error = row["error"]
            stamp = datetime.fromisoformat(row["occurred_at"]).astimezone(tz).strftime("%d-%m-%Y %H:%M")
            amount = int(row["amount_minor"])
            money = f"{amount // 100:,}".replace(",", " ") + f",{amount % 100:02d} ₽"
            decision = row.get("decision", {})
            score = row.get("score", decision.get("score"))
            scenario = LABELS.get("scenario:" + row.get("scenario", ""), row.get("scenario", ""))
            error_rows.append(
                f'<tr data-error="{_escape(error)}"><td>{"Ложное подозрение (FP)" if error == "FP" else "Пропуск (FN)"}</td>'
                f"<td>{_escape(stamp)}</td><td>{money}</td><td>{_escape(scenario)}</td><td>{_number(score)}</td>"
                f"<td><details><summary>Данные операции</summary><code>{_escape(row['event_id'])}</code>"
                f"<pre>{_json({'features': row.get('features'), 'decision': decision})}</pre></details></td></tr>"
            )
        reliability = model.get("reliability")
        calibration = "<p>Проверка вероятностной интерпретации для этого варианта не передана.</p>"
        if model.get("brier_score") is not None or reliability:
            bins = []
            for bucket in reliability or []:
                bins.append(
                    f"<tr><td>{_number(bucket.get('lower'))} - {_number(bucket.get('upper'))}</td>"
                    f"<td>{_escape(bucket.get('count', 'Нет данных'))}</td>"
                    f"<td>{_number(bucket.get('mean_score'), True)}</td><td>{_number(bucket.get('fraud_rate'), True)}</td></tr>"
                )
            calibration = (
                f"<p>Brier score на test: {_number(model.get('brier_score'))}. Меньше - лучше. "
                "Эта проверка сама по себе не доказывает калибровку на реальных переводах.</p>"
                + (_reliability_plot(reliability, title) if reliability else "")
                + '<div class="scroll"><table><thead><tr><th>Интервал score</th><th>Операций</th>'
                "<th>Средняя оценка</th><th>Фактическая доля мошенничества</th></tr></thead>"
                f"<tbody>{''.join(bins)}</tbody></table></div>"
            )
        sections.append(f"""<section id="model-{index}"><h2>{_escape(title)} {badge}</h2>
<p>Порог: <b>{_number(model.get("threshold"))}</b>. FPR на validation: <b>{_number(validation.get("false_positive_rate"), True)}</b>;
FPR на test: <b>{_number(metrics.get("false_positive_rate"), True)}</b>. Бюджет FPR проверяется на validation; его соблюдение на test не гарантируется.</p>
<p>Test: обычных пропущено верно {tn}; мошеннических найдено {tp}; ложных подозрений {fp}; пропусков мошенничества {fn}.</p>
{"<p><b>На test нет положительных решений.</b></p>" if metrics.get("no_positive_predictions") else ""}
<details><summary>Метрики validation</summary><pre>{_json(validation)}</pre></details>
<h3>Вероятностные оценки</h3>{calibration}
<h3>Конкретные ошибки</h3><p>Первые {min(100, len(errors))} из {model.get("error_count", len(errors))} ошибок. Фильтр действует на показанные строки.
Время: UTC {offset:+d} минут.</p>
<label for="filter-{index}">Тип ошибки </label><select id="filter-{index}" data-target="errors-{index}">
<option value="all">Все ошибки</option><option value="FP">Ложные подозрения</option><option value="FN">Пропуски мошенничества</option></select>
<p class="visible-count" id="count-{index}" aria-live="polite">Показано строк: {min(100, len(errors))}</p>
<div class="scroll"><table><thead><tr><th>Ошибка</th><th>Время</th><th>Сумма</th><th>Сценарий</th><th>Score</th><th>Подробности</th></tr></thead>
<tbody id="errors-{index}">{"".join(error_rows)}</tbody></table></div></section>""")
    selection = MODEL_NAMES.get(selected, selected) if selected is not None else "Кандидат не выбран"
    limitations = "".join(f"<li>{_escape(value)}</li>" for value in result["limitations"])
    links = _file_links(result.get("files", {}))
    return f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>SafeFlow - сравнение моделей</title><link rel="icon" href="data:,"><style>
*{{box-sizing:border-box}}body{{margin:0;background:#f3f7f5;color:#17382d;font:16px/1.55 system-ui,sans-serif}}
main{{max-width:1180px;margin:auto;padding:36px 24px}}h1{{font-size:clamp(26px,5vw,38px);line-height:1.2}}h2{{margin-top:8px}}
section,.candidate{{background:white;border:1px solid #d5e3dc;border-radius:14px;padding:20px;margin:20px 0}}
.candidate{{border-left:5px solid #076b4c}}.badge{{display:inline-block;background:#dcefe4;padding:3px 7px;border-radius:5px;font-size:12px;font-weight:600}}
.scroll{{overflow-x:auto}}table{{width:100%;border-collapse:collapse;font-size:14px}}th,td{{text-align:left;border-bottom:1px solid #d5e3dc;padding:12px;vertical-align:top}}
th{{background:#edf5f0}}a{{color:#076b4c}}pre{{white-space:pre-wrap;overflow-wrap:anywhere}}code{{overflow-wrap:anywhere}}
select{{font:inherit;padding:8px;margin:8px 0}}summary{{cursor:pointer}}[hidden]{{display:none!important}}.visible-count{{font-size:14px;color:#49665b}}
.reliability{{max-width:560px;margin:16px 0}}.reliability svg{{display:block;width:100%;height:auto}}figcaption{{font-size:14px;color:#49665b}}
@media(max-width:700px){{main{{padding:20px 12px}}section,.candidate{{padding:14px}}table{{min-width:720px}}}}
</style><main><p>SafeFlow · лаборатория · сравнение кандидатов</p><h1>Как модели и правила находят мошенничество</h1>
<p>В опыте {_escape(result["rows"])} синтетических переводов. Обучение: {_escape(result["split_sizes"]["train"])}; выбор порога: {_escape(result["split_sizes"]["validation"])}; итоговая проверка: {_escape(result["split_sizes"]["test"])}.</p>
<div class="candidate"><h2>Исследовательский кандидат: {_escape(selection)}</h2>
<p><b>Модель не активирована.</b> Выбор сделан по validation; test используется для итоговой оценки после фиксации выбора и порогов.</p>
<p>Бюджет ложных подозрений на validation: {_number(budget, True)}. {_escape(result.get("selection_note", ""))}</p></div>
<section><h2>Сравнение на test</h2><p>Точность - доля мошенничества среди подозрений. Полнота - доля найденного мошенничества. FPR - доля обычных переводов, ошибочно отмеченных подозрительными.</p>
<div class="scroll"><table><thead><tr><th>Вариант</th><th>Переводов</th><th>Точность</th><th>Полнота</th><th>FP</th><th>FN</th><th>FPR</th><th>AP</th><th>ROC-AUC</th></tr></thead><tbody>{"".join(summary)}</tbody></table></div>
<p>AP - average precision, без трапецеидального интегрирования. Неопределённые показатели отмечены как «Нет данных». Score правил не считается вероятностью.</p></section>
{"".join(sections)}<section><h2>Воспроизведение и ограничения</h2><ul>{limitations}</ul><p>{links}</p>
<details><summary>Конфигурация</summary><pre>{_json(config)}</pre></details>
<details><summary>Полные результаты этого отчёта</summary><pre id="result-data">{_json(result)}</pre></details></section></main>
<script>document.querySelectorAll('select[data-target]').forEach(select=>{{select.addEventListener('change',()=>{{
let count=0;document.querySelectorAll('#'+select.dataset.target+' tr').forEach(row=>{{row.hidden=select.value!=='all'&&row.dataset.error!==select.value;if(!row.hidden)count++;}});
document.getElementById(select.id.replace('filter-','count-')).textContent='Показано строк: '+count;}});}});</script></html>"""
