# AML-LI01: собственное обучение на LI вместо frozen HI transfer

Зафиксировано 10-10-2026 до нового обучения. Основание - [spec](../PROJECT_SPEC.md), [план](../ROADMAP.md), отрицательный [frozen LI transfer](AML_TRANSFER_RESULT.md) и независимо проверенный [sender-flow contrast](AML_SENDER_FLOW_RESULT.md). Пользователь разрешил продолжить с сохранённой точки, проверить несколько различающих гипотез и остановиться после содержательных отрицательных результатов, если независимый разбор не находит убедительного следующего шага. Общего лимита времени или fits нет.

## Вопрос и границы вывода

Восстановит ли обучение sender16 непосредственно на LI качество, потерянное при переносе модели с HI? Единственное изменение относительно recipe старого sender16 - источник обучения и validation. Старый HI-on-LI ranking используется из сохранённого score array; старые estimators не загружаются и не вызываются.

Новый strict gate проверяется самостоятельно. Изменения AP, TP/FP и recall относительно transfer описывают эффект локального обучения вместе с локальным validation threshold; сравнение не объявляется выигрышем при одинаковой нагрузке, если фактические нагрузки различны. Старый transfer нарушает daily FPR 0,1%; его нарушение не блокирует прохождение нового strict gate. AP сравнивается на одних check rows и не зависит от threshold.

При значительном восстановлении ranking данные поддерживают проблему переносимости этой recipe. Слабый local результат опровергает достаточность простого переобучения этой recipe, но не доказывает отсутствие информации или невозможность AML detection. Высокое train AP при слабом validation/check совместимо с недостаточным обобщением; слабое train AP допускает проверку capacity или нового представления. Эти наблюдения не являются доказательством единственной причины. Численные эффекты раскрываются без нового произвольного бинарного критерия для domain shift.

Цель - внешний synthetic `Is Laundering` для ACH/Wire. Это смена исследовательского target относительно native P2P/ATO, уже разрешённая пользователем. Corpus negatives не подтверждены как законные банковские переводы. HI и LI уже просмотрены и являются development/diagnostic; новый опыт не создаёт protected final. Общий генератор и неизвестное пересечение accounts ограничивают внешнюю валидность. Native model activation, банковская БД, денежная policy, UI/demo и deployment в этот packet не входят.

## Источник, история и разбиение

IBM AML v8 LI-Small, 650422357 B, SHA256 `f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d`. Источник и лицензия зафиксированы в [transfer protocol](AML_TRANSFER_PROTOCOL.md); сырые данные и сериализованные модели не публикуются. Primary period 01-09-2022–10-09-2022 содержит 6923826 rows/3431 positives. Tail 223 rows исключён до features. Полный CSV не отсортирован; история сортируется по minute timestamp, равные минуты неупорядочены.

| Split | Days | ACH/Wire rows | Positives |
| --- | --- | ---: | ---: |
| Train | 01-09-2022–05-09-2022 | 520885 | 1137 |
| Validation | 06-09-2022–07-09-2022 | 204350 | 547 |
| Development-check | 08-09-2022–10-09-2022 | 299690 | 793 |

Check daily rows/positives: 102379/292, 148832/255, 48479/246. Check Wire: 64574 negatives, zero positives; Wire recall/AP unsupported. Check ACH: 235116 rows/793 positives.

Прежний `aml_prefix` выполняет полную causal sender16 проекцию на всей primary history всех payment formats, а scoring target включает только ACH/Wire. Только операции со временем строго меньше текущей минуты входят в history. Текущие received outcomes, future operations, labels, balances, learned raw bank/account ID tokens исключены. Composite account keys применяются только для history joins. Валютные суммы не используют выдуманный FX. `observedAt`, settlement availability и label arrival неизвестны: это условный offline timestamp ledger, не доказанная online доступность.

До нового fit необходимо exact сравнить все 299690 check rows и ordered sender16 numeric names/cells/categories с сохранённым transfer cache. Labels, days, raw row indices, formats и timestamps должны совпасть с transfer mapping. Label column удаляется до вызова projector; labels используются отдельно для обучения и оценки. Split support, schema, конечность чисел и ordered feature contract должны пройти guards.

## Неизменный learner и причинный порядок

Один начальный estimator fit: `HistGradientBoostingClassifier` с recipe прежнего HI sender:

```json
{
  "learning_rate": 0.08,
  "max_iter": 160,
  "max_leaf_nodes": 31,
  "min_samples_leaf": 100,
  "l2_regularization": 1.0,
  "class_weight": "balanced",
  "early_stopping": false,
  "random_state": 91009
}
```

Encoder обучается один раз только на train, с прежним native categorical HGB contract и unknown category handling. Runtime и импортируемые producer sources pinned; thread cap 4, полные data phases последовательны. Новый artifact явно имеет LI source, sender16 schema/view и `native=false`. Legacy native12 и count16 не означают совместимость с банковским API.

