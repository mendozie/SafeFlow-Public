# AML-LIC01: cached sender16 capacity contrast

Зафиксировано 10-10-2026 до нового fit. Основание - [spec](../PROJECT_SPEC.md), [план](../ROADMAP.md), отрицательный [AML-LI01](AML_LI_LOCAL_RESULT.json) и его [протокол](AML_LI_LOCAL_PROTOCOL.md). Пользователь разрешил автономно проверять различающие гипотезы; следующий packet меняет только `max_iter` со 160 до 640 на уже квалифицированных LI sender16 inputs. Никаких других knobs или нового выбора thresholds по check нет.

## Вопрос и допустимый вывод

Улучшит ли дополнительная ёмкость прежней HGB recipe обучение и поздний результат на неизменных sender16? AML-LI01 дал train AP 0,3581869509335556, validation AP 0,2637477585652821 и check AP 0,2542490943834185. Это допускает capacity counterexperiment, но не доказывает underfit: максимальный достижимый AP этих inputs неизвестен, а balanced log-loss не совпадает с AP. Более сильный train при слабом позднем ranking совместим с недостаточным обобщением; слабый результат обоих fits не доказывает отсутствие информации во всех возможных представлениях.

Это один заранее заданный новый fit, а не общий лимит исследований. По этому packet не назначается серия удвоений или набор hyperparameters после просмотра check. Следующий отличный вопрос при незакрытой цели - model-free admission bank-visible graph relation. Новые исходы остаются viewed synthetic development diagnostics; перенос на native manual P2P/ATO, protected final, model activation, money policy, UI/demo и deployment этим packet не подтверждаются и не выполняются.

## Accepted origin и exact reusable inputs

Source - IBM AML v8 LI-Small: 650422357 B, SHA256 `f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d`. Target - synthetic `Is Laundering` среди ACH/Wire, не fraud label реального банка. Primary all-format history содержит 6923826 rows/3431 positives; 223 tail rows исключены прежним producer до обучения. Отсутствие `observedAt`, settlement availability и label arrival сохраняет условность timestamp ledger.

Accepted опубликованный raw LI01 result: `docs/phase4/AML_LI_LOCAL_RESULT.json`, 103203 B, SHA256 `3ac56d5e2220c0ba74558d4599a0f2520a1d88984c9be168c1f2ee14753902c2`; accepted registration: `docs/phase4/AML_LI_LOCAL_REGISTRATION.json`, SHA256 `dc201a4ada5c06b194324da3dddc2aa1c6d6fad10ff24d2bb4d0ac30a0b7e875`. Фактическая producer/prereg/result publication и saved byte readback должны завершиться до capacity registration/fit. Взаимно согласованных локальных JSON недостаточно для accepted origin.

| Retained LI01 input | Bytes | SHA256 |
| --- | ---: | --- |
| `features-sender.npz` | 32966065 | `cdc01211b1ae9cc2e6cd60ee390b9489f1cdb0d367579b9cad3791248a5d1225` |
| `row-mapping.npz` | 3058582 | `c3c1bb6a3516e5a6891de562dd3eb2bbebc00f68e87a8187f94e0c00fd694bbe` |
| `hgb-li-sender-train.npz` | 3773140 | `320b0929f8f9d061273d0d70f33a92cb32a02be68c1c1e778281f457462507f4` |
| `hgb-li-sender-validation.npz` | 1510962 | `1331719d9c57a3f75e2b89e5675679c47d82a62979ac44127ae054a60175bcd3` |
| `hgb-li-sender-development-check.npz` | 2155449 | `a1d1a59a8a641db21578ed631cc56d8d33da3ff3d6a283c97453a2d323bf6f2d` |

Регистрация проверяет raw accepted result/registration, их source/candidate/support/qualification/final guard metadata и перечисленные output pins, затем копирует exact buffers в fresh evidence directory. Никакой NPZ/model decoding или learner call при регистрации нет. Execution требует explicit raw registration SHA, полный runtime и current/snapshot imported producer guards. Source raw checksum проверяется при admission и перед завершением, без CSV parsing или повторного projector.

