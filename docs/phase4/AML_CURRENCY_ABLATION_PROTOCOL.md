# AML-CA01: зависимость sender model от currency-history block

09-10-2026. Предварительная регистрация одного нового HGB fit на сохранённом HI packet после [AML-RP01](AML_RECEIVER_PREFIX_PROTOCOL.md). Это диагностическое продолжение на уже просмотренном development-test, не новый независимый final. Новый fit/predict выполняется только после review, регистрации producer/code/runtime/data pins и публикации. LI scores до freeze нового кандидата не открываются.

## Вопрос и допустимые выводы

В cached error analysis исходный HGB-sender имеет 696 false negatives; у 633 имеется same-currency history. В строках без такой истории 507 positives, 444 TP и 63 FN. Эти posthoc наблюдения обосновывают ablation, но не доказывают shortcut, причинность либо переносимость в RUB-only банк.

Проверяем зависимость качества от полного блока нормирования по прошлым оплаченным суммам в той же валюте. Удаляются ровно четыре raw coordinates: `sender_mean_paid_log1p`, `amount_to_sender_mean_log1p`, `sender_currency_history_missing`, `sender_mean_zero`. Ordered original sender16 превращается в sender-minus4 из 12 raw features. Payment currency/format, cyclic time, same-bank/self-payment и sender count/unique/recency/pair history сохраняются. Этот 12-column AML contract не является native SafeFlow legacy12.

Удаление блока не обязано улучшать качество. Падение качества может означать потерю полезной amount normalization; оно само по себе не устанавливает spurious correlation или недопустимость исходных features. Сохранение качества также не подтверждает перенос в RUB-only среду: категории валют остаются во входе.

## Источник, cache и неизменный baseline

Источник - прежний IBM AML v8 HI-Small, 475664283 B, SHA256 `b19d39f515523373f991b689c07e11e7b0b95c17a2c27a87d91584ae16c5b040`. Используется только primary 01-09-2022–10-09-2022; target ACH/Wire, history all formats. Source validation переиспользует original byte/hash helpers, без повторного 5M census или projection.

Берутся сохранённые `features-bank_local.joblib` и `row-mapping.npz` прежнего qualified producer. Перед materialization проверяются exact hashes; serializer получает именно verified bytes. Cache имеет exact ordered bank-local schema и view. Foreign columns, неверные/повторные row IDs, row-order/formats mismatch, nonbinary labels, outside-primary days и nonfinite numeric features отклоняются. Проверяются прежние split support и original sender16 raw validation reload sample. Эта bounded consistency не является повторным независимым пересчётом каждой cache cell. Raw IDs/labels/row indices не поступают новому model.

Train 01-09-2022–05-09-2022:392128/1639; validation 06-09-2022–07-09-2022:153163/890; HI development-test 08-09-2022–10-09-2022:226253/1299. Все positives primary target находятся в ACH; Wire имеет нулевую положительную поддержку. Wire recall не измеряется; AP0 при нулевой поддержке - служебное значение. Публикуются pooled и ACH/Wire breakdown с явными denominators.

Original HGB-sender16, его artifact hash, validation thresholds, validation/test score files и descriptors immutable. Его не переобучают, не reload/predict и не выбирают новые пороги. New registration pin original registration, RESULT/FREEZE, cached features/mapping, baseline model/scores/raw sample, original HI source, runtime и reused/new producer sources/tests/protocol. Точные machine paths остаются в private arguments/receipts; public registration хранит basename/bytes/SHA256.

## Новый кандидат и выбор порогов

Один `hgb-sender-minus4`: тот же HGB recipe (`learning_rate=0.08`, `max_iter=160`, `max_leaf_nodes=31`, `min_samples_leaf=100`, `l2_regularization=1`, balanced class weights, `early_stopping=False`, `random_state=91009`). Preprocessor fit только на train; numeric unchanged, train-fitted ordinal categories и categorical mask. Thread cap 4. Recipe, subset и split не меняются после открытия результатов.

