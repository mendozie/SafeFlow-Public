# AML-SF01: прошлые поступления собственного отправителя

Протокол подготовлен 09-10-2026 до sender-flow fits. Он продолжает [AML-RP01](AML_RECEIVER_PREFIX_PROTOCOL.md) и сохраняет его synthetic AML target. Новая наблюдаемая часть - поступления на собственный счёт отправителя S перед распоряжением S→R. В текущем внешнем sender16 эта часть отсутствует. Прежний native SafeFlow уже рассматривал incoming histories; данный срез не объявляет их впервые исследованными или уже доказанно полезными.

## Вопрос и основание

Даёт ли время и разнообразие прежних источников поступлений пользу сверх контроля по полученной сумме? Amount control A содержит matching-currency prior receipt sum и отношение текущей оплачиваемой суммы к нему. A+T добавляет count/unique-source/recency/coverage. Основной contrast - A+T минус A при одной recipe и одинаковых rows, чтобы прирост от нового нормирования суммы не выдавался за temporal signal.

[AUSTRAC](https://www.austrac.gov.au/industry-and-business/education-and-resources/publications-and-resources/indicators-suspicious-activity-banking-sector), checked 09-10-2026, рассматривает исходящие платежи вскоре после поступлений, быстрые перемещения средств и поступления от нескольких сторон как поводы для дальнейшей проверки. Эти indicators не являются truth labels, ML quality evidence или достаточным основанием объявить конкретный перевод мошенническим. [IBM AML-Data](https://github.com/IBM/AML-Data), checked 09-10-2026, описывает synthetic multi-agent transactions с transaction laundering tags. Data license CDLA-Sharing-1.0 отличается от Apache-2.0 для repository code. Simulator labels не меняются под новые признаки.

## Источник, target и неизменённая база

Только ранее qualified IBM v8 HI-Small, `475664283` bytes, SHA256 `b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040`. Исходный [HI RESULT](AML_RECEIVER_PREFIX_RESULT.json) имеет accepted raw SHA256 `ec26c3ba699d13f2dda7048edafbbbe06d8e83fc88d1b05f51111ca04b424695`; source/registration/cache/model bytes и все прежние producer pins сохраняются. Новый compatible loader сохраняет `Amount Received` и `Receiving Currency`, которые original loader удалял. Positional header из 11 fields содержит два `Account`; source identities не объединяются по одному account string.

Primary history - 01-09-2022 00:00 до 11-09-2022 00:00, right exclusive, все formats. Target - прежний `Is Laundering` среди ACH/Wire primary rows; это не APP, ATO или consent truth. Train 01-09-2022 - 05-09-2022: `392128/1639`; validation 06-09-2022 - 07-09-2022: `153163/890`; development-test 08-09-2022 - 10-09-2022: `226253/1299` (rows/positives). HI development-test уже просмотрен; новый contrast является зарегистрированным posthoc development опытом, а не восстановленным protected final.

Base sender16 рассчитывается неизменённым `aml_prefix.project_features(..., "sender")` на прежнем полном primary frame. Self-loops остаются в его sender outgoing history. До любого нового fit runner должен проверить EXACT ordered16 cells и raw row IDs по pinned HI cache; labels/day/format и masks проверяются отдельно. Старый baseline artifact, encoder, predictions и thresholds не переобучаются. Новая проекция не меняет raw labels, rows, старые source files или generation process.

## Причинность и observation limit

В новом incoming block receipt принадлежит ключу `(To Bank, To Account)`, равному ключу собственного S `(From Bank, Account)` текущего распоряжения. Source counterpart имеет составной `(From Bank, Account)` key. Self S→S исключается только из этого нового block. Поступление из другого банка допустимо как поступление на собственный S; исходящие операции чужого R, whole-graph cycles, risk/actor IDs и labels не подаются в признаки.

Каждое окно W содержит `[t-W,t)`: lower boundary включена, candidate minute исключена целиком. Равные minute timestamps неупорядочены; current receipt и остальные receipts этой минуты не видны кандидату. Внутренние сортировки не используют labels и raw row IDs для разрешения ties. Абсолютная дата, account/bank tokens, CSV order и row index остаются provenance/keys, а не обучаемыми feature coordinates.

`Amount Received` используется только у исторических receipts, никогда у текущего candidate outcome. Его `Receiving Currency` сравнивается с ТЕКУЩЕЙ `Payment Currency`; FX conversion отсутствует. Counts/unique-source/recency учитывают receipts всех currencies/formats. Historical received sum не является балансом, доказательством происхождения денег или долей именно этих средств, затем переведённой R. Unknown/invalid amounts и currencies отклоняются, а не превращаются в нулевую историю.

IBM timestamp не содержит отдельных `observedAt`, label arrival или `settlementAsOf`; timezone и задержки получения receipts неизвестны. Причинность этого опыта условна: offline timestamp-ledger approximation принимает исторический receipt доступным по его timestamp. Такая проверка не доказывает фактическую native online availability, payment integration или качество реального банка. Для native переноса нужен отдельный as-of/receipt source admission. Fresh confirmation route остаётся отдельным обязательным решением банковского процесса; этот модуль не внедряет authentication/prevention или денежную policy.

## Ordered features и sentinels

Оба views начинаются с неизменённых sender16 и двух categorical columns `payment_currency`, `payment_format`. Raw IDs, received outcome текущего кандидата и label в ordered columns отсутствуют.

| Block | Ordered names | Значение |
|---|---|---|
| A1 | `sender_received_sum_1440_log1p` | `log1p` суммы исторических matching-currency receipts за 1440 minutes |
| A2 | `amount_to_sender_received_sum_1440_log1p` | `log1p(current Paid / sum)` при sum>0; sentinel 0 при sum=0 |
| A3 | `sender_received_currency_history_missing` | 1, если в этом окне нет ни одного receipt в current paid currency |
| A4 | `sender_received_sum_zero` | 1, если matching receipts существуют, но их сумма равна 0 |
| T1, T2 | `sender_in_count_60_log1p`, `sender_in_count_1440_log1p` | `log1p` числа receipts по всем currencies в соответствующем окне |
| T3, T4 | `sender_in_unique_sources_60_log1p`, `sender_in_unique_sources_1440_log1p` | `log1p` числа distinct composite source keys в окне |
| T5 | `sender_last_in_minutes_1440_log1p` | `log1p(min(age,1440))` последнего любого strict-prior primary receipt; sentinel 0, если такого receipt никогда не было |
| T6 | `sender_in_history_missing` | 1, если никогда не было ни одного любого strict-prior primary receipt |
| T7, T8 | `sender_in_window_60_complete`, `sender_in_window_1440_complete` | 1, когда соответствующее окно целиком лежит после fixed primary start |

A missing и A zero взаимоисключающие. Receipt с наблюдаемой нулевой суммой отличается от отсутствия matching-currency history. T missing относится ко всему прежнему primary prefix, а не только к 1440-minute window: expired receipt даёт missing=0, clipped recency=1440 и recent count=0. Completeness flags относятся к длине данного corpus window, не к полноте реальных банковских записей. Cold window, missing history и observed zero не подменяются друг другом.

`amount` view имеет ordered20: sender16+A4. `temporal` имеет ordered28: sender16+A4+T8. Сначала строится полная проекция, затем оба views выбираются из одного результата. Label-absent canonical frame допустим; runner передаёт source без label column для конструктивной границы truth/features.

## API и ресурсы

`load_flow_transactions(path, expected_sha256=HI_SHA, expected_bytes=HI_BYTES)` проверяет raw source и всю positional schema, возвращает primary DataFrame с raw zero-based `row_index`, naive minute `timestamp`, sender/receiver bank-account keys, paid/received amounts/currencies, format и label. Loader attrs сохраняют actual source SHA/bytes, version, positional header и primary window. Caller в каждом packet обязан передать его registered source descriptor; arbitrary source не становится HI evidence из совпадения schema.

`project_sender_flow(frame)` возвращает `row_index` плюс ordered28. Row mapping обязан совпасть с неизменённым projector и raw target order; input frame не изменяется. `select_sender_flow(projected,"amount"|"temporal")` выбирает ordered20/28 без новой history calculation. `flow_feature_names(view)` возвращает ordered tuple. Attrs: schema `safeflow.aml-sender-flow-projection.v1`, view, feature_names, categorical_names и исходный source descriptor, causal/sentinel/availability semantics. Эти attrs и ordered raw features сохраняются для task-owned cache и нового raw-to-model reload.

Сортировки и двоичный поиск дают window counts; unique-source intervals учитываются integer prefix events, с visibility начиная только со следующей минуты. Matching-currency amount window сдвигается один раз по каждой группе с compensated add/remove, чтобы expired огромная сумма не уничтожала оставшийся малый receipt. Память линейна по source/query rows, без матрицы всех пар и без Python state dictionary на каждый account; 60/1440 unique windows рассчитываются последовательно. Sorting complexity `O(n log n)`; amount sliding work линейно по receipts/query с короткой floating-point expansion. Полный runtime/peak RAM ещё не измерен. Root выполняет большой packet только после регистрации producer; 8-core/32GB Windows и доступная память проверяются перед запуском, без параллельных full projections/fits.

## Learners, selector и acceptance

Два новых HGB fits: amount20 и temporal28, одинаковые train rows и неизменённая HI recipe (`learning_rate=0.08`, `max_iter=160`, `max_leaf_nodes=31`, `min_samples_leaf=100`, `l2_regularization=1`, `class_weight="balanced"`, `early_stopping=False`, `random_state=91009`). HGB family не выбирается заново по test. Encoding/normalization обучается только на train, unseen categories явные. Thread cap 4; fits последовательны. Все новые artifact/registration/source/runtime hashes и successful separate raw-preprocessor-estimator reload обязательны.

Threshold selectors прежние: `fpr_001` максимизирует pooled validation recall при FPR<=0,1% в КАЖДОМ validation day; `strict` при FPR<=0,5% и precision>=50% в каждом validation day. Whole ties и единый threshold для packet; tie-break прежний. Ненулевые flags обязательны; `null` означает отсутствие admissible validation point, не успешный zero-alert detector. Freeze каждой модели сохраняется до первого development-test score; test не выбирает threshold, features, recipe или scenario.

Primary utility A+T минус A в `fpr_001`: pooled recall delta >=5 percentage points, delta >=0 в КАЖДОМ development-test day, actual FPR<=0,1% в каждом дне у ОБЕИХ моделей. Strict gate отдельно: recall>=60%, corpus-negative FPR<=0,5%, precision>=50% одновременно в каждом дне и pooled. Все AP, counts/flags/precision/recall/FPR по pooled/day/ACH/Wire публикуются независимо от успеха. Отсутствие positives делает AP/recall unsupported; Wire negatives не называются доказанно lawful payments и не скрывают ACH-specific FPR.

Сравнение с исходным sender16 - отдельный diagnostic: сохранённые baseline predictions/thresholds и exact same rows, без baseline refit/predict. Прирост T не заявляется из A-versus-old-sender alone. Negative result закрывает данную recipe/observation packet и не доказывает бесполезность всех sender-flow методов. Положительный synthetic результат не закрывает исходный native P2P gate.

## Execution boundary и последующее решение

Этот срез создаёт только projector/compatible loader, literal tests и протокол. Full CSV, model objects, fits/predict, machine registration/run, DB, UI, Git и публикация исполнителем модуля не выполняются. Ведущий сохраняет canonical spec/roadmap и новый runner, независимый review, raw source/cache/runtime/producer pins и публикацию до calls. До первого fit - full source identity, exact base16/row/label/day/format parity, support/masks, no-label projection, sentinel tests и reload source schema contract.

Дизайн нового flow contrast зафиксирован из HI и текущего feature contract до результатов отдельного [LI frozen transfer](AML_TRANSFER_PROTOCOL.md). Существующий LI execution уже начат; последующий просмотр LI baseline делает этот corpus viewed evidence. Возможный позднейший frozen flow перенос требует собственной регистрации и честного раскрытия просмотренных LI baseline/labels; его нельзя объявить новым protected final или использовать для tuning. Same-generator и unknown account overlap сохраняются как ограничения.

После двух fits/freeze/development result и независимого анализа - отчёт utility/failures/наблюдаемости и следующий обоснованный выбор. Нет автоматического training loop, native activation или подмены payment target. Отдельное банковское качество, integration, confirmation и денежный эффект остаются незавершёнными результатами.

## Runner и допуск вызовов - 10-10-2026

`scripts/phase4/aml_sender_flow_experiment.py` предоставляет `register`, `run` и служебный `reload-check`. Регистрация требует `--output`, `--evidence-root`, `--source`, `--hi-experiment`, `--hi-registration`, `--producer-commit`; исполнение требует `--registration`, явный `--registration-sha256`, `--source`, `--output`, `--evidence-root`. Пути задаются из локального source registry и не публикуются. Свежие output/evidence directories создаются без перезаписи прежних packet. Registration date берётся из фактического локального времени.

Все девять старых input descriptors обязаны точно совпасть с уже опубликованной [CA registration](AML_CURRENCY_ABLATION_REGISTRATION.json), raw SHA256 `33a9ca3923621d270c0dde87418c6eac23170178c164ef8b1eb6417e0e3433ad`. Этот документ используется только как accepted origin cache/score bytes; CA модель не вызывается. Регистрация и run проверяют source/producer/runtime/input snapshots; serialized cache и модели загружаются из того же проверенного byte buffer. Baseline model проверяется только по hash. Cache loads, model loads и raw JSON reads раскрываются отдельно по их назначению; общий счётчик `load` включает serialized joblib/NPZ reads. Fit, preprocess fit, transform, predict и child reload имеют attempted/completed counters; неизвестные child counts делают accounting incomplete, а не превращаются в ноль.

Оба новых validation результата и оба Windows child raw-feature→preprocessor→estimator reload должны завершиться до общего `VALIDATION_FREEZE.json`. После него выполняются development-test predictions обоих candidates. Child сверяет ordered raw columns, сохранённое encoded sample и exact saved score parity. Ошибка admission, fit, reload или final guard сохраняет checkpoint/failure evidence и не разрешает заявлять измерение завершённым.