До fit buffers читаются с проверкой raw bytes и декодируются из тех же verified byte buffers, `allow_pickle=False`. Cache содержит ordered 14 numeric names/cells, две nonempty category strings и raw row indices. Mapping содержит ровно labels/days/row_indices/formats/timestamps с той же длиной, уникальными исходными IDs, primary minute timestamps, finite coordinates и exact sender16 schema. Train/validation/check support - 520885/1137, 204350/547, 299690/793; check days - 102379/292, 148832/255, 48479/246. Check ACH - 235116/793, Wire - 64574/0. Сохранённые baseline score arrays воспроизводят accepted reports до нового fit. Старый estimator не загружается и не вызывается.

## Единственное изменение recipe и порядок

Один новый `HistGradientBoostingClassifier` fit с `learning_rate=0.08`, `max_iter=640`, `max_leaf_nodes=31`, `min_samples_leaf=100`, `l2_regularization=1.0`, `class_weight=balanced`, `early_stopping=false`, `random_state=91009`. Остальные параметры и прежний train-only native categorical encoder неизменны. Thread cap 4; полные data phases последовательны. Artifact получает LI source, sender16 feature/view/target, отдельную capacity recipe и `native_payment_compatible=false`. Старые producer/registrations/recipes не редактируются и не подменяются runtime monkeypatch.

Порядок: whole source/runtime/producer/registration/accepted buffer admission → exact cache/mapping/saved report qualification → train-only preprocessing и один fit640 → train predict/AP diagnostic → validation predict/две selectors → raw-feature child reload → immutable validation freeze → новый development-check predict. Train AP диагностический и не выбирает threshold. Expected reload rows/scores берутся из validation buffer без лишнего parent sample predict. Child в новом Windows процессе проверяет весь packet и все model/sample/raw buffers до decode; raw→preprocessor→score parity проверяется на сохранённом validation sample. Parent check load также проверяет raw model bytes и source/registration/recipe/class/schema metadata. Missing/interrupted child receipt сохраняет UNKNOWN accounting и не допускает freeze/check.

## Критерии результата

Прежние validation-only whole-tie selectors: `score >= threshold`, pooled TP максимум, затем FP минимум, затем threshold максимум. First point требует daily validation FPR <=0,001 и ненулевых alerts; strict требует daily validation FPR <=0,005, precision >=0,50 и ненулевых alerts. Check не выбирает thresholds, iterations, новый source или другую recipe внутри этого packet.

Primary success нового capacity candidate: recall >=0,60, corpus-negative FPR <=0,005 и precision >=0,50 в каждом required check day и pooled. Старый LI160 failing daily budget не блокирует новый gate и не превращается в заведомо недостижимое условие paired success. `null` threshold/zero alerts означают failure, Wire с нулём positives не считается успешным recall. ACH/Wire counts и burdens раскрываются отдельно.

Secondary outcomes - AP train/validation/check, first/strict confusion counts pooled/day/format, actual thresholds и burdens, AP/recall deltas, paired rescued/lost positives относительно сохранённых LI160 scores. Сравнение разных frozen thresholds описательное, без утверждения одинаковой нагрузки. Положительный secondary delta не подменяет primary strict success; train improvement не доказывает полезность на поздних данных. Новый численный utility threshold или ослабление прежней цели не вводятся.

## Проверка, публикация и следующий шаг

До fit completed producer/protocol/tests публикуются на task branch, читаются обратно как exact saved bytes; отдельная registration публикуется/проверяется по commit и explicit raw SHA. Outputs exclusive в новом directory; старые pause/result/source/cache/model сохранены. Ledger раскрывает attempted/completed fit/preprocess/load/raw/buffer/transform/predict/child calls, unknown outcomes, wall/CPU time и Windows peak отдельно parent/child. Source/current+snapshot producer/runtime/registration и frozen artifact guards проверяются перед завершением.

До публикации результата обязательны affected tests/Ruff, cumulative internal code-review, независимый saved-score numerical audit и read-only document hygiene scientific files. Canonical status остаётся в spec/roadmap, local paths/hash manifests - в существующей `.local/SOURCES.md`. В конце packet сравниваются результаты и проверяется следующий обоснованный вопрос. При нескольких отрицательных различающих опытах и отсутствии убедительного следующего шага работа останавливается с результатами и вариантами; общая native ML-задача и Issue #5 остаются открыты.
