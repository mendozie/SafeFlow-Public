# AML-LICT01: один volume40 против сохранённого sender16

Дата протокола: 10-10-2026. Статус: control40 source admission принят root; producer готовится к scoped review. Выполнение заблокировано до публикации producer/preregistration и свежей проверки ресурсов. Подготовка и успешный source census не являются ML utility или разрешением fit.

## Вопрос и границы

Проверяется один контраст: может ли строго прошлый, доступный банку volume40 при прежнем HGB160 достичь принятого strict gate на том же LI development check. Baseline - сохранённые LI01 sender16 scores и отчёты. Его модель не загружается и не вызывается. Motif43 pair остановлен: новый контраст не включает M3 и не выдаёт завершённый motif census за успешное motif admission.

Источник остаётся IBM AML v8 LI-Small, `650422357` bytes, SHA256 `f7a9940339c78b5d1476071505b5867c0f5319640b9c4279d13f531bf965319d`. Полная primary history - `6923826` строк; цели ACH/Wire - `1024925`. Источник, target, порядок строк и splits не меняются. Train: дни 1-5, `520885/1137` total/positive; validation: 6-7, `204350/547`; development check: 8-10, `299690/793`.

Development check уже просмотрен в прошлых диагностических экспериментах. Результат относится к synthetic laundering, не к native payment fraud. Case IDs, независимость эпизодов и банковский `observedAt` недоступны. Один контраст не доказывает причинность, банковскую доступность сигнала или переносимость. После отрицательного context результата требуется ретроспектива; автоматический поиск других iterations, objectives и knobs не разрешён этим протоколом.

## Независимое admission и происхождение

Root отдельно принимает control40 после полного census, sender16/mapping parity и label-free оценки variation, redundancy и visibility. Поддержка и variance сами по себе не доказывают добавленную информацию или пользу. Статус M3 не входит в control40 gate. Отрицательная либо неполная физическая квалификация источника блокирует обучение.

Финальный literal [admission](AML_LI_CONTEXT_ADMISSION.json) принят root 10-10-2026: `4766` bytes, SHA256 `9c39a5de9fd4c95f2e5e990a9873ba3f3250327ad97357675f7992afe9902001`. Producer требует именно этот accepted raw pin до admission decode, копирует его в `C40_ADMISSION.json` и включает canonical admission в committed source snapshot. Принятие root дополнительно зафиксировано ignored `C40_ROOT_ADMISSION_RECEIPT.json`: `1591` bytes, SHA256 `ef21eebf2aa8d9f2f9966b17c1ef381efa8d8cce39da0a4b596a5d960fc4fa68`. Принятый source/control admission не разрешает fit до завершения producer review и preregistration.

Принимаемый literal admission имеет schema `safeflow.aml-li-control40-admission.v1`, status `CONTROL40_ADMITTED`, точный `source`, `producer` r4 (`75795` bytes, SHA256 `249dbdd3ec60dd15fb42ecd0f9c3833278e09cc8ef260170275b4ff36e555704`), `native_compatible=false` и принятую `resource_policy`. Он содержит:

- `census`: `COMPLETE_MODEL_FREE_CENSUS`, `complete=true`, actual exit `0`, qualifier exit `0`, `full_primary_history_rows=6923826`, `target_rows=1024925`.
- `input_pins`: exact `{bytes,sha256}` для `features`, `mapping`, `census`, `contract`, `result`; `terminal_receipts`: raw pins actual `exit` и `qualifier`; `audit_receipt_pin`: независимый сохранённый audit.
- `baseline_input_pins`: все пять неизменных LI01 cache/score pins из accepted public RESULT/REGISTRATION.
- `admission_evidence.sender16_full_parity`: `PASS`, `rows=1024925`; `mapping_full_parity`: `PASS`, тот же count, fields `days,formats,labels,row_indices,timestamps`.
- `admission_evidence.control40`: `ADMITTED`, visibility `PASS`, variation `PASS`, redundancy `ASSESSED`, точные ordered names B28+C12. Подробные отрицательные и положительные диагностические факты сохраняются в pinned audit; эти summaries не являются threshold для ML utility.

`register` требует externally supplied admission SHA256, свежие exclusive пути и committed producer. Он сохраняет exact input и producer snapshots, полный runtime manifest, Git blob/executed-byte provenance и immutable preregistration. `run`/child требуют externally supplied registration SHA256. Null/PENDING/malformed pins не допускаются. Proposal аудитора не является принятием root; внешний accepted SHA связывает финальный literal admission.