Два validation operating points выбираются прежним exact whole-tie selector: максимум pooled recall при FPR<=0,1% в каждом validation day; отдельно FPR<=0,5% и precision>=50% в каждом day. Необходимы ненулевые flags; ties не разделяются. Tie-break меньший pooled FP, затем больший threshold. Null point означает отсутствие admissible operating point, не успех zero-alert detector.

Artifact `hgb-sender-minus4.joblib` использует `safeflow.external-aml-artifact.v1`, ordered12, own registration SHA и `native_payment_compatible=False`. Saved raw/encoded49-row validation sample проверяется новым process через прежний full preprocessor+estimator reload seam. До нового HI-test scoring сохраняется exclusive `VALIDATION_FREEZE.json` со status `VALIDATION_FROZEN_BEFORE_TEST`, model hash, features и selectors. Final result обязан сохранить тот же descriptor. Ошибка любой стадии даёт `FAILED_RETAINED`; partial outputs/attempt counters сохраняются, автоматического retry/refit нет.

Публикуются AP, TP/FP/flags, recall, precision, corpus-negative FPR, pooled/daily и format breakdown. Primary HI diagnostic - minus4 минус original sender по AP и operating points; положительная и отрицательная разница равно допустимы. Сравнение использует independently validation-frozen thresholds каждой модели. Оно не удерживает точное число alerts равным: actual burden публикуется отдельно. Strict recall>=60%, FPR<=0,5%, precision>=50% в каждом day остаётся отдельным неизменным gate. Нулевой/неопределённый показатель не считается pass.

## Заранее заданный LI secondary check

После HI freeze допускается только отдельный registered LI transfer того же 12 subset, artifact и thresholds: без fit, пересчёта encoder, retune или выбора day-specific cutoffs. Первый LI aggregate label census уже открыт; новые model scores до этого freeze неизвестны. Внешний LI primary sender/receiver contrast остаётся самостоятельным. Transfer выполняет [существующий LI runner](AML_TRANSFER_PROTOCOL.md); новый дублирующий transfer engine сюда не входит. LI-Small v8: 650422357 B, SHA256 `f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d`; источник не заменяется другим набором.

Содержательная зависимость блока на LI: original sender recall минус minus4 recall >=5 percentage points в `fpr_001`, только если ОБЕ модели соблюдают actual FPR<=0,1% в КАЖДОМ LI day. При нарушении budget нельзя заявлять loss при сопоставимой допустимой нагрузке; сохраняются AP, counts и факт drift. Strict60%/0,5%/50% оценивается отдельно. Отсутствие loss не превращается в подтверждение RUB-only качества. ACH/Wire показываются отдельно; common/currency-history breakdown из saved scores допустим как posthoc diagnostic без нового predict.

LI admission обязан связывать accepted LI producer/code/runtime/source, prefix cache/mapping, ablation result/registration/FREEZE, model hash и exact feature/threshold metadata до raw model load и после scoring. Источник LI, его natural prevalence и видимость не подменяются HI. Future source/target hypothesis определяется по измеренному результату; прежние ATO/P2P gates остаются открытыми. Native activation, DB/API и отдельное prevention credential в этот опыт не входят.

## Исполнение и граница остановки

CLI `register` принимает `--source`, `--experiment`, `--original-registration`, `--output`, `--evidence-root`, `--producer-commit`. Root передаёт проверенный producer commit; source hashes связывают actual code bytes. Registration/snapshot outputs должны отсутствовать. CLI `run` принимает те же source/experiment/original-registration, `--registration` и новый `--output`. Existing output directory отклоняется до calls. Каждый run считает attempted/completed preprocessing fit, estimator fit, load, transform, predict и reload process; cache/mapping и artifact deserialization учитываются как loads. Runtime/source/input/source-code/registration guards выполняются до calls, после materialization до fit, перед freeze и в final.

После result, независимой численной проверки и LI secondary check - остановка с отчётом зависимости/отрицательного результата и ближайшей обоснованной гипотезой. Это не automatic tuning loop и не обещание working payment model. При scientific/serialization/source failure сохраняются исходные snapshots, logs и receipts; новые resource allocation или scientific attempts требуют отдельной регистрации.