Порядок: source/runtime/producer/registration/baseline admission → full causal projection и exact check parity → train-only encoder и estimator fit → train score/AP diagnostic без selection → validation prediction и два validation-only selectors → raw-feature reload в новом Windows child → сохранённый общий validation freeze → новый development-check predict. Все train/validation/check scores сохраняются отдельно с mapping. Полный projected sender16 cache и full target mapping также сохраняются как NPZ с ordered numeric names/cells, category strings и raw row indices; allow_pickle=False, output byte pins. Это позволяет следующему контролируемому fit повторно использовать exact inputs без нового full projector. Train AP диагностическое, in-sample; train/check labels не выбирают threshold, hyperparameters или дополнительные fits в этом packet.

Reload проверяет ordered raw feature rows → preprocessor output → score в отдельном процессе. Expected rows и scores берутся из уже посчитанного validation buffer, без нового sample predict в parent. Child до deserialize заново проверяет source/runtime/producer/registration/baseline origins и model/raw/sample pins; чтение NPZ/joblib выполняется из того же проверенного byte buffer, с `allow_pickle=False` для NPZ. Новый parent test load подчиняется тем же model metadata/source guards. Failure ledger сохраняется при исключениях; unfinished child calls отмечаются UNKNOWN, не completed.

## Выбор порогов и результат

Сохраняются прежние whole-tie selectors: `score >= threshold`, максимум validation pooled TP, затем минимум FP, затем максимальный threshold. First point допускает actual validation daily FPR <=0,001 и ненулевые alerts; strict point допускает daily FPR <=0,005, precision >=0,5 и ненулевые alerts. Recall не используется для изменения требуемых gate bounds. `null` threshold или zero alerts - failure, не успешное ограничение FPR.

Primary outcome: strict point нового LI model даёт recall >=0,60, corpus-negative FPR <=0,005 и precision >=0,50 в каждом check day и pooled. Это synthetic development gate, а не прохождение исходной fraud-задачи. Format-specific ACH/Wire support и burden раскрываются отдельно; zero-positive Wire не засчитывается как recall success и не маскирует ACH FPR.

Сохраняются AP и confusion matrices train/validation/check, first/strict pooled/day/format counts, threshold selection evidence, actual daily burdens, descriptive AP/recall deltas against exact frozen HI-on-LI scores и paired rescued/lost positives. Strict PASS/FAIL вычисляется только по фактическому новому model; старые failing burdens не превращаются в новый критерий. После freeze пороги не подбираются на check. При FAIL сохраняется отрицательный результат и рассматривается отличная гипотеза; повторное tuning после просмотра check не объявляется независимым подтверждением.

## Происхождение и сохранение

Accepted transfer result - `docs/phase4/AML_TRANSFER_RESULT.json`, raw SHA256 `6ae04a9f4a8af8c528537c420ca2df73c2bf6247b2b1dd193b1f75f8a822e736`; accepted transfer registration SHA256 `5c91a26347eb0ded27f1ed9212d1bb52c382f1970bdc7bdace7d1e924d431200`. Ссылки ниже проверяются через эти опубликованные origins, не только через взаимно согласованные локальные JSON.

| Retained input | Bytes | SHA256 |
| --- | ---: | --- |
| `features-check.npz` | 43924365 | `5c1dafc6278e338bda46a6829157cfd8fdb980002eb1d66590a01fcee7acee46` |
| `row-mapping.npz` | 894509 | `5618f9a80e4ae184895eec32387faf11ea0bd0563b4a0ee195d00e898724b7c0` |
| `hgb-sender-scores.npz` | 2150976 | `ab747999e1998d3774d63840b651ba468de2cf0fdcd993f7b51689270b20c715` |

Сначала completed producer/protocol/tests публикуются на task branch с authenticated exact-byte readback. Затем в новом owned evidence directory регистрируются source/runtime/producer snapshots, accepted transfer origins и verified baseline buffers. Registration отдельно публикуется и читается обратно по explicit commit до первого model call; execution требует explicit registration raw SHA256. Старые producer/result/registration и pause checkpoint не редактируются. Fresh outputs не заменяют существующие файлы.

Перед публикацией результата обязательны aggregate affected tests/Ruff, содержательный internal review и независимый saved-score numerical audit. Итоговая документация разделяет source admission, program readiness, measurement, science conclusion и GitHub PR workflow. Canonical status остаётся в spec/roadmap, точные local evidence paths - в существующей `.local/SOURCES.md`; scientific files проходят read-only document hygiene. Issue #5 остаётся открыт до подтверждённого исходного ML результата. Completed merge-ready блок проходит текущий head managed PR review, merge и saved-state readback без нового разрешения, с сохранением producer/preregistration ancestry.

После LI01 независимый разбор выбирает следующий различающий опыт: проверку capacity при конкретных признаках underfit либо admission строго прошлой bank-visible graph structure. Это направления для решения по результату, не уже измеренные или автоматически допущенные модели. Если несколько содержательных гипотез не дают цели и убедительный следующий шаг не найден, работа останавливается с полными результатами и вариантами для обсуждения.