Перед любым NPZ/model decode проверяются registration, admission, current/snapshot source bytes, accepted LI01 origins, runtime, весь raw source и complete census metadata. Все семь NPZ buffers (context features/mapping и пять baseline inputs) проверяются до первого decoder; используется именно проверенный byte buffer. Полный sender16 и пять mapping fields проверяются на всех целях, splits - по days. Новый fit невозможен при любом несовпадении. Producer не читает CSV как таблицу и не пересчитывает признаки.

## Ordered inputs и фиксированный learner

Volume40 - ordered `flow_feature_names("temporal")` (sender16+A4+T8) плюс следующие C12. Numeric38 передаются в неизменном порядке; две прежние категории - `payment_currency`, `payment_format`.

1. `r_visible_out_count_1440_log1p`
2. `r_visible_out_unique_dest_1440_log1p`
3. `r_visible_last_out_age_1440_log1p`
4. `r_visible_paid_sum_current_ccy_1440_log1p`
5. `r_visible_out_history_missing_1440`
6. `r_visible_out_currency_history_missing_1440`
7. `r_visible_out_sum_zero_1440`
8. `sender_in_owned_source_count_1440_log1p`
9. `sender_in_unique_owned_sources_1440_log1p`
10. `r_external_partial_scope`
11. `window_1440_complete`
12. `structural_eligible`

C12 берутся из принятого r4 контракта без новой проекции: окно 1440 минут, history строго раньше текущей минуты, граница окна включена, same-minute edges unordered; видимость ledger edge - `from_bank==bank(S) OR to_bank==bank(S)`. External R имеет partial scope. M3 остаётся только в source cache schema и не попадает в frame, encoder или estimator. Labels, account/actor IDs, row IDs, private annotation, diagnostics и текущий received amount исключены из detector inputs; labels используются после проекции для train/evaluation.

Один initial HGB fit: `max_iter=160`, `learning_rate=0.08`, `max_leaf_nodes=31`, `min_samples_leaf=100`, `l2_regularization=1`, `class_weight="balanced"`, `early_stopping=false`, `random_state=91009`, thread cap `4`; остальные sklearn defaults и exact runtime прежние LI01. Numeric passthrough + прежний OrdinalEncoder обучаются только на train. Его две category tables должны точно совпасть с независимо вычисленными manual train unique categories; unseen validation/check categories преобразуются в NaN прежним encoder.

## Порядок, selectors и единственный primary gate

После одного train-only fit сохраняются train и validation scores. На validation выбираются прежние whole-tie operating points: `fpr_001` с daily FPR `<=0.001`, precision minimum `0`; `strict` с daily FPR `<=0.005`, precision minimum `0.5`. Выбор максимизирует pooled TP, затем минимизирует FP и использует прежний tie order. Частичный alert внутри равного score не допускается. Train AP - in-sample diagnostic, не selection.

Сохраняются immutable artifact и ordered raw validation sample, выбранный как стабильный prefix до 64 строк без label-dependent отбора. Отдельный Windows child повторно допускает весь packet, проверяет все три model/sample/raw buffers до первого decode, восстанавливает preprocessing из raw40 и подтверждает exact encoded/scores parity. Child fit/preprocess-fit - `0`. Только successful child receipt с complete known call ledger и ресурсными readbacks позволяет exclusive, readback-confirmed `VALIDATION_FREEZE.json`. Его запись должна завершиться до первого check transform/predict. Ошибка freeze останавливает packet.

Primary success нового arm определяется независимо от failing baseline: pooled check **и каждый день 8, 9, 10** должны иметь recall `>=0.60`, FPR `<=0.005`, precision `>=0.50` на validation-frozen strict threshold. Null threshold, отсутствие положительной/отрицательной поддержки или zero alerts - FAIL. Baseline остаётся описательным сравниванием fixed scores/thresholds. First-selector actual check daily burdens, AP, TP/FP и rescued/lost positives сохраняются как diagnostics. Нового `+5 pp` utility gate, обязательного прохождения baseline бюджета или проверки прироста каждого дня здесь нет.

## Ресурсы, calls и terminal truth

