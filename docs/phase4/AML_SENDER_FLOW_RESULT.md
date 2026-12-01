# AML-SF01: результат и безопасная пауза

[Протокол](AML_SENDER_FLOW_PROTOCOL.md) · [Таблицы](AML_SENDER_FLOW_RESULT.json)

## Вопрос и фактическое исполнение

Сравнены прежний sender16, amount20 A и temporal28 A+T. A добавляет полученную прежде matching-currency сумму за сутки, её отношение к текущей оплачиваемой сумме и missing/zero indicators. T дополнительно видит counts, distinct sources, recency и window coverage. Основной контраст A+T минус A отделяет temporal information от amount normalization. Baseline использует сохранённые scores/thresholds без model load, fit или predict.

HI-Small v8: raw 475664283 B/SHA256 `b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040`. Full primary history 5077237 rows; exact old sender16 и raw row/label/day/format mapping сверены на всех 771544 ACH/Wire targets до fit. Projection получила frame без label. Split: train 392128/1639, validation 153163/890, development-test 226253/1299 (rows/positives). Ordered contracts, recipe и daily selectors не изменялись. Current minute/future/current received outcome/IDs/labels исключены из inputs.

Два последовательных HGB fits и два train-only preprocessor fits завершены. Оба validation результата и оба child reload завершены до общего freeze, SHA256 `c850d30afdd25cc08651503a4759887b4f1e1308aed3094065615ccd4b2531d7`. В каждом новом Windows child проверены 49 ordered raw-feature rows, exact preprocessor output и saved estimator score parity. Registration отдельно выполнила 4 cache/NPZ loads и zero model load/fit/predict. Run вместе с child calls: 2 fits, 2 preprocess fits, 10 serialized loads, 2 raw JSON reads, 6 transforms, 8 predicts, 2 reload processes; attempted=completed, accounting complete. Из десяти loads четыре относятся к baseline cache/mapping/scores, два - к child encoded samples, четыре - к новым model artifacts. Старый model остался hash-only. Metadata guard reads не объявляются model loads.

Wall time packet 187,64 s, source CSV load 23,38 s, projection 88,72 s, estimator fits вместе 8,32 s. Это время исполнения данного packet, не всей разработки. Peak RAM не квалифицирован: есть только отдельное наблюдение процесса. Final source/producer/runtime/registration guards PASS; все 12 output byte pins сверены при остановке. Unit/regression evidence до run: 144 passed, Ruff check/format PASS. Независимые module/runner review завершены. При продолжении 10-10-2026 независимый saved-score audit выполнил 3124 численных/структурных и 31 provenance проверку: расхождений нет, counts/flags/status exact, max float discrepancy0 при tolerance1e-12. Selector рассчитан отдельно через unique-score bins, producer evaluation/selection/contrast helpers не использовались; NPZ прочитаны из verified byte buffers с allow_pickle=False. Проверены validation/check pooled/day/ACH/Wire AP/counts/thresholds/gates, все шесть contrasts, freeze/reload order и parent/child accounting по сохранённым evidence. Exhaustive process tracing не восстановлен. Полные source/projector/runtime census относятся к отдельному admission ведущего; их аудит повторно не выполнял. Точные ignored script/receipt/report paths зафиксированы в существующей `.local/SOURCES.md`.

## Development-test: заранее frozen first point

| Candidate | AP | TP / FP | Recall | FPR | Precision |
|---|---:|---:|---:|---:|---:|
| Старый sender16 | 0,574299 | 603 / 124 | 46,4203% | 0,05512% | 82,9436% |
| Amount A | 0,562561 | 593 / 226 | 45,6505% | 0,10046% | 72,4054% |
| Temporal A+T | 0,582880 | 614 / 136 | 47,2671% | 0,06046% | 81,8667% |

Temporal минус amount: +21 TP, +1,6166 п.п. recall; daily deltas +0,8602/+1,4354/+2,6442 п.п. для 08-09-2022/09-09-2022/10-09-2022. Нужно >=5 п.п. pooled и соблюдение daily FPR<=0,1% у обеих моделей. Прирост меньше планки; A нарушает budget в дни 8 и 10, A+T в день 10 (0,11546%). **Utility FAIL**. Temporal минус старый sender: +11 TP/+12 FP, +0,8468 п.п.; день 8 имеет отрицательный recall delta. Это не устойчивое улучшение при допустимой нагрузке.

| Day | A recall / FPR | A+T recall / FPR |
|---|---:|---:|
| 08-09-2022 | 45,5914% / 0,10089% | 46,4516% / 0,07469% |
| 09-09-2022 | 45,6938% / 0,06643% | 47,1292% / 0,03232% |
| 10-09-2022 | 45,6731% / 0,20139% | 48,3173% / 0,11546% |

## Отдельный strict point

A: TP668/FP636, recall51,4242%, FPR0,28272%, precision51,2270%. A+T: TP685/FP494, recall52,7329%, FPR0,21960%, precision58,1001%. Recall обеих ниже 60% в каждом test day. У A также precision в день 9 ниже 50%, mixed FPR дня 10 выше 0,5%. **Оба strict gates FAIL**; null/zero alerts не используются как успех.

Wire: 48619 negatives, zero positives, zero FP у обоих candidates в обоих points. Wire recall/AP unsupported; corpus-negative не означает доказанно lawful. ACH-only FPR отличается от mixed: first pooled A0,12817%, A+T0,07713%; strict day10 A0,69012%, A+T0,56676%. Wire negatives не должны маскировать ACH нагрузку.

## Что установлено и что остаётся открытым

A+T слегка улучшает ranking и controlled frozen recall относительно A, но текущая recipe/наблюдения не дают достаточного эффекта. Это отрицательный результат данного contrast, не доказательство бесполезности всех sender-flow или невозможности AML detection. Historical receipts здесь доступны условно по offline timestamps: `observedAt`, settlement availability и label arrival неизвестны. HI/LI уже viewed; новых protected-final доказательств нет. Цель - `Is Laundering` внешнего симулятора, не согласие клиента, ATO или реальные банковские потери.

До этого отдельная posthoc проверка 14 СТАРЫХ HI/LI score arrays показала: даже общий threshold с доступом к test labels и daily precision>=50%/FPR<=0,5% не достигает recall60%. Новые два SF01 arrays в эту проверку не входили. Truth-selected thresholds не применяются как честная модель; монотонная калибровка не создаёт новых flag sets. Это не предел всех алгоритмов или данных.

Независимая ретроспектива предложила после отрицательного SF01 собственное LI обучение прежнего sender16 с той же recipe, чтобы отделить HI→LI transport failure от нехватки признаков. Legacy variant уже нарушает daily0,1%; будущий local-versus-transfer diagnostic не должен требовать допустимости legacy budget как prerequisite нового результата. Исходный strict target сохраняется; LI check останется viewed development. Следующая содержательная альтернатива - prior bank-visible мотив R→U→S перед S→R, после проверки support/visibility. [Official Multi-GNN loader](https://github.com/IBM/Multi-GNN/blob/252b0252afca109d1d216c411c59ff70753b25fc/data_loading.py) использует current received amount и полный test graph; готовые paper scores не переносятся на текущий pre-decision contract. Ни один из этих новых опытов не реализован или запущен.

SAML-D v2 actual sample доступен и provider независим от IBM Altman; journal completeness/BankID/received amount semantics не квалифицированы. Tide также не допущен как полный causal history. Эти source-probes не являются ML quality result или ready confirmation packet.