Root перед запуском получает свежий live readback и обеспечивает отсутствие concurrent full-data phase. Accepted guard - cooperative sampling до/после owned calls и на этапах admission/reload/finalization: available physical RAM floor `1 GiB`, observed parent/child lifetime **peak working set** bound `12 GiB`. Windows working-set и pagefile peaks сохраняются раздельно для каждого процесса; pagefile peak - diagnostic. Это не OS hard cap, не continuous watcher и не mid-call interruption. Долгий fit/transform не прерывается внутри; временный available-floor breach внутри call может остаться незамеченным. Неизвестная measurement останавливает packet. Returned fit остаётся completed даже при последующем resource STOP. Rows не урезаются.

Ledger считает attempted/completed calls перед/после actual call и сохраняет atomic checkpoints. Complete packet: `fit=1`, `preprocess_fit=1`, `predict=4` (train, validation, child, check), `transform=3`, `load=10`, `buffer_read=11`, `raw_read=1`, `reload_process=1`. Включаются child calls; старые model load/predict и source parse/project - `0`. Guard metadata/checksum reads учтены отдельно от decoder semantics. Interrupted/missing/untrusted child receipt - UNKNOWN accounting; такой packet не freeze/admit. Любой exception reused coordinator до успешного возврата caller также даёт `UNKNOWN_COORDINATOR_FAILURE` и `call_accounting_complete=false`: даже readable PASS child receipt не доказывает завершённый merge. Сохранённые parent counts остаются нижней границей известных calls; child calls не выдумываются и не повторяются. Reused reload coordinator имеет собственный mutable scratch checkpoint; authoritative checkpoint и terminal receipts принадлежат новому producer.

Сохраняются all split scores, full row mapping, raw40 cache, provenance, model, raw reload evidence, selectors/freeze, comparisons, lifetime measurements и output hashes. После bulk output hashing выполняется resource boundary. Terminal commit проверяет ресурсы до записи и после каждого checkpoint/result/complete/resource receipt write. Поздний STOP или неизвестная measurement сохраняет последние полученные наблюдения в authoritative failure receipt; readable RESULT сохраняет исходные bytes. Выходные пути exclusive. Atomic checkpoint replace повторяется максимум пять раз только для Windows PermissionError errno13/winerror5 с ожиданиями `10/20/40/80 ms`; persistent failure сохраняет целые old и next JSON и останавливает packet.

Success требует verified exclusive `RESULT.json` и `COMPLETE_RECEIPT.json`, связывающего его raw bytes, а также `TERMINAL_RESOURCE_RECEIPT.json` с raw bindings обоих файлов и валидными resource observations. Последний persisted sample этого receipt снят после RESULT и COMPLETE writes, до собственной записи resource receipt. Последующая проверка после resource receipt write обязательна для actual producer exit `0`; её успешное числовое наблюдение отдельно не сохраняется. Это явно ограниченный observation scope, не полный lifetime final sample после завершения процесса. Любой `FAILURE_RECEIPT.json` авторитетно запрещает consumption, даже если readable SUCCESS RESULT сохранился после uncertain late commit. Result не перезаписывается. Consumer дополнительно требует externally supplied actual producer exit `0`, проверяет complete known ledger, identity, terminal resource bindings и output raw pins. Exit нельзя подменять ожидаемым значением; root передаёт сохранённый actual readback. Missing marker/failed readback не являются успехом. При невозможности записать даже failure receipt отсутствие подтверждённого exit/receipt остаётся UNKNOWN. Ошибка optional stderr не меняет уже подтверждённый successful terminal outcome.

## Подготовка и следующий допуск

Tiny tests используют literal caches, dummy learners и отдельный Windows raw reload; они не заменяют full-source admission, exact production runtime qualification или actual HGB result. Новый producer переиспользует accepted LI/LIC origin/cache/report validators, shared buffer/score primitives и HI preprocessing, whole-tie selectors, measured calls и child coordinator. Новые поверхности ограничены control schema/admission/snapshot guard, raw40 reload, single-arm ordering, resource/accounting и terminal receipts. Прежние executed producers и protocols не меняются.

Source/control audit и literal admission уже приняты root. До запуска остаются текущий review producer/tests/protocol и опубликованная immutable preregistration с `initial_model_fit_count=1`. Actual registration SHA/pin и committed new producer provenance ещё отсутствуют; никакие model calls не разрешены. Null/PENDING input либо admission pins по-прежнему hard reject, без wildcard. Native artifact publication, activation, изменение банковского решения или protected confirmation не входят в packet.
